#!/usr/bin/env python3
"""One-off: close the main strategy's PAPER ledger positions before live trading starts (docs/128).

Paper positions are virtual; a live run would try to manage/sell shares that do not exist at the broker.
Dry-run by default; --apply backs up the DB file, then closes each OPEN position at its last price with
exit_reason PAPER_TO_LIVE_CUTOVER (kept in trade history). Places NO broker orders.
"""
import argparse
import logging
import os
import shutil
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("MainLiveCutover")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="Backup DB and close paper positions (default: dry-run)")
    args = ap.parse_args()

    import db.repository as repo
    from db.models import Trade
    from broker.upstox import UpstoxBroker

    positions = repo.load_positions(status="OPEN")
    if not positions:
        log.info("No OPEN positions in the main ledger -- nothing to close.")
        return 0
    broker = UpstoxBroker()
    plan = []
    for p in positions:
        ltp = broker.get_ltp(p.symbol)
        px = float(ltp) if ltp and ltp > 0 else float(p.entry_price)
        gross = (px - p.entry_price) * p.shares
        plan.append((p, px, gross))
        log.info("CLOSE(paper) %-14s shares=%-5d entry=%9.2f exit=%9.2f gross=%9.0f origin=%s",
                 p.symbol, p.shares, p.entry_price, px, gross, getattr(p, "origin", "?"))
    log.info("%d position(s), paper gross P&L %.0f", len(plan), sum(g for _, _, g in plan))
    if not args.apply:
        log.info("DRY RUN -- nothing changed. Re-run with --apply.")
        return 0

    bak = f"{repo.DB_PATH}.pre_live_cutover_{datetime.now():%Y%m%d_%H%M%S}.bak"
    shutil.copy2(repo.DB_PATH, bak)
    log.info("DB backup: %s", bak)
    today = date.today()
    for p, px, gross in plan:
        hold = max(0, (today - p.entry_date).days)
        t = Trade(symbol=p.symbol, sector=p.sector, entry_date=p.entry_date, entry_price=p.entry_price, shares=p.shares,
                  exit_date=today, exit_price=px, gross_pnl=gross, charges=0.0, net_pnl=gross,
                  exit_reason="PAPER_TO_LIVE_CUTOVER", hold_days=hold, slippage_pct=0.0)
        repo.close_position_and_save_trade(p.symbol, t)
    left = repo.load_positions(status="OPEN")
    log.info("Closed. Remaining OPEN positions: %d", len(left))
    return 0 if not left else 2


if __name__ == "__main__":
    sys.exit(main())
