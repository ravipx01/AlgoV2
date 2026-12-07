# docs/126 — Decision: main strategy defaults = RSI exit OFF + bear swing OFF (2026-12-07)
Decision by user after docs/121-125 research. Two default changes (both env-overridable, both shared by backtest + live runner):
- `strategy/exit.py`: `MOMENTUM_RSI` default 50 → **0** (RSI<50 momentum-decay exit can never fire). Restore: `MOMENTUM_RSI=50`.
- `strategy/defensive_portfolio.py`: `BEAR_SWING_SLOTS` default 2 → **0** (no active trading in BEAR regime; zero-slot guarded in engine and daily_runner). Restore: `BEAR_SWING_SLOTS=2`.
Expected result (full window 2022-01-01→2026-06-04, from docs/123 P5_BEAR): 504 symbols 27.16% CAGR / Sharpe 1.13 / MDD 26.99% / PF 1.87 / win 43.4% / 251 trades;
383 symbols 21.58 / 0.97 / 28.38 / 1.87 / 47.4 / 209. Previous deployed default (RSI exit on, bear swing on): 504 → 17.75 / 0.84 / 31.70 / 1.59 / 39.5 / 375.
For comparison, RSI-off with bear swing ON (the "reference" arm) was higher return but higher drawdown: 504 → 36.33 / 1.31 / 28.81 / 2.07 / 44.2 / 274.
Known risks (not resolved): result is universe-sensitive (baseline TEST flips between 383 and 504 symbols); backtest uses today's watchlist retroactively;
stress scenarios on 504 not run (user waived); drawdown stays ~27-28% (> 20% gate); profit concentrated in ~40 long holds.
Not deployed to the server; paper strategy only (MAIN_STRATEGY_LIVE_TRADING_ENABLED=False). Server .env must be checked for MOMENTUM_RSI / BEAR_SWING_SLOTS overrides before deploy.
