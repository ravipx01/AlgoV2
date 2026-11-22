#!/usr/bin/env python3
"""
Pre-market ranking cron for the standalone momentum x ATR live strategy
(docs/57, docs/58; plan velvet-cooking-minsky). Runs once per weekday
pre-market, AFTER the token pipeline (08:30 refresh, 08:45 verify --
Upstox access tokens expire daily at 3:30 AM IST, so anything scheduled
before the 08:30 refresh would run against a dead/missing token):

  50 8 * * 1-5 cd /home/ubuntu/AlgoV2 && flock -n /tmp/algov2_momentum_atr_precompute.lock \
    -c "timeout 1800 .venv/bin/python scripts/precompute_momentum_atr_ranking.py" \
    >> logs/momentum_atr_precompute.log 2>&1

Split out from scripts/run_momentum_atr_live.py (the 9:17 execution cron)
after the 2026-08-07 first live run took ~10 minutes to score the full
~509-symbol universe (cold OHLCV cache, per-symbol fetch stalls) --
correctness-wise harmless (it finished inside the 900s budget that day),
but it meant order placement didn't start until minutes after 9:17, and a
worse cache day could blow the timeout and silently skip the run. Scoring
uses only the prior COMPLETE daily bar (see momentum_atr/scoring.py) which
is already fixed the moment this runs, however early -- computing it at
08:00 instead of 09:17 changes nothing about which bar gets used, only
gives the slow part a large buffer before the fast part (order placement)
needs to start exactly on time.

Own lock file and own log, never shared with run_momentum_atr_live.py's
-- a stuck precompute must never block or race the execution cron.
"""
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
logger = logging.getLogger("MomentumATRPrecompute")


def _env_prefix() -> str:
    from config.settings import IS_PRODUCTION
    return "" if IS_PRODUCTION else "[LOCAL TEST] "


def _alert_abort(today: date, reason: str) -> None:
    try:
        from notifications.telegram import send_message
        import html
        send_message(
            f"{_env_prefix()}\U0001F6D1 <b>momentum_atr PRECOMPUTE ABORTED -- {today}</b>\n"
            f"Reason: {html.escape(str(reason))}\n\n"
            f"The 9:17 execution cron will find no ranking for today and abort too."
        )
    except Exception as e:
        logger.warning("[momentum_atr] Failed to send precompute abort alert: %s", e)


def _report_holdings(today: date, report: dict) -> None:
    """Log every held symbol that needed special handling (docs/83), and
    alert only on DATA_MISSING -- the one case a human may need to act on."""
    if report["held_outside_universe"]:
        logger.info("[momentum_atr] held but outside today's universe (scored anyway, rank rule decides): %s",
                    report["held_outside_universe"])
    if report["held_volume_floor"]:
        logger.info("[momentum_atr] held but below the 20d volume floor (genuine ineligibility, rank-exits as before): %s",
                    report["held_volume_floor"])
    if report["held_data_missing"]:
        logger.warning("[momentum_atr] held with NO usable data -- will be HELD, not exited, at 09:17: %s",
                       report["held_data_missing"])
        try:
            from notifications.telegram import send_error_alert
            send_error_alert(
                f"momentum_atr {today}: no usable price data for held symbol(s) "
                f"{report['held_data_missing']} (reference bar {report['reference_bar_date']}). "
                "They will be HELD at 09:17 (not treated as rank-exits). Check the data feed."
            )
        except Exception as e:
            logger.warning("[momentum_atr] failed to send held-data-missing alert: %s", e)


def _report_data_gaps(today: date, report: dict) -> None:
    """Universe symbols that could not be ranked on fresh data: no bars at all
    (usually no Upstox instrument key -- renamed, delisted, series change) or
    a stale last bar. They are excluded from the ranking; alert so the feed
    or the universe gets fixed instead of the gap staying silent."""
    stale, no_data = report.get("stale_unheld", {}), report.get("no_data_unheld", [])
    if not stale and not no_data:
        return
    logger.warning("[momentum_atr] excluded from ranking -- stale last bar (vs %s): %s; no data: %s",
                   report["reference_bar_date"], stale, no_data)
    try:
        from notifications.telegram import send_error_alert
        send_error_alert(
            f"momentum_atr {today}: {len(stale) + len(no_data)} universe symbol(s) excluded from "
            f"ranking for missing fresh data (reference bar {report['reference_bar_date']}). "
            f"Stale: {stale}. No data: {no_data}. "
            "Run scripts/audit_symbol_data_freshness.py to see which have no Upstox key."
        )
    except Exception as e:
        logger.warning("[momentum_atr] failed to send data-gap alert: %s", e)


def main() -> int:
    today = date.today()

    from runner.daily_runner import _is_market_holiday
    if _is_market_holiday(today):
        logger.info("=== momentum_atr precompute: market holiday on %s -- no run. ===", today)
        return 0

    from db import momentum_atr_repo as repo
    if repo.load_daily_ranking(today) is not None:
        logger.info("[momentum_atr] ranking for %s already computed -- skipping.", today)
        return 0

    from data.fetcher import get_and_reset_stall_count
    get_and_reset_stall_count()  # clear any count left over from a prior run/import

    try:
        from momentum_atr.scoring import build_ranking_inputs
        from momentum_atr.universe_turn import select_universe

        symbols = select_universe(today)   # "static" (default) or "turn100" -- config.settings
        held = [p.symbol for p in repo.load_positions("OPEN")]
        logger.info("[momentum_atr] scoring %d universe symbols + %d holdings...", len(symbols), len(held))
        ranked, closes, held_report = build_ranking_inputs(symbols, held)
        stalls = get_and_reset_stall_count()
        _report_holdings(today, held_report)
        _report_data_gaps(today, held_report)
        if stalls:
            logger.warning("[momentum_atr] %d symbol(s) hit the 45s fetch stall this run", stalls)
        if len(closes) < 20:
            detail = f"only {len(closes)} symbols scored (need a real universe), {stalls} stalls"
            repo.record_sla_checkpoint(today, "PRECOMPUTE", "ABORTED", detail)
            _alert_abort(today, detail)
            logger.error("[momentum_atr] only %d symbols scored -- aborting", len(closes))
            return 1

        repo.save_daily_ranking(today, ranked, closes)
        logger.info(
            "[momentum_atr] precompute complete: %d scored, top-5 ranked: %s",
            len(closes), ranked[:5],
        )
        repo.record_sla_checkpoint(
            today, "PRECOMPUTE", "OK",
            f"{len(closes)} scored, {stalls} stalls",
        )
    except Exception as e:
        logger.exception("[momentum_atr] precompute crashed")
        repo.record_sla_checkpoint(today, "PRECOMPUTE", "CRASHED", str(e))
        _alert_abort(today, f"Unhandled exception: {e}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
