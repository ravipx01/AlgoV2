"""Pure, deterministic allocation and rebalance planning for ETF Shield."""
from dataclasses import dataclass
from typing import Dict, List, Sequence

try:
    from charges.calculator import buy_charges, sell_charges
except ImportError:  # standalone ~/momentum_atr compatibility
    from matr.charges import buy_charges, sell_charges

NIFTY_SYMBOL = "NIFTYBEES.NS"
LOWVOL_SYMBOL = "LOWVOLIETF.NS"
GOLD_SYMBOL = "GOLDBEES.NS"
GILT_SYMBOL = "LTGILTBEES.NS"
LIQUID_SYMBOL = "LIQUIDBEES.NS"

TARGET_ASSETS = (
    NIFTY_SYMBOL,
    LOWVOL_SYMBOL,
    GOLD_SYMBOL,
    GILT_SYMBOL,
    LIQUID_SYMBOL,
)

PROFILES = {
    "standard_5etf": {
        "assets": TARGET_ASSETS,
        "bull": {NIFTY_SYMBOL: 0.20, LOWVOL_SYMBOL: 0.20, GOLD_SYMBOL: 0.25, GILT_SYMBOL: 0.20, LIQUID_SYMBOL: 0.15},
        "defensive": {NIFTY_SYMBOL: 0.10, LOWVOL_SYMBOL: 0.10, GOLD_SYMBOL: 0.25, GILT_SYMBOL: 0.20, LIQUID_SYMBOL: 0.35},
        "drift_band": 0.20,
        "min_trade_value": 2500.0,
    },
    "small_3etf": {
        "assets": (LOWVOL_SYMBOL, GOLD_SYMBOL, LIQUID_SYMBOL),
        "bull": {LOWVOL_SYMBOL: 0.40, GOLD_SYMBOL: 0.35, LIQUID_SYMBOL: 0.25},
        "defensive": {LOWVOL_SYMBOL: 0.20, GOLD_SYMBOL: 0.35, LIQUID_SYMBOL: 0.45},
        "drift_band": 0.35,
        "min_trade_value": 700.0,
    },
}

SMA_WINDOW = 200
DEFAULT_DRIFT_BAND = 0.20
DEFAULT_MIN_TRADE_VALUE = 2500.0
DEFAULT_CASH_RESERVE_FLOOR = 200.0


@dataclass(frozen=True)
class PlannedOrder:
    symbol: str
    side: str          # "BUY" | "SELL"
    quantity: int
    ref_price: float
    est_value: float
    est_charges: float
    reason: str


def compute_target_weights(
    nifty_closes: Sequence[float],
    sma_window: int = SMA_WINDOW,
    profile: str = "standard_5etf",
) -> Dict[str, float]:
    """Compute target weights from NIFTYBEES.NS closes for the selected profile."""
    if profile not in PROFILES:
        raise ValueError(f"Unknown ETF Shield profile: {profile}")
    if len(nifty_closes) < sma_window:
        raise ValueError(f"Need at least {sma_window} closes for SMA{sma_window}, got {len(nifty_closes)}")
    window = [float(x) for x in nifty_closes[-sma_window:]]
    if any(x <= 0 for x in window):
        raise ValueError("Invalid non-positive close in NIFTYBEES history")
    sma = sum(window) / sma_window
    bull = window[-1] > sma
    return dict(PROFILES[profile]["bull" if bull else "defensive"])


def plan_buys_for_cash(
    available_cash: float,
    etf_holdings: Dict[str, int],
    prices: Dict[str, float],
    target_weights: Dict[str, float],
    drift_band: float = DEFAULT_DRIFT_BAND,
    min_trade_value: float = DEFAULT_MIN_TRADE_VALUE,
    cash_reserve_floor: float = DEFAULT_CASH_RESERVE_FLOOR,
    emergency_halt_equity: bool = False,
) -> List[PlannedOrder]:
    """Plan BUY orders strictly within `available_cash` (settled Upstox cash).

    Used both after SELLs settle (Phase 2 of monthly rebalance) and on intra-month
    cash-deployment runs (when T+1 proceeds or fresh deposits arrive).
    """
    assets = tuple(target_weights.keys())
    clean_holdings = {s: max(0, int(etf_holdings.get(s, 0))) for s in assets}
    invested = sum(clean_holdings[s] * prices[s] for s in assets)
    total_capital = max(0.0, float(available_cash)) + invested
    if total_capital <= 0:
        return []

    working_qty = dict(clean_holdings)
    projected_cash = float(available_cash)
    buys: List[PlannedOrder] = []
    non_liquid = [s for s in assets if s != LIQUID_SYMBOL]

    needs = []
    for sym in non_liquid:
        if emergency_halt_equity and sym in (NIFTY_SYMBOL, LOWVOL_SYMBOL):
            continue
        w = float(target_weights.get(sym, 0.0))
        if w <= 0.0:
            continue
        px = prices[sym]
        cur_val = working_qty[sym] * px
        tgt_val = total_capital * w
        if (working_qty[sym] == 0 and tgt_val >= min_trade_value) or (
            cur_val < tgt_val * (1.0 - drift_band) and (tgt_val - cur_val) >= min_trade_value
        ):
            needs.append((sym, px, max(0.0, tgt_val - cur_val), cur_val / total_capital, w))

    avail = max(0.0, projected_cash - cash_reserve_floor)
    tot_need = sum(x[2] for x in needs)
    scale = min(1.0, avail / tot_need) if tot_need > 0 else 0.0

    for sym, px, need_val, cur_pct, tgt_pct in needs:
        budget = need_val * scale
        qty = int((budget * 0.985) // px)
        while qty > 0:
            val = qty * px
            chg = buy_charges(val).total
            if val + chg <= projected_cash - cash_reserve_floor:
                projected_cash -= val + chg
                working_qty[sym] += qty
                buys.append(PlannedOrder(
                    symbol=sym, side="BUY", quantity=qty, ref_price=px,
                    est_value=round(val, 2), est_charges=round(chg, 2),
                    reason=f"underweight ({cur_pct:.1%} vs {tgt_pct:.1%})",
                ))
                break
            qty -= 1

    # Sweep remaining settled cash: if still >= min_trade_value, either fill the most
    # underweight core ETF (if gap > 0) or park in LIQUIDBEES so cash doesn't sit at 0%.
    liq_avail = max(0.0, projected_cash - cash_reserve_floor)
    if liq_avail >= min_trade_value and not buys:
        candidates = []
        for sym in non_liquid:
            if emergency_halt_equity and sym in (NIFTY_SYMBOL, LOWVOL_SYMBOL):
                continue
            w = float(target_weights.get(sym, 0.0))
            cur_val = working_qty[sym] * prices[sym]
            tgt_val = total_capital * w
            candidates.append((tgt_val - cur_val, sym))
        candidates.sort(reverse=True)
        best_gap, best_sym = candidates[0] if candidates else (-1.0, LIQUID_SYMBOL)
        pick = best_sym if best_gap > 0 and prices[best_sym] * 1.02 <= liq_avail else LIQUID_SYMBOL
        px = prices[pick]
        qty = int((liq_avail * 0.985) // px)
        while qty > 0:
            val = qty * px
            chg = buy_charges(val).total
            if val + chg <= projected_cash - cash_reserve_floor:
                projected_cash -= val + chg
                working_qty[pick] += qty
                buys.append(PlannedOrder(
                    symbol=pick, side="BUY", quantity=qty, ref_price=px,
                    est_value=round(val, 2), est_charges=round(chg, 2),
                    reason=f"cash_deploy (most_underweight={pick})",
                ))
                break
            qty -= 1

    # Also top up LIQUIDBEES if leftover after regular buys is still >= min_trade_value
    liq_px = prices[LIQUID_SYMBOL]
    liq_tgt_pct = float(target_weights.get(LIQUID_SYMBOL, 0.0))
    if emergency_halt_equity:
        liq_tgt_pct += float(target_weights.get(NIFTY_SYMBOL, 0.0)) + float(target_weights.get(LOWVOL_SYMBOL, 0.0))
    liq_tgt = total_capital * liq_tgt_pct
    liq_cur = working_qty[LIQUID_SYMBOL] * liq_px
    liq_avail = max(0.0, projected_cash - cash_reserve_floor)
    if liq_avail >= max(min_trade_value, liq_px * 1.02) and (liq_cur < liq_tgt or emergency_halt_equity):
        target_spend = liq_avail if emergency_halt_equity else min(liq_avail, liq_tgt - liq_cur + min_trade_value)
        qty = int((target_spend * 0.985) // liq_px)
        while qty > 0:
            val = qty * liq_px
            chg = buy_charges(val).total
            if val + chg <= projected_cash - cash_reserve_floor:
                projected_cash -= val + chg
                working_qty[LIQUID_SYMBOL] += qty
                buys.append(PlannedOrder(
                    symbol=LIQUID_SYMBOL, side="BUY", quantity=qty, ref_price=liq_px,
                    est_value=round(val, 2), est_charges=round(chg, 2),
                    reason=f"liquid_reserve ({liq_cur / total_capital:.1%} vs {liq_tgt_pct:.1%})",
                ))
                break
            qty -= 1

    return buys


def plan_rebalance(
    broker_cash: float,
    etf_holdings: Dict[str, int],
    prices: Dict[str, float],
    target_weights: Dict[str, float],
    drift_band: float = DEFAULT_DRIFT_BAND,
    min_trade_value: float = DEFAULT_MIN_TRADE_VALUE,
    cash_reserve_floor: float = DEFAULT_CASH_RESERVE_FLOOR,
    emergency_halt_equity: bool = False,
) -> Dict[str, object]:
    """Plan SELL-first then BUY-second rebalance orders within available cash + ETF holdings.

    Only considers symbols in TARGET_ASSETS so unrelated open equity positions
    are never touched or double-counted in the budget.
    """
    assets = tuple(target_weights.keys())
    for sym in assets:
        px = prices.get(sym, 0.0)
        if px <= 0:
            raise ValueError(f"Missing/invalid live price for {sym}: {px}")

    clean_holdings = {s: max(0, int(etf_holdings.get(s, 0))) for s in assets}
    invested = sum(clean_holdings[s] * prices[s] for s in assets)
    total_etf_capital = max(0.0, float(broker_cash)) + invested
    if total_etf_capital <= 0:
        return {"total_capital": 0.0, "sells": [], "buys": [], "orders": [], "projected_cash": broker_cash}

    sells: List[PlannedOrder] = []
    projected_cash = float(broker_cash)
    working_qty = dict(clean_holdings)

    for sym in assets:
        w = float(target_weights.get(sym, 0.0))
        px = prices[sym]
        cur_val = working_qty[sym] * px
        tgt_val = total_etf_capital * w
        if w <= 0.0 and working_qty[sym] > 0:
            qty = working_qty[sym]
        elif cur_val > tgt_val * (1.0 + drift_band) and (cur_val - tgt_val) >= min_trade_value:
            qty = min(working_qty[sym], int((cur_val - tgt_val) // px))
        else:
            qty = 0
        if qty > 0:
            val = qty * px
            chg = sell_charges(val).total
            working_qty[sym] -= qty
            projected_cash += val - chg
            sells.append(PlannedOrder(
                symbol=sym, side="SELL", quantity=qty, ref_price=px,
                est_value=round(val, 2), est_charges=round(chg, 2),
                reason=f"overweight ({cur_val / total_etf_capital:.1%} vs {w:.1%})",
            ))

    buys = plan_buys_for_cash(
        projected_cash,
        working_qty,
        prices,
        target_weights,
        drift_band=drift_band,
        min_trade_value=min_trade_value,
        cash_reserve_floor=cash_reserve_floor,
        emergency_halt_equity=emergency_halt_equity,
    )
    for b in buys:
        working_qty[b.symbol] += b.quantity
        projected_cash -= b.est_value + b.est_charges

    return {
        "total_capital": round(total_etf_capital, 2),
        "invested_before": round(invested, 2),
        "sells": sells,
        "buys": buys,
        "orders": sells + buys,
        "projected_cash": round(projected_cash, 2),
        "projected_weights": {
            s: round((working_qty[s] * prices[s]) / total_etf_capital, 4) for s in assets
        },
    }
