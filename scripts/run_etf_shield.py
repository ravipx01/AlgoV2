#!/usr/bin/env python3
"""CLI entrypoint for ETF Shield monthly rebalance (dry-run by default)."""
import argparse
import logging
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s -- %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("ETFShieldCLI")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Plan only, place no orders (default)")
    mode.add_argument("--live", action="store_true", help="Place real CNC market orders on Upstox")
    parser.add_argument("--force", action="store_true", help="Run even if already rebalanced this month")
    args = parser.parse_args()

    today = date.today()
    from runner.daily_runner import _is_market_holiday
    if _is_market_holiday(today):
        logger.info("Market holiday on %s -- skipping", today)
        return 0

    from broker.upstox import UpstoxBroker
    from etf_shield.runner import run_rebalance

    broker = UpstoxBroker()
    is_dry = not args.live
    res = run_rebalance(broker, today, dry_run=is_dry, force=args.force)
    logger.info("Result: %s", res)
    if res.get("aborted"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
