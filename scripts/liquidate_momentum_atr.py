#!/usr/bin/env python3
"""One-shot safe liquidation of remaining open momentum_atr positions.

Reuses momentum_atr.execution._execute_sell and resolve_pending_orders so fill
confirmation, Upstox 404 self-heal, charges, and momentum_atr.db trade/cash
recording remain exact. Idempotent: if no positions are OPEN, exits 0.
"""
import argparse
import logging
import os
import sys
import time
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s -- %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("LiquidateMomentumATR")


def liquidate_open_positions(broker, dry_run: bool = True, settle_wait: float = 5.0) -> dict:
    from db import momentum_atr_repo as repo
    from momentum_atr.execution import _execute_sell, _live_prices, resolve_pending_orders

    repo.init_db()
    if not dry_run and repo.load_pending_orders():
        resolve_pending_orders(broker)

    positions = sorted(repo.load_positions("OPEN"), key=lambda p: p.id or 0)
    if not positions:
        logger.info("No OPEN momentum_atr positions -- nothing to liquidate.")
        return {"open_before": 0, "sold": [], "dry_run": dry_run}

    syms = [p.symbol for p in positions]
    prices = _live_prices(broker, syms, {p.symbol: p.entry_price for p in positions})
    state = repo.get_state()
    cash = state.cash
    plan = []
    sold = []

    for pos in positions:
        proceeds = _execute_sell(
            broker,
            pos,
            reason="STRATEGY_RETIRE_LIQUIDATION",
            closes=prices,
            dry_run=dry_run,
            plan=plan,
        )
        if proceeds is not None:
            cash += proceeds
            sold.append({"symbol": pos.symbol, "qty": pos.shares, "proceeds": round(proceeds, 2)})

    if not dry_run:
        repo.update_state(cash=cash)
        # If any sell went pending/404, give Upstox a moment and resolve cleanly
        for _ in range(3):
            if not repo.load_pending_orders():
                break
            if settle_wait > 0:
                time.sleep(settle_wait)
            resolve_pending_orders(broker)
        state = repo.get_state()
        cash = state.cash
        remaining = repo.load_positions("OPEN")
        try:
            from notifications.telegram import send_message
            lines = [f"<b>momentum_atr retired -- {date.today()}</b>"]
            for s in sold:
                lines.append(f"- SOLD {s['qty']} {s['symbol']} (net Rs.{s['proceeds']:,.2f})")
            lines.append(f"Remaining OPEN: {len(remaining)} | Ledger cash: Rs.{cash:,.2f}")
            send_message("\n".join(lines))
        except Exception as e:
            logger.warning("Telegram notify failed: %s", e)

    return {"open_before": len(positions), "sold": sold, "planned": plan, "dry_run": dry_run}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--live", action="store_true")
    args = parser.parse_args()

    from runner.daily_runner import _is_market_holiday
    if _is_market_holiday(date.today()):
        logger.info("Market holiday -- skipping.")
        return 0

    from broker.upstox import UpstoxBroker
    broker = UpstoxBroker()
    res = liquidate_open_positions(broker, dry_run=args.dry_run)
    logger.info("Result: %s", res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
