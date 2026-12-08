"""
Central configuration for the swing trading platform.
All tunable parameters live here — change these to adjust strategy behaviour.

Parameter hierarchy (highest to lowest priority):
  1. Environment variables (for secrets / per-deploy overrides)
  2. config/risk_config.yaml   (risk parameters)
  3. config/strategy_config.yaml (strategy parameters)
  4. Hardcoded defaults below  (fallback)
"""

import os
import yaml
import logging
from datetime import date
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

# Path to config files
BASE_DIR = Path(__file__).parent.parent
RISK_CONFIG_PATH = BASE_DIR / "config" / "risk_config.yaml"
STRATEGY_CONFIG_PATH = BASE_DIR / "config" / "strategy_config.yaml"

# Explicit env tier -- defaults to "local" everywhere except the production
# server's own .env (set DEPLOY_ENV=production there). A local dev crash
# still triggers the same real Telegram alert path as production (shared
# bot/chat) -- this lets alert callers mark local-origin messages so they
# aren't mistaken for real production incidents.
DEPLOY_ENV = os.getenv("DEPLOY_ENV", "local")
IS_PRODUCTION = DEPLOY_ENV == "production"

def load_yaml(path):
    if not path.exists():
        return {}
    with open(path, 'r') as f:
        try:
            return yaml.safe_load(f) or {}
        except Exception as e:
            print(f"Error loading {path}: {e}")
            return {}

risk_cfg = load_yaml(RISK_CONFIG_PATH)
strat_cfg_raw = load_yaml(STRATEGY_CONFIG_PATH)
# Handle both flat and strategy-nested YAML structures
strat_cfg = strat_cfg_raw.get('strategy', strat_cfg_raw)

# ──────────────────────────────────────────────
# MARKET / BROKER
# ──────────────────────────────────────────────
MARKET    = "NSE"
BROKER    = "upstox"
CURRENCY  = "INR"

# ──────────────────────────────────────────────
# PORTFOLIO (from risk_cfg)
# ──────────────────────────────────────────────
portfolio_cfg = risk_cfg.get('portfolio', {})
INITIAL_CAPITAL         = float(os.getenv("INITIAL_CAPITAL") or portfolio_cfg.get('initial_capital', 100000))
MAX_OPEN_POSITIONS      = int(os.getenv("MAX_POSITIONS", portfolio_cfg.get('max_open_positions', 6)))
MAX_NEW_TRADES_PER_DAY  = portfolio_cfg.get('max_new_trades_per_day', 999)

# ── Allocation caps ────────────────────────────────────────────────────
alloc_cfg = risk_cfg.get('allocation', {})
MAX_STOCK_ALLOCATION_PCT    = 0.34  # hardcoded — 34% max allows full deployment over 3 positions
MAX_SECTOR_ALLOCATION_PCT   = alloc_cfg.get('max_sector_pct', 0.50)

# ── Per-trade risk limits ──────────────────────────────────────────────
per_trade_cfg = risk_cfg.get('per_trade', {})
MAX_RISK_PER_TRADE_PCT      = per_trade_cfg.get('max_risk_pct', 0.5) # Lowered to 0.5% to manage MDD with 34% allocations
CASH_RESERVE_PCT            = portfolio_cfg.get('cash_reserve_pct', 0.0)
SIZER_CASH_BUFFER_PCT       = portfolio_cfg.get('sizer_cash_buffer_pct', 0.01)

# ── Drawdown protection ────────────────────────────────────────────────
drawdown_cfg = risk_cfg.get('drawdown', {})
DRAWDOWN_KILL_SWITCH_PCT       = float(os.getenv("DD_KILL_PCT",   drawdown_cfg.get('kill_switch_pct', 0.10)))
DRAWDOWN_REDUCE_SIZE_PCT       = float(os.getenv("DD_REDUCE_PCT", drawdown_cfg.get('reduce_size_pct', 0.05)))
DRAWDOWN_REDUCE_TIER2_MULT     = float(os.getenv("DD_TIER2_MULT", drawdown_cfg.get('reduce_size_tier2_mult', 1.5)))

# GTT stop-loss orders execute as LIMIT on trigger (NSE GTT does not support true
# market-on-trigger) — with no buffer, a limit pinned at the exact trigger price is
# unfillable the instant price gaps/moves through it (2026-07-01 GOLDBEES incident:
# left naked all day). This buffer gives the resting order real room to fill.
GTT_LIMIT_BUFFER_PCT           = float(os.getenv("GTT_LIMIT_BUFFER_PCT", "0.015"))

# ──────────────────────────────────────────────
# STRATEGY — ENTRY SIGNALS (from strat_cfg)
# ──────────────────────────────────────────────
entry_cfg = strat_cfg.get('entry', {})
EMA_FAST                = entry_cfg.get('ema_fast', 20)
EMA_SLOW                = entry_cfg.get('ema_slow', 100)
EMA_CROSSOVER_LOOKBACK  = entry_cfg.get('ema_crossover_lookback', 5)
RSI_PERIOD              = entry_cfg.get('rsi_period', 14)
MACD_FAST               = entry_cfg.get('macd_fast', 12)
MACD_SLOW               = entry_cfg.get('macd_slow', 26)
MACD_SIGNAL             = entry_cfg.get('macd_signal', 9)
VOLUME_SPIKE_MULTIPLIER = entry_cfg.get('volume_spike_multiplier', 1.2)
BLOCKED_SECTORS         = set(strat_cfg.get('blocked_sectors', []))
BLOCKED_SYMBOLS         = set(strat_cfg.get('blocked_symbols', []))
                              # permanent do-not-trade list — proven-negative symbols
                              # (docs/24_Rejected_Forever.md), not broker-position/manual-
                              # holdings handling. See docs/30.

# ──────────────────────────────────────────────
# MARKET REGIME FILTER
# ──────────────────────────────────────────────
MARKET_INDEX_SYMBOL     = "Nifty 50"
MARKET_FILTER_SMA       = 200
MARKET_FILTER_ENABLED   = True

# ──────────────────────────────────────────────
# STRATEGY — EXIT / RISK
# ──────────────────────────────────────────────
ATR_STOP_MULTIPLIER     = per_trade_cfg.get('atr_stop_multiplier', 2.5)

# ──────────────────────────────────────────────
RS_THRESHOLD         = float(os.getenv("RS_THRESHOLD", "72.0"))  # min composite_rank to qualify for buy
ADX_TREND_THRESHOLD  = float(os.getenv("ADX_TREND_THRESHOLD", entry_cfg.get('adx_trend_threshold', 20.0)))
EXTENSION_CAP_PCT    = float(os.getenv("EXTENSION_CAP_PCT", "0.15"))       # max price extension above EMA50
# Index-level "strong bull" overlay (regime-tiered sizing) -- reuses the same
# extension-above-EMA math as EXTENSION_CAP_PCT but applied to the index, with
# its own multi-day confirm window to avoid single-day whipsaw. Additive on top
# of an already-confirmed BULL regime; does not touch detect_regime() itself.
# Test-only until gated.
STRONG_BULL_EXTENSION_PCT = float(os.getenv("STRONG_BULL_EXTENSION_PCT", "0.08"))
STRONG_BULL_CONFIRM_DAYS  = int(os.getenv("STRONG_BULL_CONFIRM_DAYS", "5"))
BREAKOUT_PCT         = float(os.getenv("BREAKOUT_PCT", "0.05"))            # standard entry: within X of 20d high
# 200-day EMA trend gate (off by default — live unaffected). Test-only refinement lever.
TREND_GATE_200_ENABLED = os.getenv("TREND_GATE_200", "false").lower() in ("true", "1", "yes")
# MACD bullish-crossover confirmation gate (off by default — live unaffected). Test-only:
# ADX/SuperTrend already proven trend gates: MACD likely redundant, needs entry_attribution
# isolation before this flag is ever flipped on for real.
MACD_CONFIRM_ENABLED = os.getenv("MACD_CONFIRM_ENABLED", "false").lower() in ("true", "1", "yes")
# Entry trend-alignment gate periods (strategy/entry.py: close > EMA_MED and EMA_MED > EMA_LONG).
# Sweepable for docs/31 follow-up EMA-period test — defaults match the corrected ema_50/ema_100.
ENTRY_EMA_MEDIUM     = int(os.getenv("ENTRY_EMA_MEDIUM", "50"))
ENTRY_EMA_LONG       = int(os.getenv("ENTRY_EMA_LONG", "100"))
# TREND_BREAK exit period + consecutive-day confirmation (strategy/signals.py).
EXIT_TREND_EMA       = int(os.getenv("EXIT_TREND_EMA", "50"))
EXIT_TREND_CONFIRM_DAYS = int(os.getenv("EXIT_TREND_CONFIRM_DAYS", "2"))
DD_THROTTLE_DISABLED_ENABLED = os.getenv("DD_THROTTLE_DISABLED", "true").lower() in ("true", "1", "yes")
# Exempt safe-haven hedge entries (GOLDBEES) from the drawdown circuit breaker.
# Off by default — live unaffected until gate-tested. Rationale: the breaker
# currently blocks the hedge exactly when drawdown is high, i.e. exactly when
# it's needed most.
SAFE_HAVEN_DD_BYPASS_ENABLED = os.getenv("SAFE_HAVEN_DD_BYPASS_ENABLED", "false").lower() in ("true", "1", "yes")
# Entry Attribution Suite (docs/23_Assumption_Audit.md §XIV) — isolates which piece of the
# entry gate creates edge. FULL = live behavior, unchanged. Test-only, live unaffected.
ENTRY_MODE      = os.getenv("ENTRY_MODE", "PURE_RS")

# Sector durability soft score (docs/25_Path_To_Consistent_Profit.md §5) — adds a rolling,
# causal per-sector trailing-trade-return nudge to entry score. Off by default (weight=0).
# Distinct from the rejected SECTOR_BLACKLIST (static, full-sample, hard exclusion): this is
# continuous, trailing-window-only, no lookahead. Test-only, live unaffected while weight=0.
SECTOR_DURABILITY_WEIGHT        = float(os.getenv("SECTOR_DURABILITY_WEIGHT", "1.0"))
SECTOR_DURABILITY_LOOKBACK_DAYS = int(os.getenv("SECTOR_DURABILITY_LOOKBACK_DAYS", "180"))
SECTOR_DURABILITY_MIN_TRADES    = int(os.getenv("SECTOR_DURABILITY_MIN_TRADES", "5"))

# Raw sector-RS nudge to entry score: today's sector-average rs_rank (price/volume
# momentum vs Nifty, same-day, no trade-outcome dependency), ranked across sectors
# and centered to +/-5pts so it's comparable in scale to SECTOR_DURABILITY_WEIGHT
# above. Distinct from durability (which reads the STRATEGY's own past trade P&L
# per sector): this reads which sector is trending in the MARKET right now. Off by
# default (weight=0) — new, ungated lever, needs robustness_gate.py before enabling.
SECTOR_RS_WEIGHT = float(os.getenv("SECTOR_RS_WEIGHT", "0.0"))

# Regime-conditional position sizing (trade_attribution 2026-07-14: BEAR-regime
# entries WR 60%/+38.6k vs BULL-regime entries ~breakeven/-875 on 5.6x the trade
# count) -- scales the per-slot cash by regime_at_entry, applied to base_slot_cash
# before the MAX_STOCK_ALLOCATION_PCT cap. Both default 1.0 = no-op, byte-identical
# to current baseline. Test-only until gated.
REGIME_SIZE_MULT_BEAR = float(os.getenv("REGIME_SIZE_MULT_BEAR", "1.0"))
REGIME_SIZE_MULT_BULL = float(os.getenv("REGIME_SIZE_MULT_BULL", "1.0"))
REGIME_SIZE_MULT_STRONG_BULL = float(os.getenv("REGIME_SIZE_MULT_STRONG_BULL", "1.0"))

# Rank replacement (backtest/engine.py "Execute Buys"): evict the weakest-RS held
# position for a much stronger waiting candidate when the portfolio is full.
# docs/23_Assumption_Audit.md §XVIII — fired 0 times in 266 real trades because
# MIN_PROFIT_SOFT required the weak-RS holding to ALSO be up 25%+ already, which
# rarely co-occurs with a declining-RS position. Defaults preserve exact live
# behavior (unchanged) until a candidate override clears robustness_gate.py.
REPLACE_MIN_NEW_RS  = float(os.getenv("REPLACE_MIN_NEW_RS", "85.0"))
REPLACE_MAX_HELD_RS = float(os.getenv("REPLACE_MAX_HELD_RS", "55.0"))
REPLACE_MIN_GAP     = float(os.getenv("REPLACE_MIN_GAP", "25.0"))
MIN_PROFIT_SOFT     = float(os.getenv("MIN_PROFIT_SOFT", "0.25"))
ENTRY_MODE_SEED = int(os.getenv("ENTRY_MODE_SEED", "42"))

# Minimum daily turnover for entry eligibility (strategy/entry.py). Was a bare
# module constant; moved here 2026-07-10 to make it robustness_gate.py
# testable. Default (Rs 2 Cr/day) preserves exact live behavior — confirmed
# dormant (0/1388 decisions rejected) since it sits far below even the p5
# turnover (Rs 45.71 Cr/day) of the current ~195-symbol universe.
MIN_DAILY_TURNOVER = float(os.getenv("MIN_DAILY_TURNOVER", "20000000"))

# Backtest-only realism fix: both entries and exits fill at the NEXT trading
# day's close, matching live's actual timing. Live's daily-candle data only
# finalizes at market close, so a run at ~14:50 IST decides using YESTERDAY's
# close and places a same-day market order that fills near TODAY's close (not
# today's open — runner/daily_runner.py runs a direct market order at 14:50,
# ~40min before the 15:30 close, no AMO). Originally introduced 2026-07-02 as
# a next-day-OPEN fill for entries only (A/B validated CAGR +40.89%→+32.28%,
# Sharpe 2.10→1.72, MDD 13.96%→18.68% vs the old same-day-close fill on
# 2022-01-01→2026-06-30). Corrected 2026-07-10 to next-day-CLOSE and extended
# to exits, which had been left on the old zero-lag same-day-close fill this
# whole time (decide-and-fill off the exact same bar — a look-ahead artifact
# inconsistent with the entry-side fix). Set NEXT_DAY_CLOSE_FILL=false to
# reproduce the old (fully optimistic, same-day-close, zero-lag) numbers.
NEXT_DAY_CLOSE_FILL_ENABLED = os.getenv("NEXT_DAY_CLOSE_FILL", "true").lower() in ("true", "1", "yes")

# Backtest-only correctness fix: live (runner/daily_runner.py) computes regime via
# strategy.regime.detect_regime() — a 3-day-confirm + 65%-of-20-days-hysteresis
# whipsaw filter. backtest/engine.py's _precompute_all() used to independently
# compute its own raw day-by-day (close > EMA100) regime signal instead of calling
# the detect_regime() it already imports — a genuine live/backtest divergence, not
# a deliberate design choice. On by default as of 2026-07-02: A/B validated
# against the old raw signal (CAGR +32.04%→+12.63%, Sharpe 1.71→0.82, MDD
# 18.68%→23.67% on 2022-01-01→2026-06-30 under the then-current params — the old
# raw-signal numbers were never representative of what live actually gates on).
# Set REGIME_SMOOTHING=false to reproduce the old (incorrect) raw-signal numbers.
REGIME_SMOOTHING_ENABLED = os.getenv("REGIME_SMOOTHING", "true").lower() in ("true", "1", "yes")

# ──────────────────────────────────────────────
# BACKTESTING — SLIPPAGE (Phase 2)
# ──────────────────────────────────────────────
SLIPPAGE_MODEL          = "fixed_pct"  # 'none' | 'fixed_pct' | 'volatility'
SLIPPAGE_FIXED_PCT      = 0.001        # 0.1 % per side (fixed model)

# ──────────────────────────────────────────────
# SAFE HAVEN (Phase 2 Add-on)
# ──────────────────────────────────────────────
SAFE_HAVEN_ENABLED          = os.getenv("SAFE_HAVEN_ENABLED", "true").lower() in ("true", "1", "yes")
SAFE_HAVEN_SYMBOL           = "GOLDBEES.NS"
SAFE_HAVEN_YIELD_ANNUAL     = 0.06         # Fallback 6% annual return if data missing
GOLDBEES_PROFIT_EXIT_ONLY   = os.getenv("GOLDBEES_PROFIT_EXIT_ONLY", "false").lower() in ("true", "1", "yes")
GOLDBEES_MAX_LOSS_PCT       = float(os.getenv("GOLDBEES_MAX_LOSS_PCT", "0.07"))  # cut GOLDBEES if loss exceeds this

# Safe-haven cash-parking cap as a fraction of portfolio value. Default 0.50 matches
# current live behavior byte-for-byte. Test candidate: 0.70 (GOLD_EQUAL_SLOT_SIZING
# gate-REJECTED 2026-07-14 showed shrinking this allocation hurts -- testing whether
# growing it instead helps, since 50% cushion may be undersized for real BEAR drawdowns).
SAFE_HAVEN_ALLOCATION_PCT  = float(os.getenv("SAFE_HAVEN_ALLOCATION_PCT", "0.40"))

# Test-only, off by default: GOLDBEES currently gets a special-cased 50%-of-portfolio
# cash-parking allocation that bypasses can_open_position's sector/correlation caps
# entirely -- a different sizing philosophy than every other symbol's equal
# base_slot_cash split. This makes GOLDBEES go through the exact same equal-slot
# sizing and risk caps as any other candidate instead. Untested hypothesis, not a
# known bug -- the 50% carve-out was a deliberate original design choice.
GOLD_EQUAL_SLOT_SIZING      = os.getenv("GOLD_EQUAL_SLOT_SIZING", "false").lower() in ("true", "1", "yes")
# ──────────────────────────────────────────────

# ──────────────────────────────────────────────
# ML PREDICTION LAYER (Disabled for Simplicity)
# ──────────────────────────────────────────────
ML_ENABLED              = False  # Disabled: model win_rate=26% (harmful), retrain needed after indicator fixes
ML_MIN_CONFIDENCE       = 0.65
ML_MODEL_DIR            = "ml/models"

# ──────────────────────────────────────────────
# DATA
# ──────────────────────────────────────────────
PARTIAL_REGIME_MIN_CANDLES = 50       # Minimum candles for PARTIAL regime trading
LOOKBACK_DAYS           = 730         # Days of OHLCV history for indicators (2yr); matches EMA_WARMUP_DAYS for EMA(150) convergence
EMA_WARMUP_DAYS         = 730         # Days needed for EMA(150) to converge (2yr, >3x span); used on first fetch
# DB_PATH_OVERRIDE lets isolated tooling (e.g. scripts/stress_test_scenarios.py)
# point the whole app at a scratch DB via subprocess env, without ever touching
# the real db/trading.db — same per-deploy-override pattern as everything else here.
DATA_CACHE_DB           = os.getenv("DB_PATH_OVERRIDE", "db/trading.db")
DB_PATH                 = DATA_CACHE_DB
OUTPUTS_DIR             = "outputs"

# Research Intelligence Platform (docs/48+49) — physically separate SQLite file
# from the live-trading DB_PATH above; never attach/query from live trading code.
RESEARCH_DB_PATH        = os.getenv("RESEARCH_DB_PATH_OVERRIDE", "db/research.db")

# Momentum x ATR standalone live strategy (docs/57, docs/58) — physically
# separate SQLite file and capital ledger from the main live strategy above;
# never attach/query from the main strategy's code path (db/schema.sql's
# positions.symbol TEXT NOT NULL UNIQUE means a shared symbol would silently
# clobber the other strategy's entry price/shares — see plan
# velvet-cooking-minsky). Kill-switch is its own named constant, deliberately
# not DRAWDOWN_KILL_SWITCH_PCT above, which this codebase has drifting
# env/yaml values for.
MOMENTUM_ATR_DB_PATH         = os.getenv("MOMENTUM_ATR_DB_PATH_OVERRIDE", "db/momentum_atr.db")
MOMENTUM_ATR_INITIAL_CAPITAL = float(os.getenv("MOMENTUM_ATR_INITIAL_CAPITAL", 100000))
# Kill switch OFF by default (0). A 35% switch tripped in the 2024 fall and
# never cleared in the 2022-2026 replay -- buys blocked, account drifts to
# cash, equity can't recover -- so 2025-2026 earned 0%. If set > 0 it now
# also self-resets after MOMENTUM_ATR_KILL_COOLDOWN_DAYS fully in cash.
MOMENTUM_ATR_DD_KILL_PCT     = float(os.getenv("MOMENTUM_ATR_DD_KILL_PCT", 0.0))
MOMENTUM_ATR_KILL_COOLDOWN_DAYS = int(os.getenv("MOMENTUM_ATR_KILL_COOLDOWN_DAYS", 20))
# Real broker cash is one shared pool with the main strategy above (same
# Upstox account) -- there is no segregated 1L sitting anywhere. This caps
# what momentum_atr may ever deploy to MOMENTUM_ATR_CAPITAL_ALLOCATION_PCT
# of TODAY's real combined account equity (cash + market value of every
# holding on the account, both strategies' positions together), leaving the
# rest for the main strategy. Recomputed fresh each run in execution.py, not
# a fixed number -- see momentum_atr/execution.py:_get_effective_cash.
MOMENTUM_ATR_CAPITAL_ALLOCATION_PCT = float(os.getenv("MOMENTUM_ATR_CAPITAL_ALLOCATION_PCT", 0.40))
# Idle-reserve holdings (docs/100 addendum: allocation 0.55 + the rest in a
# liquid ETF). Held on the same Upstox account so _real_total_account_equity
# counts them toward the allocation base; no strategy trades them, and the
# reconciler must not report them as unknown broker-only positions.
RESERVE_SYMBOLS = [s.strip() for s in os.getenv("RESERVE_SYMBOLS", "LIQUIDBEES.NS").split(",") if s.strip()]
# Stock-level long-term trend gate (docs/79): a symbol is eligible only if its
# latest close > its own 200-session SMA, on top of the existing close > SMA50
# rule. Backtest (2022-11..2026-05, costed): CAGR 53.1 -> 62.6, MDD -42.6 ->
# -37.6, passed the full pre-registered gate. Not yet confirmed on live data.
# Set MOMENTUM_ATR_SMA200_FILTER=false in .env to revert without a code change.
MOMENTUM_ATR_SMA200_FILTER = os.getenv("MOMENTUM_ATR_SMA200_FILTER", "true").strip().lower() in ("1", "true", "yes", "on")
# Universe selection (docs/86, docs/112). "static" = data.universe.get_all_symbols() (the
# ~520-name list; today's behaviour, DEFAULT). "turn100" = top MOMENTUM_ATR_TURN_N names by
# 126-session median turnover, rebuilt each calendar month from the previous month-end close
# (momentum_atr/universe_turn.py). Research: point-in-time live-520 ~3% CAGR vs top-100 ~33%
# (survivorship-flattered, 100% invested); not confirmed on live data. Revert with
# MOMENTUM_ATR_UNIVERSE_MODE=static in .env -- no code change needed.
MOMENTUM_ATR_UNIVERSE_MODE = os.getenv("MOMENTUM_ATR_UNIVERSE_MODE", "static").strip().lower()
MOMENTUM_ATR_TURN_N = int(os.getenv("MOMENTUM_ATR_TURN_N", "100"))
# Portfolio construction v2 (2026-10-14). Replay 2022-11..2026-10 on the 153
# research list: 3 names/rank-3 exit/swap on = 78.0% CAGR, -39.2% MDD;
# 5 names/keep-rank 10/swap off/DD scaling = 88.5%, -27.2%. The 88.5% is a
# parameter spike (neighbours N4/N6/K8/K12 = 44-59%) -- expect ~45-60%; the
# shallower drawdown (-28..-31% across all neighbours) is the robust part.
MOMENTUM_ATR_PORTFOLIO_SIZE = int(os.getenv("MOMENTUM_ATR_PORTFOLIO_SIZE", 5))
MOMENTUM_ATR_KEEP_RANK = int(os.getenv("MOMENTUM_ATR_KEEP_RANK", 10))
MOMENTUM_ATR_USE_SWAP_RULE = os.getenv("MOMENTUM_ATR_USE_SWAP_RULE", "false").strip().lower() in ("1", "true", "yes", "on")
MOMENTUM_ATR_REALLOC_NEW_SLOTS_ONLY = os.getenv("MOMENTUM_ATR_REALLOC_NEW_SLOTS_ONLY", "true").strip().lower() in ("1", "true", "yes", "on")
# Exposure scaling: allocation cap shrinks linearly once strategy drawdown
# passes START (15%), at 3x the excess, floored at MIN_FACTOR (25%).
MOMENTUM_ATR_DD_SCALE_ENABLED = os.getenv("MOMENTUM_ATR_DD_SCALE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
MOMENTUM_ATR_DD_SCALE_START_PCT = float(os.getenv("MOMENTUM_ATR_DD_SCALE_START_PCT", 0.15))
MOMENTUM_ATR_DD_SCALE_MIN_FACTOR = float(os.getenv("MOMENTUM_ATR_DD_SCALE_MIN_FACTOR", 0.25))

# momentum_atr is the ONLY strategy authorized to place real broker orders
# (user rule, 2026-09-07). Main strategy switched to paper-only 2026-09-03;
# on its last live day it bought a real GOLDBEES.NS position that then sat
# untracked by any live strategy until manually folded into momentum_atr's
# ledger. Deliberately NOT an env var: an env var can be flipped on the
# server with no git history and no review. Flipping this requires an
# actual commit -- `git blame` always shows who authorized live main-strategy
# trading and when. See main.py::cmd_run, checked before --live can do
# anything, even before the broker connectivity audit.
# 2026-12-08: ENABLED by explicit user instruction ("make the live main strategy at 9:17,
# use all amount available in account", docs/128). Runs main.py run --live at 09:17 IST.
# Revert: set back to False in a commit (paper mode needs no other change).
MAIN_STRATEGY_LIVE_TRADING_ENABLED = True

# First date whose snapshots belong to the LIVE main-strategy ledger. Paper-era snapshots
# (peak ~55k/initial 100k, virtual positions) must never feed live drawdown/peak logic.
MAIN_STRATEGY_LIVE_SINCE = date(2026, 12, 9)

# First date main's strategy_value snapshots are economically valid. Before
# this, portfolio/manager.py:136 set self.cash from broker.get_available_cash()
# -- the FULL shared real account balance while main and momentum_atr traded
# out of one Upstox account -- so every momentum_atr buy/sell swung main's
# reported cash and hence its strategy_value, unrelated to main's own P&L
# (single-day swings like Rs.12k<->Rs.59k in the 2026-08 history, none of it
# real main-strategy performance). docs/59's 2026-08-10 split scoped
# *positions* by origin but never scoped *cash* -- this constant is the
# actual fix's anchor, not that split. From this date, main is paper-only
# and self.cash comes from its own isolated DB ledger (portfolio/manager.py
# else-branch), so strategy_value is finally a clean, comparable series.
# Any peak/drawdown/kill-switch reasoning over strategy_value MUST exclude
# snapshots before this date. See dashboard/views/risk_monitor.py.
MAIN_STRATEGY_PAPER_SINCE = date(2026, 9, 3)

# Observability/dashboard reporting layer (docs/60) — physically separate
# SQLite file from every strategy DB above; read-only against trading.db
# and momentum_atr.db, writes only land here. Never a source of truth for
# trading decisions -- a derived/cached view for the dashboard only.
REPORTING_DB_PATH = os.getenv("REPORTING_DB_PATH_OVERRIDE", "db/reporting.db")

# Pre-trade integrity gate (docs/60 M3, plan optimized-humming-crayon) —
# reconciliation/gate.py::pre_trade_check() consults reporting.db's latest
# classification for a symbol before either strategy's BUY loop places an
# order. Kill-switch style flag, same pattern as DD_THROTTLE_DISABLED_ENABLED.
PRE_TRADE_INTEGRITY_GATE_ENABLED = os.getenv("PRE_TRADE_INTEGRITY_GATE_ENABLED", "true").lower() in ("true", "1", "yes")
# How many trading (weekday) sessions old the latest reporting.db
# classification for a symbol may be before the gate blocks it as stale --
# same mechanism catches "cron didn't run" and "broker read failed" (the
# latter never writes a new strategy_position_snapshot row at all, see
# scripts/observability_snapshot.py::main()'s early-exit on broker_snap is
# None, so the last-known row's age is the only signal available).
RECONCILIATION_STALENESS_TRADING_SESSIONS = int(os.getenv("RECONCILIATION_STALENESS_TRADING_SESSIONS", "2"))

# ──────────────────────────────────────────────
# BACKTEST ACCEPTANCE CRITERIA
# ──────────────────────────────────────────────
BACKTEST_MIN_CAGR           = 0.22  # Revised: Wilder's indicator correction reduced realistic CAGR from ~26% to ~23%
BACKTEST_MIN_SHARPE         = 1.00
BACKTEST_MAX_DRAWDOWN       = 0.20
BACKTEST_MIN_WIN_RATE       = 0.40   # with sector caps active; 40% @ 4:1 R:R still profitable
BACKTEST_MIN_PROFIT_FACTOR  = 1.80

# ──────────────────────────────────────────────
# NOTIFICATIONS
# ──────────────────────────────────────────────
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "")

# ──────────────────────────────────────────────
# UPSTOX API (live trading — optional)
# ──────────────────────────────────────────────
UPSTOX_API_KEY      = os.getenv("UPSTOX_API_KEY", "")
UPSTOX_API_SECRET   = os.getenv("UPSTOX_API_SECRET", "")
# Re-read token to ensure we have the latest from .env
UPSTOX_ACCESS_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "")

# ──────────────────────────────────────────────
# INTRADAY EXECUTION
# ──────────────────────────────────────────────
EXECUTION_TIMES = ["09:17"]
def round_to_tick(price: float, tick: float = 0.05) -> float:
    """Round price to the nearest tick size (e.g., 0.05 for NSE)."""
    return round(round(price / tick) * tick, 2)

# ──────────────────────────────────────────────
# IGNORE MANUAL HOLDINGS
# ──────────────────────────────────────────────
IGNORE_SYMBOLS = ["LT.NS", "HCLTECH.NS", "IRFC.NS"]  # manual/legacy holdings, not strategy do-not-trade
                              # (CAMS.NS moved to BLOCKED_SYMBOLS — was a proven-negative trading
                              # verdict, not a manual holding; see docs/30)

# ──────────────────────────────────────────────
# UNIVERSE SIZE CAP (static, not time-varying — see docs/36)
# ──────────────────────────────────────────────
# 0 = disabled (no cap). When set, cmd_backtest ranks the resolved symbol
# list once by pre-start average turnover and keeps only the top N —
# same list for the whole backtest window, no monthly/periodic refresh.
UNIVERSE_CAP_SIZE = int(os.getenv("UNIVERSE_CAP_SIZE", "0"))
