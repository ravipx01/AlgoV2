"""Broker execution & safety runner for ETF Shield (dry-run by default)."""
import json
import logging
import os
import sqlite3
import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import yfinance as yf

from broker.base import BaseBroker, OrderRequest, OrderSide, OrderStatus, OrderType
from etf_shield.strategy import (
    DEFAULT_MIN_TRADE_VALUE,
    NIFTY_SYMBOL,
    SMA_WINDOW,
    TARGET_ASSETS,
    PlannedOrder,
    compute_target_weights,
    plan_buys_for_cash,
    plan_rebalance,
)

logger = logging.getLogger("ETFShield")
DB_PATH = os.getenv("ETF_SHIELD_DB_PATH", os.path.join("db", "etf_shield.db"))
HARD_DD_ALERT_PCT = float(os.getenv("ETF_SHIELD_HARD_DD_PCT", "0.15"))


def init_db(db_path: str = DB_PATH) -> None:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS runs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "run_date TEXT NOT NULL, "
        "mode TEXT NOT NULL, "
        "regime TEXT NOT NULL, "
        "total_capital REAL NOT NULL, "
        "orders_json TEXT NOT NULL, "
        "created_at TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS state ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), "
        "peak_equity REAL NOT NULL DEFAULT 0.0)"
    )
    conn.execute("INSERT OR IGNORE INTO state (id, peak_equity) VALUES (1, 0.0)")
    conn.commit()
    conn.close()


def _get_peak_equity(db_path: str) -> float:
    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT peak_equity FROM state WHERE id=1").fetchone()
    conn.close()
    return float(row[0]) if row else 0.0


def _update_peak_equity(db_path: str, peak_equity: float) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE state SET peak_equity=? WHERE id=1", (float(peak_equity),))
    conn.commit()
    conn.close()


def last_live_rebalance_month(db_path: str = DB_PATH) -> Optional[str]:
    if not os.path.exists(db_path):
        return None
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT run_date FROM runs WHERE mode='LIVE_REBALANCE' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    conn.close()
    return row[0][:7] if row else None


def fetch_nifty_closes(as_of: date) -> List[float]:
    """Fetch recent daily closes for NIFTYBEES.NS up to yesterday (no look-ahead)."""
    end_dt = as_of
    start_dt = as_of - timedelta(days=420)
    df = yf.download(
        NIFTY_SYMBOL,
        start=start_dt.isoformat(),
        end=end_dt.isoformat(),
        progress=False,
        auto_adjust=True,
    )
    if df is None or df.empty:
        raise RuntimeError(f"No historical bars returned for {NIFTY_SYMBOL}")
    closes = df["Close"].dropna()
    if hasattr(closes, "columns"):
        closes = closes.iloc[:, 0]
    vals = [float(x) for x in closes.tolist()]
    if len(vals) < SMA_WINDOW:
        raise RuntimeError(f"Insufficient {NIFTY_SYMBOL} history: {len(vals)} < {SMA_WINDOW}")
    return vals


def _notify(msg: str) -> None:
    try:
        from notifications.telegram import send_message
        send_message(msg)
    except Exception as e:
        logger.warning("Telegram alert failed: %s", e)


def _execute_order(broker: BaseBroker, order: PlannedOrder, poll_wait: float = 1.0) -> dict:
    req = OrderRequest(
        symbol=order.symbol,
        side=OrderSide.BUY if order.side == "BUY" else OrderSide.SELL,
        quantity=order.quantity,
        order_type=OrderType.MARKET,
        product="CNC",
        tag="etf_shield",
    )
    res = broker.place_order(req)
    status = res.status
    # Brief poll if initial response is pending/open so broker cash reflects fill
    if status in (OrderStatus.PENDING, OrderStatus.OPEN, OrderStatus.UNKNOWN) and res.order_id:
        for _ in range(5):
            if poll_wait > 0:
                time.sleep(poll_wait)
            try:
                st = broker.get_order_status(res.order_id)
                if isinstance(st, OrderStatus):
                    status = st
                if status in (OrderStatus.COMPLETE, OrderStatus.REJECTED, OrderStatus.CANCELLED):
                    break
            except Exception:
                pass
    return {
        "symbol": order.symbol,
        "side": order.side,
        "qty": order.quantity,
        "order_id": res.order_id,
        "status": status.value if isinstance(status, OrderStatus) else str(status),
        "filled_qty": res.filled_qty,
        "avg_price": res.avg_price,
    }


def _read_broker_etf_state(broker: BaseBroker):
    cash = broker.get_available_cash_or_none()
    holdings_list = broker.get_net_holdings_or_none()
    if cash is None or holdings_list is None:
        return None, None, None, "BROKER_DATA_UNAVAILABLE"

    etf_holdings: Dict[str, int] = {s: 0 for s in TARGET_ASSETS}
    for h in holdings_list:
        if h.symbol in etf_holdings and h.quantity > 0:
            etf_holdings[h.symbol] = int(h.quantity)

    prices: Dict[str, float] = {}
    for sym in TARGET_ASSETS:
        ltp = broker.get_ltp(sym)
        if not ltp or ltp <= 0:
            return None, None, None, f"INVALID_LTP_{sym}"
        prices[sym] = float(ltp)

    return float(cash), etf_holdings, prices, None


def run_rebalance(
    broker: BaseBroker,
    today: date,
    dry_run: bool = True,
    force: bool = False,
    nifty_closes: Optional[List[float]] = None,
    db_path: str = DB_PATH,
    poll_wait: float = 1.0,
) -> dict:
    """Monthly full rebalance + intra-month settled-cash top-up.

    - On a new month (or --force): runs full rebalance (SELL overweight first,
      re-reads settled broker cash to respect Upstox T+1 80% EPI margin holds,
      then places BUYs strictly within settled cash).
    - On other days in the same month: deploys newly settled/deposited cash
      when available broker cash >= DEFAULT_MIN_TRADE_VALUE (else clean no-op).
    """
    init_db(db_path)

    closes = nifty_closes if nifty_closes is not None else fetch_nifty_closes(today)
    weights = compute_target_weights(closes)
    regime = "BULL" if weights[NIFTY_SYMBOL] > 0.15 else "DEFENSIVE"

    cash, etf_holdings, prices, err = _read_broker_etf_state(broker)
    if err:
        return {"aborted": True, "reason": err}

    invested = sum(etf_holdings[s] * prices[s] for s in TARGET_ASSETS)
    total_etf_capital = cash + invested
    prev_peak = _get_peak_equity(db_path)
    peak = max(prev_peak, total_etf_capital)
    dd = (peak - total_etf_capital) / peak if peak > 0 else 0.0
    emergency_halt = dd >= HARD_DD_ALERT_PCT

    cur_ym = today.strftime("%Y-%m")
    is_monthly_due = force or (last_live_rebalance_month(db_path) != cur_ym)

    if not is_monthly_due and cash < DEFAULT_MIN_TRADE_VALUE:
        return {
            "date": today.isoformat(),
            "skipped": True,
            "reason": f"already_rebalanced_{cur_ym}_and_cash_below_min ({cash:.0f})",
            "regime": regime,
            "total_etf_capital": round(total_etf_capital, 2),
        }

    executed = []
    if is_monthly_due:
        plan = plan_rebalance(cash, etf_holdings, prices, weights, emergency_halt_equity=emergency_halt)
        sells = plan["sells"]
        if dry_run:
            orders = plan["orders"]
            mode_label = "DRY_RUN"
        else:
            for o in sells:
                executed.append(_execute_order(broker, o, poll_wait=poll_wait))
            # Re-read broker cash & holdings after SELLs so T+1 margin holds cannot cause BUY rejections
            cash_after, holdings_after, prices_after, err2 = _read_broker_etf_state(broker)
            if err2:
                return {"aborted": True, "reason": f"POST_SELL_{err2}", "executed": executed}
            buys = plan_buys_for_cash(
                cash_after, holdings_after, prices_after, weights,
                emergency_halt_equity=emergency_halt,
            )
            for o in buys:
                executed.append(_execute_order(broker, o, poll_wait=poll_wait))
            orders = sells + buys
            mode_label = "LIVE_REBALANCE"
    else:
        # Intra-month settled-cash or fresh-deposit deployment (BUY-only, tight 5% drift band)
        buys = plan_buys_for_cash(
            cash, etf_holdings, prices, weights, drift_band=0.05,
            emergency_halt_equity=emergency_halt,
        )
        orders = buys
        if not orders:
            return {
                "date": today.isoformat(),
                "skipped": True,
                "reason": "no_topup_orders_needed",
                "regime": regime,
                "total_etf_capital": round(total_etf_capital, 2),
            }
        mode_label = "DRY_RUN_TOPUP" if dry_run else "LIVE_TOPUP"
        if not dry_run:
            for o in buys:
                executed.append(_execute_order(broker, o, poll_wait=poll_wait))

    if not dry_run:
        _update_peak_equity(db_path, peak)
        lines = [
            f"<b>ETF Shield [{mode_label}] -- {today}</b>",
            f"Regime: <b>{regime}</b> | Capital: Rs.{total_etf_capital:,.0f} | Cash: Rs.{cash:,.0f}",
        ]
        if emergency_halt:
            lines.append(f"⚠️ HARD DD GUARD: {dd * 100:.1f}% >= {HARD_DD_ALERT_PCT * 100:.0f}% -- equity BUYs paused")
        for ex in executed:
            lines.append(f"- {ex['side']} {ex['qty']} {ex['symbol']} ({ex['status']})")
        _notify("\n".join(lines))

    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO runs (run_date, mode, regime, total_capital, orders_json, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (
            today.isoformat(),
            mode_label,
            regime,
            round(total_etf_capital, 2),
            json.dumps([o.__dict__ for o in orders]),
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    conn.commit()
    conn.close()

    return {
        "date": today.isoformat(),
        "dry_run": dry_run,
        "mode": mode_label,
        "regime": regime,
        "target_weights": weights,
        "total_etf_capital": round(total_etf_capital, 2),
        "broker_cash": cash,
        "etf_holdings": etf_holdings,
        "drawdown_pct": round(dd * 100, 2),
        "emergency_halt": emergency_halt,
        "orders": [o.__dict__ for o in orders],
        "executed": executed,
    }
