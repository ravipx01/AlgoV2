"""TURN100 universe for momentum_atr (research: docs/86 definition, docs/112 evidence).

Definition (identical to research/momentum_atr_dynamic_universe/run_dynamic_universe.py::membership):
  * pool      = symbols in the daily OHLCV cache, minus "artifact" symbols (any |daily close
                move| > 40% since WARMUP_FROM -- unadjusted corporate actions / demergers);
  * at each calendar month's LAST trading session, using bars up to and including that close
    only: keep symbols with >= MIN_HISTORY bars, a 126-session median of (close * volume)
    (min 63 observations) and a close on that day; rank by that median, take the top N;
  * that set is the universe for every session of the NEXT calendar month.

Selected by config.settings.MOMENTUM_ATR_UNIVERSE_MODE: "static" (default = today's behaviour,
data.universe.get_all_symbols()) or "turn100". Scoring, ranking, entry/exit and holdings handling
are unchanged: momentum_atr.scoring.build_ranking_inputs still scores current holdings even if
they are outside the universe (no forced exit on a monthly rotation).

No silent fallback to the static universe: if the TURN100 set cannot be computed, the last saved
snapshot is used (and logged loudly); with no snapshot the call raises so precompute aborts and alerts.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd

logger = logging.getLogger("MomentumATRUniverse")

WARMUP_FROM = "2021-06-01"
ARTIFACT_MOVE = 0.40
MIN_HISTORY = 250
TURN_WINDOW = 126
CALENDAR_MIN_SHARE = 0.5   # a date is a trading session if >= 50% of pool symbols have a bar

_SNAP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "turn100_snapshots")


def trading_sessions(close: pd.DataFrame) -> List[date]:
    """Exchange calendar: dates with a Nifty 50 bar if the cache has it, else dates on which at least
    CALENDAR_MIN_SHARE of the best-covered date's symbols have a close."""
    if "Nifty 50" in close.columns and close["Nifty 50"].notna().sum() > 250:
        idx = close.index[close["Nifty 50"].notna()]
    else:
        cnt = close.notna().sum(axis=1)
        idx = cnt.index[cnt >= CALENDAR_MIN_SHARE * cnt.max()]
    return [d.date() if hasattr(d, "date") else d for d in idx]


def month_end_before(sessions: Sequence[date], today: date) -> Optional[date]:
    """Last trading session of the calendar month preceding `today`'s month."""
    prev = [d for d in sessions if (d.year, d.month) < (today.year, today.month)]
    return prev[-1] if prev else None


def artifact_symbols(close: pd.DataFrame) -> List[str]:
    return sorted(s for s in close.columns if (close[s].dropna().pct_change().abs() > ARTIFACT_MOVE).any())


def members_as_of(close: pd.DataFrame, volume: pd.DataFrame, as_of: date, n: int = 100,
                  exclude_artifacts: bool = True) -> Tuple[List[str], dict]:
    """Top-N by 126-session median turnover as of the `as_of` close. Uses bars <= as_of only."""
    ts = pd.Timestamp(as_of)
    sess = [pd.Timestamp(d) for d in trading_sessions(close) if pd.Timestamp(d) <= ts]
    close = close.loc[close.index <= ts]
    art = artifact_symbols(close) if exclude_artifacts else []
    close = close.reindex(sess)                       # research reindexes to trading sessions
    volume = volume.reindex(sess)[close.columns]
    cols = [s for s in close.columns if s.endswith(".NS") and s not in set(art)]
    c, v = close[cols], volume[cols]
    turn = (c * v).rolling(TURN_WINDOW, min_periods=TURN_WINDOW // 2).median()
    hist = c.notna().sum(axis=0)                       # bars since WARMUP_FROM (caller's load window)
    last = c.iloc[-1]
    ok = (hist >= MIN_HISTORY) & turn.iloc[-1].notna() & last.notna()
    top = turn.iloc[-1][ok].sort_values(ascending=False).index[:n]
    info = {"as_of": str(as_of), "n": int(len(top)), "pool": int(len(cols)), "artifacts_excluded": len(art),
            "min_turnover_cr": round(float(turn.iloc[-1][top].min()) / 1e7, 2) if len(top) else None}
    return list(top), info


def load_bars(conn, end: Optional[date] = None, table: str = "ohlcv_cache") -> Tuple[pd.DataFrame, pd.DataFrame]:
    q = f"select symbol, date, close, volume from {table} where date >= ?"
    args: list = [WARMUP_FROM]
    if end is not None:
        q += " and date <= ?"; args.append(str(end))
    df = pd.read_sql_query(q, conn, params=args, parse_dates=["date"])
    df = df.drop_duplicates(["symbol", "date"], keep="last")
    return (df.pivot(index="date", columns="symbol", values="close").sort_index(),
            df.pivot(index="date", columns="symbol", values="volume").sort_index())


def _snapshot_path(month_end: date) -> str:
    return os.path.join(_SNAP_DIR, f"turn100_{month_end.isoformat()}.json")


def _save_snapshot(month_end: date, members: List[str], info: dict) -> None:
    try:
        os.makedirs(_SNAP_DIR, exist_ok=True)
        with open(_snapshot_path(month_end), "w") as f:
            json.dump({"as_of": str(month_end), "info": info, "members": members}, f)
    except Exception as e:  # audit aid only
        logger.warning("[turn100] could not write snapshot: %s", e)


def _load_latest_snapshot() -> Optional[List[str]]:
    try:
        files = sorted(x for x in os.listdir(_SNAP_DIR) if x.startswith("turn100_") and x.endswith(".json"))
        if files:
            with open(os.path.join(_SNAP_DIR, files[-1])) as f:
                return json.load(f)["members"]
    except Exception:
        pass
    return None


def turn100_universe(today: date, n: int = 100, conn=None) -> List[str]:
    """Universe for `today` = top-N as of the previous calendar month's last session."""
    snap_ok = False
    try:
        if conn is None:
            from db.repository import get_connection
            conn = get_connection()
        close, volume = load_bars(conn, end=today)       # data up to today; membership uses <= month-end
        sessions = trading_sessions(close)
        me = month_end_before(sessions, today)
        if me is None:
            raise RuntimeError("no completed month in the price cache")
        existing = _snapshot_path(me)
        if os.path.exists(existing):
            with open(existing) as f:
                return json.load(f)["members"]
        members, info = members_as_of(close, volume, me, n)
        if len(members) < max(1, n // 2):
            raise RuntimeError(f"only {len(members)} members computed as of {me}")
        _save_snapshot(me, members, info)
        snap_ok = True
        logger.info("[turn100] universe for %s from %s close: %d names (min turnover Rs %s cr, %d artifacts excluded)",
                    today, me, len(members), info["min_turnover_cr"], info["artifacts_excluded"])
        return members
    except Exception as e:
        fallback = _load_latest_snapshot() if not snap_ok else None
        if fallback:
            logger.error("[turn100] FAILED to compute (%s) -- using the latest saved snapshot (%d names)", e, len(fallback))
            return fallback
        raise


def select_universe(today: date) -> List[str]:
    """Entry point used by scripts/precompute_momentum_atr_ranking.py."""
    from config.settings import MOMENTUM_ATR_TURN_N, MOMENTUM_ATR_UNIVERSE_MODE
    if MOMENTUM_ATR_UNIVERSE_MODE == "turn100":
        return turn100_universe(today, n=MOMENTUM_ATR_TURN_N)
    from data.universe import get_all_symbols
    return get_all_symbols()
