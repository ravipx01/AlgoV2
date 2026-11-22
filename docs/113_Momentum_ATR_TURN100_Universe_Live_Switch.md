# 113 — momentum_atr: TURN100 universe switch (DEPLOYED 2026-11-23 00:2x IST, flag ON)

Date: 2026-11-23. Requested by the user ("make live"), scope confirmed: universe only;
rules, allocation (main: 55%) and everything else unchanged. User explicitly overrode the
2026-10-27 "no live change" rule **for this change only**.

## What changes
- New `momentum_atr/universe_turn.py`: top-N (default 100) by 126-session median turnover, rebuilt on each
  calendar month's last session (data ≤ that close), applied to the next month — identical to the research
  definition (docs/86, `run_dynamic_universe.py::membership`): ≥ 250 bars, min 63 obs, 40% artifact exclusion,
  `.NS` symbols only.
- `config/settings.py`: `MOMENTUM_ATR_UNIVERSE_MODE` (default **"static"** = today's behaviour) and
  `MOMENTUM_ATR_TURN_N` (100).
- `scripts/precompute_momentum_atr_ranking.py`: universe via `select_universe(today)`.
- Snapshots of each month's membership: `data/turn100_snapshots/turn100_<month-end>.json` (gitignored; audit
  trail and failure fallback). No silent fallback to the static list: on failure the latest snapshot is used and
  logged at ERROR; with none, precompute aborts and alerts (existing path).
- Holdings outside the universe are still scored (existing `build_ranking_inputs`), so a monthly rotation does
  not force-sell anything; exits stay governed by the unchanged rank rule.

## Tests
`tests/test_momentum_atr_universe_turn.py`: 9 pass, including **exact parity with the research membership** at
3 month-ends (2025-06-30, 2026-01-30, 2026-08-31) on the stored export, no-look-ahead, artifact, min-history,
holiday/year-boundary month-end, constant-within-month, snapshot fallback/raise, default-is-static.
Pre-existing unrelated failure: `tests/test_core_universe_snapshot.py::test_date_before_core_tracking_start_returns_empty_not_raise`
(also fails on a clean HEAD).

## Read-only check on the real server cache (2026-11-23)
Membership as of 2026-10-30: 100 names, pool 2,705, 51 artifacts excluded, min turnover Rs 188.8 cr
(HDFCBANK, RELIANCE, ICICIBANK, BSE, INFY, BHARTIARTL, SBIN, TCS ...).
Current holdings: IGIL, SAREGAMA, KALYANKJIL, SGFIN, SUNTV — only KALYANKJIL is inside the universe.
Ranking recomputed with the live formula on TURN100 + holdings (last bar 2026-11-19): 55 eligible; top 10 =
SGFIN, SAREGAMA, IGIL, SUNTV, ATHERENERG, KALYANKJIL, BANKBARODA, DIVISLAB, M&M, UNIONBANK; holdings rank
1, 2, 3, 4, 6 -> **no forced exit on day one**; new buys come only from the TURN100 set.

## Evidence for the switch (and its limits)
docs/112 (2022-11 → 2026-11-19, 100% invested, no DD scale, survivorship-flattered): live-style ~520 universe
(point-in-time) ~3% CAGR, −47% MDD, 0.3%/month, Aug–Nov 2026 −27%; TURN100 32.9% CAGR, −38% MDD, 2.8%/month,
62.5% positive months, Aug–Nov 2026 −4.8%. **No live track record for TURN100.** The 3%/month figure is a
backtest average with −24% worst month, not a promise. At main's 55% allocation expect smaller moves
(indicative 18.6% CAGR, −23% MDD from a scaling approximation).

## Rollback
Set `MOMENTUM_ATR_UNIVERSE_MODE=static` in the server `.env` (back up first); effective at the next 08:50
precompute. No code revert needed. Held names stay scored either way.

## Deployment record (2026-11-23)
Commit `12585af` pushed to origin/main (fast-forward; also carried the pre-existing local commit 34c7a60, EC2 schedule script). Server `git pull --ff-only` -> `12585af`, tracked tree clean. `.env` backed up as `.env.bak_20261123_001937_turn100`; `MOMENTUM_ATR_UNIVERSE_MODE=turn100` appended (CAPITAL_ALLOCATION_PCT=0.55 unchanged). Server checks: 8 non-parity tests pass; flag OFF -> 522 names; flag ON -> 100 names (HDFCBANK, RELIANCE, ICICIBANK, BSE, INFY, BHARTIARTL ...), snapshot `data/turn100_snapshots/turn100_2026-10-30.json` written. First live use: 08:50 IST precompute on 2026-11-23.

## Not tested
A full precompute run in turn100 mode against the live broker feed (it writes today's `daily_ranking`); first
live run should be watched (08:50 precompute log, 09:17 run).
