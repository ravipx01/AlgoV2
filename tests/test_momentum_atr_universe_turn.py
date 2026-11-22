"""momentum_atr.universe_turn -- TURN100 universe (docs/86, docs/112)."""
import json
import os
import sqlite3
import sys
from datetime import date

import numpy as np
import pandas as pd
import pytest

from momentum_atr import universe_turn as ut

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _frames(n_days=400, n_syms=30, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=n_days)
    syms = [f"S{i:02d}.NS" for i in range(n_syms)]
    close = pd.DataFrame(100 + rng.normal(0, 0.5, (n_days, n_syms)).cumsum(0) * 0.1, index=idx, columns=syms)
    scale = np.linspace(1_000, 100_000, n_syms)          # S29 most liquid
    volume = pd.DataFrame(np.tile(scale, (n_days, 1)), index=idx, columns=syms)
    close["Nifty 50"] = 20_000.0
    volume["Nifty 50"] = 0.0
    return close, volume


def test_top_n_by_turnover_and_excludes_index_symbol():
    close, volume = _frames()
    members, info = ut.members_as_of(close, volume, close.index[-1].date(), n=5)
    assert members == ["S29.NS", "S28.NS", "S27.NS", "S26.NS", "S25.NS"]
    assert "Nifty 50" not in members and info["n"] == 5


def test_uses_only_bars_up_to_as_of():
    close, volume = _frames()
    as_of = close.index[300].date()
    base, _ = ut.members_as_of(close, volume, as_of, n=5)
    v2 = volume.copy(); c2 = close.copy()
    v2.iloc[301:, 0] = 1e12                             # future liquidity spike in S00
    c2.iloc[301:, 1] = c2.iloc[301:, 1] * 3             # future artifact in S01
    again, _ = ut.members_as_of(c2, v2, as_of, n=5)
    assert base == again


def test_artifact_symbol_excluded():
    close, volume = _frames()
    close.iloc[200:, close.columns.get_loc("S29.NS")] *= 0.4   # -60% one-day move
    members, info = ut.members_as_of(close, volume, close.index[-1].date(), n=3)
    assert "S29.NS" not in members and members[0] == "S28.NS" and info["artifacts_excluded"] == 1


def test_min_history_excludes_new_listing():
    close, volume = _frames()
    close.loc[close.index[:300], "S29.NS"] = np.nan             # only 100 bars of history
    members, _ = ut.members_as_of(close, volume, close.index[-1].date(), n=3)
    assert "S29.NS" not in members


def test_month_end_before_handles_holidays_and_year_boundary():
    sessions = [date(2025, 12, 30), date(2025, 12, 31), date(2026, 1, 2), date(2026, 1, 30), date(2026, 2, 2)]
    assert ut.month_end_before(sessions, date(2026, 1, 5)) == date(2025, 12, 31)
    assert ut.month_end_before(sessions, date(2026, 2, 2)) == date(2026, 1, 30)
    assert ut.month_end_before(sessions, date(2025, 12, 1)) is None


def _db(close, volume):
    conn = sqlite3.connect(":memory:")
    conn.execute("create table ohlcv_cache (symbol text, date text, open real, high real, low real, close real, volume integer)")
    rows = []
    for s in close.columns:
        for d, c in close[s].dropna().items():
            rows.append((s, d.strftime("%Y-%m-%d"), c, c, c, c, int(volume.loc[d, s])))
    conn.executemany("insert into ohlcv_cache values (?,?,?,?,?,?,?)", rows)
    return conn


def test_universe_constant_within_month_changes_on_new_month(tmp_path, monkeypatch):
    monkeypatch.setattr(ut, "_SNAP_DIR", str(tmp_path))
    monkeypatch.setattr(ut, "WARMUP_FROM", "2025-01-01")
    close, volume = _frames(n_days=420)
    conn = _db(close, volume)
    a = ut.turn100_universe(date(2026, 4, 6), n=5, conn=conn)
    b = ut.turn100_universe(date(2026, 4, 20), n=5, conn=conn)
    assert a == b                                         # same month -> same set (snapshot reused)
    assert os.path.exists(os.path.join(str(tmp_path), "turn100_2026-03-31.json"))
    # liquidity ranking flips; next month must pick it up
    volume2 = volume.copy(); volume2.loc[volume2.index >= "2026-01-15", "S00.NS"] = 1e9   # > 63 of the last 126 sessions by Apr 30 only
    conn2 = _db(close, volume2)
    c = ut.turn100_universe(date(2026, 5, 4), n=5, conn=conn2)
    assert "S00.NS" not in a and "S00.NS" in c


def test_failure_falls_back_to_snapshot_else_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(ut, "_SNAP_DIR", str(tmp_path))
    broken = sqlite3.connect(":memory:")                  # no table -> read fails
    with pytest.raises(Exception):
        ut.turn100_universe(date(2026, 4, 6), n=5, conn=broken)
    os.makedirs(str(tmp_path), exist_ok=True)
    with open(os.path.join(str(tmp_path), "turn100_2026-02-27.json"), "w") as f:
        json.dump({"as_of": "2026-02-27", "info": {}, "members": ["A.NS", "B.NS"]}, f)
    assert ut.turn100_universe(date(2026, 4, 6), n=5, conn=broken) == ["A.NS", "B.NS"]


def test_select_universe_default_is_static(monkeypatch):
    import config.settings as st
    assert st.MOMENTUM_ATR_UNIVERSE_MODE == "static"       # default must not change live behaviour
    monkeypatch.setattr(st, "MOMENTUM_ATR_UNIVERSE_MODE", "static")
    called = {}
    monkeypatch.setattr(ut, "turn100_universe", lambda *a, **k: called.setdefault("turn", True) or [])
    from data import universe
    monkeypatch.setattr(universe, "get_all_symbols", lambda: ["X.NS"])
    assert ut.select_universe(date(2026, 4, 6)) == ["X.NS"] and "turn" not in called


EXPORT = os.path.join(ROOT, "data", "research_cache", "ohlcv_export_20261012.db")


@pytest.mark.skipif(not os.path.exists(EXPORT), reason="research export DB not present")
def test_parity_with_research_membership():
    """Live function == research run_dynamic_universe.membership() on the stored export (TURN100)."""
    sys.path.insert(0, os.path.join(ROOT, "research", "momentum_atr_dynamic_universe"))
    sys.path.insert(0, os.path.join(ROOT, "research", "momentum_atr_universe_audit"))
    import run_dynamic_universe as D
    U = D.U
    conn = sqlite3.connect(f"file:{EXPORT}?mode=ro", uri=True)
    for as_of in (date(2025, 6, 30), date(2026, 1, 30), date(2026, 8, 31)):
        close, volume = ut.load_bars(conn, end=as_of, table="ohlcv")
        mine, _ = ut.members_as_of(close, volume, as_of, n=100)
        U.END = str(date.fromordinal(as_of.toordinal() + 6))   # include the next session so the month-end set has an effective day
        data = U.load_cache(EXPORT)
        art = set(U.artifact_symbols(data))
        pool = sorted(set(data) - art)
        research = set(U.load_universe())
        cal = pd.DataFrame({s: data[s]["close"] for s in research if s in data}).notna().sum(axis=1)
        all_ts = [d for d in cal.index if cal[d] >= 0.5 * len(research)]
        mm, _ = D.membership(data, pool, all_ts, 100)
        nxt = [d for d in mm if d.date() > as_of]
        ref = mm[min(nxt)] if nxt else None
        # research builds members at the month-end session `as_of` and applies from the next session
        assert ref is not None, as_of
        assert set(mine) == set(ref), (as_of, sorted(set(mine) ^ set(ref))[:10])
