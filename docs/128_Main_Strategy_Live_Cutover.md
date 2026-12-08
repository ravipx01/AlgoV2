# docs/128 — Main strategy LIVE cutover (2026-12-08)
Authorized by the user in-session: "make the live main strategy at 9:17", "use all amount available in account", "sell all etf and the strategy of the etf move paper mode", "finish the cutover now for tomorrow 9:17".
Strategy = docs/126 defaults (RSI exit off, bear swing off), static 504-symbol universe. First live run: 2026-12-09 09:17 IST.

## What changed (commit f6faa4a + ba4b241 on main; server pulled)
- `MAIN_STRATEGY_LIVE_TRADING_ENABLED = True` (commit-gated flag). Revert = set False in a commit; paper mode needs nothing else.
- `MAIN_STRATEGY_LIVE_SINCE = 2026-12-09`: live peak/baseline ignore paper-era snapshots (paper peak ~55k, stale initial_capital 100k). Baseline = max(broker portfolio value, real cash) because broker pv reads 0.0.
- `data.universe.get_main_strategy_symbols()`: live main scores static 504 + LIQUIDBEES only (previous live scored 518 incl. 13 dynamic extras never backtested; paper picks AGARWALEYE/GCSL/RAYMOND came from those extras). `MAIN_UNIVERSE_STATIC_ONLY=0` restores extras.
- `scripts/main_live_cutover.py` closed the 5 virtual paper positions (WELSPUNLIV, RAYMOND, AGARWALEYE, PVRINOX, GCSL; paper gross +2,535; trades kept as PAPER_TO_LIVE_CUTOVER). DB backup `db/trading.db.pre_live_cutover_20261208_130740.bak`.
- `scripts/liquidate_etf_shield.py` sold all ETF Shield holdings at 12:56 IST (NIFTYBEES 29, LOWVOLIETF 377, GOLDBEES 106, LTGILTBEES 291, LIQUIDBEES 7 = ~Rs.44.2k, all COMPLETE). Cash after: Rs.46,771. Broker holdings: none.
- Crontab (backups `crontab_backup_20261208_125717_main_live_cutover.txt`, `..._130753_main_live_schedule.txt`): ETF Shield 09:22 now `--dry-run` (paper); momentum_atr liquidation cron commented; main precompute 09:30 -> 08:50; daily run 14:55 paper -> **09:17 `main.py run --live`**.

## Known risks / limits (not resolved)
- Capital = ALL free account cash (~Rs.46.8k), no cap, by user choice. Backtest MDD 26.99% (fails 20% gate) => a similar drawdown is ~Rs.12.6k. Kill switch 18% still applies.
- Backtest fills at next-day CLOSE; live 09:17 fills near the OPEN -> live results will differ. Backtest uses today's watchlist retroactively; 2025-26 TEST window earned only +5.86% CAGR (control, docs/127).
- No order-free live mode exists; verification = cron integrity OK, live-session audit PASSED, manager live baseline (cash/initial/peak all 46,771, 0 positions). Not verified: an actual live buy/GTT path with the new defaults.
- Stale docstrings still say 14:55/09:30 (main_sla_check.py, dashboard system_health.py); behaviour unaffected.
- Sizing of 5 slots on ~Rs.47k: ~Rs.9k per slot, ~34% cap -> check minimum-lot/price effects on first fills.
