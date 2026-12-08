"""docs/128: live main strategy scores the static watchlist only (the tested 504), not dynamic extras."""
import data.universe as u


def test_static_only_by_default(monkeypatch):
    monkeypatch.delenv("MAIN_UNIVERSE_STATIC_ONLY", raising=False)
    monkeypatch.setattr(u, "get_all_symbols", lambda: u.ALL_SYMBOLS + ["EXTRA.NS"])
    out = u.get_main_strategy_symbols()
    assert out == list(u.ALL_SYMBOLS) and "EXTRA.NS" not in out


def test_flag_off_restores_dynamic_extras(monkeypatch):
    monkeypatch.setenv("MAIN_UNIVERSE_STATIC_ONLY", "0")
    monkeypatch.setattr(u, "get_all_symbols", lambda: u.ALL_SYMBOLS + ["EXTRA.NS"])
    assert "EXTRA.NS" in u.get_main_strategy_symbols()
