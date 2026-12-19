# US Options Day-Trading Bot (Futu)

Fully automatic day-trading bot for US stock options on the Futu API.
One strategy engine (`main.py`) + Tk control panel (`gui.py`).

- Python 3.13.7 via `uv` · `futu-api` 10.12.7208 · FutuOpenD on `127.0.0.1:11111`
- Paper account: SIMULATE **20574532** (`dry_run=False` — real order flow against simulated fills)
- REAL account **281756481255606553** — only after 3–5 clean paper sessions; never switched automatically
- Engine clock is **America/New_York**. Winter (EST): regular session 09:30–16:00 ET = 22:30–04:00 HKT.

This file is the master spec. If code and this file disagree, stop and reconcile — do not trade.

## 1. Trading-day timeline (ET)

| Time | What happens |
|---|---|
| 09:30 | Open. Opening range starts collecting **closed** 1-min bars of the underlying. |
| 09:35 / 09:37 / 09:40 | Range locks (5 / 7 / 10-min setting, **fixed** — never rolling). H, L, R = H−L frozen. |
| after confirm | Entry armed. Trigger must be strictly **after** the confirm bar (a later bar, not the confirm bar itself). |
| 09:30–10:30 | Entry window. No new entries after 10:30; open positions keep being managed. |
| 09:30 + 60 min | Protection window ends (banner prints the exact expiry) → rules 1–6 no longer profit-side-only: they fire both ways (profit or loss); Range×2 was already firing both ways from minute 0. |
| 12:00 | Hard flat: every open position sold MARKET (rule 8). |
| 16:00 | Session guard ends the day. |

Mid-session GUI restarts are safe: the engine replays the day's 1-min history and reconstructs
H / L / R and over-extension (proven live 2025-11-18).

## 2. Range, confirm, trigger

All signal logic runs on the **underlying's 1-min bars**; option data is used only for contract
choice and execution.

- **Opening range** = first N closed 1-min bars from 09:30 (N = 5/7/10). Fixed window — applies to
  the breakout trigger **and** to rule 7 (range-edge stops).
- **Confirm** is close-basis and sticky: a bullish close `>= H` arms LONG, a bearish close `<= L`
  arms SHORT, and a close back **inside** the range **voids** the armed direction (re-arm needs a
  fresh confirming close; an opposite break arms the other side). The confirm bar can never be its
  own trigger.
- **Trigger** (strictly after confirm, close-basis):
  - LONG: bullish candle (`close > open`) **and** `close >= H + 0.1R` **and** `close >= (high+low)/2`
  - SHORT: bearish candle (`close < open`) **and** `close <= L − 0.1R` **and** `close <= (high+low)/2`
  - `(high+low)/2` is the **trigger candle's own** midline; `H / L / R` are the fixed opening range.
- **Over-extension kill**: any candle with `close > H + 0.5R` or `close < L − 0.5R` (strict,
  close-basis) → symbol dead for the rest of the day.

## 3. Trend gate

A signal only fires if close is beyond **all six** of: 9EMA, 21EMA, 50MA, 100MA, 200EMA, 250MA
(long: above all; short: below all). Any NaN → gate fails. The GUI label spells out all six names.

Buy rules combine with AND: breakout and/or MA — if both boxes are ticked, both must hold.
MA-solo mode waits until the range is locked.

## 4. Contract selection & entry

- **Strike**: auto target = `H + 0.1R` (LONG → call) / `L − 0.1R` (SHORT → put)
  (`strike_target_frac = 0.1` — the trigger threshold, near-ATM), nearest listed strike.
  A GUI-pinned contract or a manual `option_code` overrides.
  No ATM fallback; chain fetch failure = skip the signal.
- **Entry order**: LIMIT at `mid + 3%` capped at the ask, tick-rounded ($0.01 below $3,
  $0.05 at/above); MARKET fallback when there are no quotes or the limit doesn't fill
  within `max_order_wait_sec` (90 s).
- **Sizing**: strict budget — `floor(budget / (ask × 100))`, budget default $500/symbol.
  No minimum-1 override: if `budget < ask × 100` (`n < 1`), no order is placed and the bar
  is skipped (`BudgetSkip`, subclass of `NoQuoteSkip` — stays SCANNING).
  Fixed-contracts mode uses `contracts` instead — the quote gate still applies.
- **NEVER BLIND BUY**: no valid two-sided quote (bid/ask missing or ≤ 0) → **no order at all**;
  the bar is skipped and the engine stays SCANNING (`NoQuoteSkip` — explicitly not a
  day-blocking failure).
- One trade per symbol per day.

### Entry failure ladder
1. Place fails → probe the order list (`_find_landed_order`): landed → adopt, never re-place.
2. Verified no order → wait 30 s, retry once.
3. Second failure, verified no order → stay SCANNING with a 90 s backoff (`_entry_backoff_until`).
4. Probe itself fails (can't verify) → `EntryUnverifiable` → symbol disabled for the day (fail-safe).

## 5. Exits — domain table (user ruling 2025-12-08)

One unified window gate (`_window_allows`) for rules 2–6: during the protection window
(fill → fill+60 min) a rule may only realize a **profit** (exit price > entry + 0.001);
break-even / loss / no-quote → HELD (logged once per rule). After the window the gate is
open — rules fire **both ways** (profit or loss). Rule 7 is fully ungated; rule 8 is never
gated. Counters keep counting while a rule is HELD.

| # | Rule | In-window (first 60 min) | After the window |
|---|---|---|---|
| 1 | TP hit — resting SELL limit at `_tick_round(entry × (1 + tp%))` | always live | always live |
| 2 | 2 cumulative closes vs 9EMA | fires only in profit | fires both ways |
| 3 | 1 close vs 21EMA | fires only in profit | fires both ways |
| 4 | 1 close vs 50MA | fires only in profit | fires both ways |
| 4a | 1 close vs 30MA | fires only in profit | fires both ways |
| 5 | 1 close vs 100MA | fires only in profit | fires both ways |
| 6 | ±X·R touch-basis (default 0.4R, editable per row): stock **touches** trigger-candle close ± X·R (live quote + post-fill bar high/low) | favorable side profit-only; adverse side frozen | both sides fire |
| 7 | 2 cumulative closes beyond the opening-range edge | **ungated** — counts + fires from minute 0, profit or loss | same |
| 8 | Manual FLATTEN / LIMIT; 12:00 hard flat | never gated | never gated |

Notes:

- All counts are **cumulative** (no consecutive requirement), with counter **reset**: a favorable
  close back across the 9EMA / range edge zeroes that count. Re-arm guard: any tick change of the
  9EMA / 50MA / range rules resets that counter — needs 2 fresh closes.
- Sub-tick tolerance: profit means exit price > entry + 0.001; break-even is ±0.001 → HELD.
- Rule 6 is judged on **stock price touching ±X·R vs the trigger candle's close** (`trig_close`,
  falling back to the fill spot; `X = underlying_exit_r`, default `0.4`, user-editable per symbol in
  both the setup panel and the monitor tab): checked intrabar on every 10 s poll via live stock
  quote and any post-fill forming 1-min bar, plus each completed post-fill bar's `high` / `low` to
  catch wicks between polls. Favorable = the direction the option is winning (LONG: touch ≥ ref +
  thr; PUT: touch ≤ ref − thr); adverse is the losing direction. Adverse fires after the window
  even when the option is losing — this is the IREN-class fix.
- Rule 1 is implemented by the resting TP limit. "Entry spot" is still captured at fill for
  logging only.
- Pre-fill ruling B: bars closed before the entry fill never feed counters or MA/0.4R checks.

## 6. TP management

- On fill: resting SELL limit at the tick-rounded `entry × (1 + tp%)`, quantity = contracts held
  (skipped at entry if the TP selling rule is unticked for that symbol).
- Changing tp% mid-trade (GUI APPLY) or replacing with a manual LIMIT takes effect **immediately**
  (<0.5 s): `cancel_and_wait` waits for Futu to confirm the old order is cancelled (freeing locked
  contracts, reading OpenD's local cache with no extra server rate-limit cost) before placing the
  new order (with one 1.5 s retry on `Insufficient positions`). Stored `tp_price` updates up front
  so a transient error never snaps back to the old price. If the TP filled during the cancel, the
  GUI reports it instead of double-selling.

## 7. Config reference

| Field | Default | Meaning |
|---|---|---|
| `tp_pct` | per GUI row | take-profit fraction, e.g. 0.18 = +18% on premium |
| `budget_per_symbol` | 500 | sizing budget per symbol |
| `contracts` | — | fixed-contracts mode sizing |
| `strike_target_frac` | 0.1 | strike target as R offset from the range edge (the trigger threshold, near-ATM) |
| `underlying_exit_r` | 0.4 (per GUI row) | rule 6 threshold as a fraction of R (editable per symbol in setup & monitor; 0 = off) |
| `max_premium` | 0.0 | optional "filled above $x → instant reverse" fuse; **0 = off — keep off** |
| `max_order_wait_sec` | 90 | entry fill wait before cancel/probe |

(Remaining fields: see the `Config` block in `main.py` — values to be transcribed after review.)

## 8. GUI

- One row per symbol; tp%, budget, and Rule 6 R-multiple (e.g. `0.8` → `±0.8R`) editable per row
  in both setup and monitor; APPLY pushes changes (TP re-arm and live Rule 6 R-multiple included).
- Exit checkboxes labelled per rule ("2 consecutive closes vs 9EMA", "1 close vs 21EMA", …;
  rule 6 has an inline R-multiple input: `Stock touches ± [0.4] R vs trig close` in setup,
  `± [0.4] R touch` in monitor).
- FLATTEN and manual LIMIT are never window-gated and execute within ~0.5 s of clicking; both
  wait for the resting TP cancel to confirm (`cancel_and_wait`) before sending the new sell order.
  If a close fails or is unconfirmed, the position stays visible in the monitor (not marked `DONE`)
  so you can retry FLATTEN. Manual limit orders adopt the engine's TP slot so the poll keeps
  managing them.
- **Trading mode on START**: clicking **▶ START TRADING** prompts to choose **PAPER TRADE**
  (`SIMULATE`) or **LIVE (REAL MONEY)** (`REAL`) (or Cancel) and syncs the top-bar ENV button.
  LIVE requires typing `REAL` plus the optional unlock password (memory only). While a session is
  running, the top-bar ENV button is locked to prevent accidental mid-session confusion. Unattended
  `AUTO-START` cannot prompt and uses the current ENV button setting.
- **Monitor REMOVE**: **✕ REMOVE SELECTED** (next to **＋ ADD SYMBOL**) drops the selected
  symbol from live monitoring and the trade list after confirmation. If the symbol has an open
  position, it is flattened at MARKET first; if flattening fails, the symbol is kept.
- Row persistence: **nothing auto-saves the cart** — SAVE ROWS writes `trade_rows.json`
  (LOAD re-adds them; mid-session LOAD while trading is blocked), and every START snapshots
  the rows to `trade_rows_YYYY-MM-DD.json` (last 10 kept). Closed-trade history lands in
  `trade_history.jsonl` (last 10 days viewable in the GUI).

## 9. Runbook

```bash
# pre-flight cleanup (one-off, 2025-11-19 — Nov 18 orphaned positions)
uv run python cleanup_paper.py     # whitelist legs; prints plan; type CLOSE to execute

# launch — tee so restarts append and engine banners land in the log
caffeinate -i uv run gui.py 2>&1 | tee -a logs/session_$(date +%Y%m%d).log
```

Launch checklist: rows re-added (11, incl. INTC & BABA) · engine TP banners checked line-by-line ·
entry cutoff shows 10:30 (a 12:00 there is wrong; 12:00 belongs to hard flat only) · protection
banner present, expected shape:

```
protection window until HH:MM:SS ET — first 60 min: rules 1–6 profit-side only; Range×2 fires both ways from minute 0; manual/12:00 always OK
```

Post-session sweep:

```bash
grep -E "entry skipped|NEVER BLIND BUY|probing|adopt|retry once|unverifiable|re-armed|protection window" logs/session_YYYYMMDD.log
```

## 10. Known quirks & lessons

- SIMULATE fills take 8–12 s and may fill mid-bar; one observed fill **below** bid
  (TSLA 1.67 vs 1.78) — Futu quirk, do not code around it.
- `Trader.cancel` falls back to `modify_order(ModifyOrderOp.CANCEL)` on builds without
  `cancel_order` and logs warnings on non-OK return codes; `unlock_trade` also checks its return
  code and logs an error if unlocking fails.
- ~10 option-data requests / 30 s — chain snapshots are cached (60 s TTL) and the setup panel's
  30 s refresh timer cancels any prior timer and stops once monitoring starts.
- An order rejected while the market is closed reports a misleading "price precision" error —
  check the clock first.
- **Orphan lesson (Nov 18)**: orphaned option positions merge into net qty, so the engine sells the
  wrong count on TP (NFLX sold 11 vs 5 owned). Never run the engine on a chain with orphans —
  clean up first.
- macOS IMK mach-port errors and OpenD `open_context_base.py:411` connect lines are harmless noise.

## 11. Glossary (plain language)

- **Quote** — the live price menu for a contract: what buyers offer and sellers demand.
- **Bid / Ask** — best price a buyer will pay / a seller will accept, per contract.
- **Spread** — ask − bid; wide spread = expensive to cross.
- **Two-sided quote** — both bid and ask present and > 0; required before any entry.
- **Fill** — the order actually executed, at a price that may differ from the quote you saw.
- **Slippage** — difference between expected and actual fill price.
- **Premium** — the option's own price; ×100 per contract for notional.
- **R** — opening-range size (H − L); all trigger/stop offsets are multiples of R.
- **ITM / exercise** — an in-the-money long option at expiry can auto-convert into a stock
  position (how the Nov 18 orphans became stock).

## 12. Verification checklist

```bash
uv run python -m py_compile main.py gui.py
grep -c "NoQuoteSkip" main.py        # 7  (1 class + BudgetSkip subclass/doc + 3 raises + 1 except)
grep -c "_window_allows" main.py     # 18 (1 def + 12 call sites + comments)
grep -c "exempt_window" main.py      # 0  (removed 2025-12-08)
grep -c "_gate_allows\\|_loss_allows\\|_sl_counting_open\\|_check_underlying_touch" main.py  # 0
grep -n "cutoff" main.py             # entry cutoff 10:30
grep -n "trig_close" main.py         # rule 6 (0.4R touch-basis) wiring — locate & confirm
```

Each of these defs must appear exactly once:
`check_exit _window_allows _log_block_once _current_exit_price place_entry _find_landed_order add_indicators _tick_round _trend_ok`

Test baselines (2025-12-08 overhaul):

```bash
uv run python test_harness.py --logic   # PASS 121 | FAIL 0
uv run python test_harness.py --gui     # PASS 13 | FAIL 0
```

## 13. Version note

Nov 16 / Nov 18 paper P/L came from the **0.1R strike-pick era** (target at the range edge +
0.1R). A later build targeted **1.1R**. The current build is back at **0.1R** (the trigger
threshold, near-ATM) — do not compare P/L across the three versions.

**2025-12-08 exit-rule overhaul** (unified window gate + close-basis rule 6):

- Rules 2–6 now ride one `_window_allows` gate: profit-only in the 60-min protection window,
  both ways after it. The old "a stop-loss never takes profit" split (`_gate_allows` /
  `_loss_allows`) is gone.
- Rule 6 re-based from **entry-spot touch** to **trigger-candle close ± 0.4R**, judged on
  completed candles only — exit levels shift (e.g. AMD 12/07 replay: level 415.25 vs the old
  418.05; the 09:40 exit no longer happens). Do not compare P/L across pre/post-Dec-08 runs.
- Rule 7 (Range×2) is fully ungated — fires both ways from minute 0, including profit-taking.
- IREN-class failure fixed: after the window, a bullish close above 30MA/50MA now cuts a losing
  position instead of holding it.

**2026-12-18 Rule 6 touch-basis update**:

- Rule 6 (±0.4R vs `trig_close`) triggers immediately when the stock **touches** ±0.4R (via live
  quote / forming post-fill bar on every 10 s poll, plus post-fill bar `high` / `low` for wicks)
  instead of waiting for a 1-min candle close, for both favorable (take-profit) and adverse
  (stop-loss) sides. Reference levels and 60-min protection window behavior remain unchanged.