#!/usr/bin/env python3
"""Sell ALL ETF Shield holdings (docs/128, main-strategy live cutover). Dry-run by default.

Only touches etf_shield.strategy.TARGET_ASSETS, so unrelated holdings are never sold.
--live places real CNC MARKET SELL orders on Upstox. Aborts if broker data is unavailable.
"""
import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s -- %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("LiquidateETFShield")


def build_sell_orders(holdings: dict, prices: dict) -> list:
    from etf_shield.strategy import PlannedOrder
    return [PlannedOrder(sym, "SELL", int(q), float(prices[sym]), int(q) * float(prices[sym]), 0.0, "ETF_SHIELD_LIQUIDATION")
            for sym, q in holdings.items() if q > 0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Plan only (default)")
    mode.add_argument("--live", action="store_true", help="Place real SELL orders")
    args = parser.parse_args()

    from runner.daily_runner import _is_market_holiday
    from datetime import date
    if _is_market_holiday(date.today()):
        logger.info("Market holiday -- nothing to do")
        return 0

    from broker.upstox import UpstoxBroker
    from etf_shield.runner import _execute_order, _read_broker_etf_state
    from etf_shield.strategy import TARGET_ASSETS

    broker = UpstoxBroker()
    cash, holdings, prices, err = _read_broker_etf_state(broker, TARGET_ASSETS)
    if err:
        logger.error("Aborting: %s", err)
        return 1
    orders = build_sell_orders(holdings, prices)
    logger.info("Cash before: Rs.%.0f | ETF Shield holdings: %s", cash, {k: v for k, v in holdings.items() if v})
    total = 0.0
    for o in orders:
        total += o.est_value
        logger.info("PLAN SELL %-14s qty=%-6d ref=%9.2f est=Rs.%10.0f", o.symbol, o.quantity, o.ref_price, o.est_value)
    logger.info("Total est. proceeds: Rs.%.0f (%d orders)", total, len(orders))
    if not orders:
        logger.info("Nothing to sell")
        return 0
    if not args.live:
        logger.info("DRY RUN -- no orders placed. Re-run with --live to sell.")
        return 0

    failed = []
    for o in orders:
        res = _execute_order(broker, o)
        logger.info("RESULT %s", res)
        if res["status"] != "COMPLETE":
            failed.append(res)
    c2, h2, _, e2 = _read_broker_etf_state(broker, TARGET_ASSETS)
    logger.info("After: cash=%s holdings=%s err=%s", c2, {k: v for k, v in (h2 or {}).items() if v}, e2)
    if failed:
        logger.error("%d order(s) not COMPLETE: %s", len(failed), failed)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
