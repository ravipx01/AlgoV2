"""Unit tests for the ETF Shield multi-asset + 200-DMA trend strategy."""
from datetime import date
from types import SimpleNamespace

import pytest

from broker.base import OrderResult, OrderStatus
from etf_shield.runner import run_rebalance
from etf_shield.strategy import (
    GILT_SYMBOL,
    GOLD_SYMBOL,
    LIQUID_SYMBOL,
    LOWVOL_SYMBOL,
    NIFTY_SYMBOL,
    compute_target_weights,
    plan_rebalance,
)


def test_compute_target_weights_bull_and_defensive():
    bull_closes = [100.0] * 199 + [110.0]
    w_bull = compute_target_weights(bull_closes)
    assert pytest.approx(sum(w_bull.values())) == 1.0
    assert w_bull[NIFTY_SYMBOL] == 0.20
    assert w_bull[LOWVOL_SYMBOL] == 0.20
    assert w_bull[LIQUID_SYMBOL] == 0.15

    bear_closes = [100.0] * 199 + [90.0]
    w_bear = compute_target_weights(bear_closes)
    assert pytest.approx(sum(w_bear.values())) == 1.0
    assert w_bear[NIFTY_SYMBOL] == 0.10
    assert w_bear[LOWVOL_SYMBOL] == 0.10
    assert w_bear[LIQUID_SYMBOL] == 0.35


def test_compute_target_weights_rejects_short_history():
    with pytest.raises(ValueError):
        compute_target_weights([100.0] * 199)


def test_plan_rebalance_ignores_unrelated_holdings_and_buys_sells_in_order():
    prices = {
        NIFTY_SYMBOL: 300.0,
        LOWVOL_SYMBOL: 25.0,
        GOLD_SYMBOL: 100.0,
        GILT_SYMBOL: 30.0,
        LIQUID_SYMBOL: 1000.0,
    }
    weights = compute_target_weights([100.0] * 199 + [110.0])  # BULL: 20/20/25/20/15
    plan = plan_rebalance(
        broker_cash=27_000.0,
        etf_holdings={LIQUID_SYMBOL: 23, "IGIL.NS": 12},
        prices=prices,
        target_weights=weights,
    )
    assert plan["total_capital"] == 50_000.0
    sides = [o.side for o in plan["orders"]]
    assert sides[0] == "SELL"
    assert plan["orders"][0].symbol == LIQUID_SYMBOL
    assert all(s == "BUY" for s in sides[1:])
    assert plan["projected_cash"] >= 200.0


def test_plan_rebalance_drift_band_prevents_churn():
    prices = {
        NIFTY_SYMBOL: 250.0,
        LOWVOL_SYMBOL: 25.0,
        GOLD_SYMBOL: 100.0,
        GILT_SYMBOL: 25.0,
        LIQUID_SYMBOL: 1000.0,
    }
    weights = compute_target_weights([100.0] * 199 + [110.0])
    holdings = {
        NIFTY_SYMBOL: 40,
        LOWVOL_SYMBOL: 400,
        GOLD_SYMBOL: 125,
        GILT_SYMBOL: 400,
        LIQUID_SYMBOL: 7,
    }
    plan = plan_rebalance(500.0, holdings, prices, weights)
    assert plan["orders"] == []


class _MockBroker:
    def __init__(self, cash=27000.0, post_sell_cash=None):
        self.cash = cash
        self.post_sell_cash = post_sell_cash
        self.holdings_qty = {LIQUID_SYMBOL: 23}
        self.placed = []

    def get_available_cash_or_none(self):
        return self.cash

    def get_net_holdings_or_none(self):
        out = [SimpleNamespace(symbol="IGIL.NS", quantity=12, ltp=420.0)]
        for s, q in self.holdings_qty.items():
            if q > 0:
                out.append(SimpleNamespace(symbol=s, quantity=q, ltp=self.get_ltp(s)))
        return out

    def get_ltp(self, sym):
        return {
            NIFTY_SYMBOL: 294.0,
            LOWVOL_SYMBOL: 23.0,
            GOLD_SYMBOL: 100.0,
            GILT_SYMBOL: 30.0,
            LIQUID_SYMBOL: 1000.0,
        }[sym]

    def place_order(self, req):
        self.placed.append(req)
        px = self.get_ltp(req.symbol)
        if req.side.value == "SELL":
            self.holdings_qty[req.symbol] = max(0, self.holdings_qty.get(req.symbol, 0) - req.quantity)
            if self.post_sell_cash is not None:
                self.cash = self.post_sell_cash
            else:
                self.cash += req.quantity * px * 0.80  # simulate 80% immediate credit
        else:
            self.holdings_qty[req.symbol] = self.holdings_qty.get(req.symbol, 0) + req.quantity
            self.cash -= req.quantity * px
        return OrderResult(
            order_id=f"ORD-{len(self.placed)}",
            status=OrderStatus.COMPLETE,
            symbol=req.symbol,
            side=req.side,
            requested_qty=req.quantity,
            filled_qty=req.quantity,
            avg_price=px,
        )


def test_runner_settled_cash_rebalance_and_intra_month_topup(tmp_path, monkeypatch):
    monkeypatch.setattr("etf_shield.runner._notify", lambda msg: None)
    db = str(tmp_path / "shield.db")
    broker = _MockBroker(cash=27_000.0)
    closes = [100.0] * 199 + [105.0]

    dry = run_rebalance(broker, date(2026, 11, 26), dry_run=True, nifty_closes=closes, db_path=db, poll_wait=0)
    assert dry["regime"] == "BULL"
    assert len(dry["orders"]) > 0
    assert broker.placed == []

    # Live run respects 80% settled cash after SELLs, never overspending broker cash
    live = run_rebalance(broker, date(2026, 11, 27), dry_run=False, nifty_closes=closes, db_path=db, poll_wait=0)
    assert broker.cash >= 200.0
    assert live["mode"] == "LIVE_REBALANCE"

    # Same month with low cash (<2500) skips cleanly
    broker.cash = 500.0
    skip = run_rebalance(broker, date(2026, 11, 28), dry_run=False, nifty_closes=closes, db_path=db, poll_wait=0)
    assert skip["skipped"] is True

    # Same month when T+1 cash settles (>=2500) triggers BUY-only top-up
    broker.cash = 4000.0
    topup = run_rebalance(broker, date(2026, 11, 30), dry_run=False, nifty_closes=closes, db_path=db, poll_wait=0)
    assert topup["mode"] == "LIVE_TOPUP"
    assert all(o["side"] == "BUY" for o in topup["orders"])


def test_order_status_returns_order_result_and_unknown_falls_back_to_book(tmp_path, monkeypatch):
    monkeypatch.setattr("etf_shield.runner._notify", lambda msg: None)
    db = str(tmp_path / "shield2.db")

    class _RealisticUpstoxMock(_MockBroker):
        def place_order(self, req):
            super().place_order(req)
            # UpstoxBroker.place_order returns OPEN with filled_qty=0 initially
            return OrderResult(
                order_id=f"UP-{len(self.placed)}",
                status=OrderStatus.OPEN,
                symbol=req.symbol,
                side=req.side,
                requested_qty=req.quantity,
                filled_qty=0,
                avg_price=0.0,
            )

        def get_order_status(self, order_id):
            # Simulate 404 UNKNOWN on first order, OrderResult(COMPLETE) on others
            if order_id == "UP-1":
                return OrderResult(order_id=order_id, status=OrderStatus.UNKNOWN, symbol="", side=None, requested_qty=0)
            req = self.placed[int(order_id.split("-")[1]) - 1]
            return OrderResult(
                order_id=order_id, status=OrderStatus.COMPLETE, symbol=req.symbol,
                side=req.side, requested_qty=req.quantity, filled_qty=req.quantity,
                avg_price=self.get_ltp(req.symbol),
            )

        def find_order_in_book(self, order_id):
            req = self.placed[int(order_id.split("-")[1]) - 1]
            return OrderResult(
                order_id=order_id, status=OrderStatus.COMPLETE, symbol=req.symbol,
                side=req.side, requested_qty=req.quantity, filled_qty=req.quantity,
                avg_price=self.get_ltp(req.symbol),
            )

    broker = _RealisticUpstoxMock(cash=27_000.0)
    closes = [100.0] * 199 + [105.0]
    res = run_rebalance(broker, date(2026, 11, 27), dry_run=False, nifty_closes=closes, db_path=db, poll_wait=0)
    assert res["mode"] == "LIVE_REBALANCE"
    assert all(ex["status"] == "COMPLETE" and ex["filled_qty"] > 0 for ex in res["executed"])


def test_rejected_order_does_not_lock_month(tmp_path, monkeypatch):
    monkeypatch.setattr("etf_shield.runner._notify", lambda msg: None)
    db = str(tmp_path / "shield3.db")

    class _RejectingBroker(_MockBroker):
        def place_order(self, req):
            super().place_order(req)
            return OrderResult(
                order_id="", status=OrderStatus.REJECTED,
                symbol=req.symbol, side=req.side, requested_qty=req.quantity,
                rejection_reason="margin",
            )

    broker = _RejectingBroker(cash=27_000.0)
    closes = [100.0] * 199 + [105.0]
    res = run_rebalance(broker, date(2026, 11, 27), dry_run=False, nifty_closes=closes, db_path=db, poll_wait=0)
    assert res["mode"] == "LIVE_REBALANCE_PARTIAL"
    from etf_shield.runner import last_live_rebalance_month
    assert last_live_rebalance_month(db) is None


def test_small_3etf_profile_for_7400_capital(tmp_path, monkeypatch):
    monkeypatch.setattr("etf_shield.runner._notify", lambda msg: None)
    db = str(tmp_path / "shield_small.db")
    broker = _MockBroker(cash=7_400.0)
    broker.holdings_qty = {}
    closes = [100.0] * 199 + [105.0]
    res = run_rebalance(
        broker, date(2026, 11, 27), dry_run=True, nifty_closes=closes,
        db_path=db, poll_wait=0, profile="small_3etf",
    )
    syms = {o["symbol"] for o in res["orders"]}
    assert syms == {LOWVOL_SYMBOL, GOLD_SYMBOL, LIQUID_SYMBOL}
    assert res["target_weights"][LOWVOL_SYMBOL] == 0.40
    assert res["target_weights"][GOLD_SYMBOL] == 0.35
    assert res["target_weights"][LIQUID_SYMBOL] == 0.25
