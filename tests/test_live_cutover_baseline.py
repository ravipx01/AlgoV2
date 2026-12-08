"""docs/128: live main-strategy cutover. Paper-era snapshots must not feed live peak/baseline."""
from datetime import date

import pytest

import portfolio.manager as pm_module
from db.models import PortfolioSnapshot
from db.repository import init_db, save_snapshot
from portfolio.manager import PortfolioManager
from tests.test_manager_execution import FakeBroker, isolated_env  # noqa: F401  (autouse fixture)


def _paper_snap(d, value):
    return PortfolioSnapshot(date=d, cash=value, invested=0.0, total_value=value, open_positions=0, strategy_value=value)


def test_live_baseline_ignores_paper_peak_and_uses_real_cash(monkeypatch):
    monkeypatch.setattr(pm_module, "MAIN_STRATEGY_LIVE_SINCE", date(2026, 12, 9))
    save_snapshot(_paper_snap(date(2026, 9, 8), 54950.0))   # paper-era peak
    save_snapshot(_paper_snap(date(2026, 12, 7), 31187.0))
    pm = PortfolioManager(initial_capital=100000.0, broker=FakeBroker(cash=46771.0, portfolio_value=0.0))
    assert pm.initial_capital == 46771.0           # real cash, not stale 100k, even when broker pv reads 0
    assert pm.peak_value == 46771.0                # not the 54,950 paper peak -> no false drawdown


def test_live_second_run_uses_live_snapshots_only(monkeypatch):
    monkeypatch.setattr(pm_module, "MAIN_STRATEGY_LIVE_SINCE", date(2026, 12, 9))
    save_snapshot(_paper_snap(date(2026, 9, 8), 54950.0))
    save_snapshot(_paper_snap(date(2026, 12, 9), 48000.0))  # first live day
    pm = PortfolioManager(initial_capital=100000.0, broker=FakeBroker(cash=47000.0, portfolio_value=0.0))
    assert pm.peak_value == 48000.0


def test_paper_mode_unchanged(monkeypatch):
    monkeypatch.setattr(pm_module, "MAIN_STRATEGY_LIVE_SINCE", date(2026, 12, 9))
    monkeypatch.setattr(pm_module, "MAIN_STRATEGY_PAPER_SINCE", date(2026, 9, 3))
    save_snapshot(_paper_snap(date(2026, 9, 8), 54950.0))
    pm = PortfolioManager(initial_capital=100000.0, broker=None)
    assert pm.peak_value == 54950.0                # paper keeps using paper snapshots
