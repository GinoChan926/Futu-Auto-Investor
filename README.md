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
| 09:30 + 30 min | Protection window ends (banner prints the exact expiry) → 止蝕 rules 4 / 5 armed, loss-side only. |
| 12:00 | Hard flat: every open position sold MARKET (rule 8). |
| 16:00 | Session guard ends the day. |

Mid-session GUI restarts are safe: the engine replays the day's 1-min history and reconstructs
H / L / R and over-extension (proven live 2025-11-18).

## 2. Range, confirm, trigger

All signal logic runs on the **underlying's 1-min bars**; option data is used only for contract
choice and execution.

- **Opening range** = first N closed 1-min bars from 09:30 (N = 5/7/10). Fixed window — applies to
  the breakout trigger **and** to rule 7 (range-edge stops).
- **Confirm** is close-basis and sticky: last cross wins, `>=` / `<=` inclusive. An opposite break
  flips the armed direction (two-bar structure; direction is never locked on the first break).
- **Trigger** (strictly after confirm):
  - LONG: bullish candle **and** `high >= H + 0.1R` **and** `close >= (high+low)/2`
  - SHORT: bearish candle **and** `low <= L − 0.1R` **and** `close <= (high+low)/2`
- **Over-extension kill**: any candle with `high > H + 0.5R` or `low < L − 0.5R` (strict
  inequalities) → symbol dead for the rest of the day.

## 3. Trend gate

A signal only fires if close is beyond **all six** of: 9EMA, 21EMA, 50MA, 100MA, 200EMA, 250MA
(long: above all; short: below all). Any NaN → gate fails. The GUI label spells out all six names.

Buy rules combine with AND: breakout and/or MA — if both boxes are ticked, both must hold.
MA-solo mode waits until the range is locked.

## 4. Contract selection & entry

- **Strike**: auto target = `H + 1.1R` (LONG → call) / `L − 1.1R` (SHORT → put)
  (`strike_target_frac = 1.1`), nearest listed strike. A GUI-pinned contract overrides.
  No ATM fallback; chain fetch failure = skip the signal.
- **Entry order**: MARKET.
- **Sizing**: `max(1, floor(budget / (ask × 100)))`, budget default $500/symbol.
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

## 5. Exits — domain table (FROZEN)

Client classification, final. 止賺 = take-profit (profit-only, at all times). 止蝕 = stop-loss
(loss-only, dormant during the protection window unless noted). Rule 8 applies to both and is
never gated.

| # | Rule | Domain | First 30 min |
|---|---|---|---|
| 1 | TP hit — resting SELL limit at `_tick_round(entry × (1 + tp%))` | 止賺 | always live |
| 2 | 2 cumulative closes vs 9EMA | 止賺 | counts in-window; fires only in profit |
| 3 | close vs 21EMA | 止賺 | fires only in profit |
| 4 | 2 cumulative closes vs 50MA | 止蝕 | counter **frozen**; counting starts minute 31 |
| 4a | close vs 30MA | 止賺 | fires only in profit |
| 5 | close vs 100MA | 止蝕 | dormant |
| 6 | 0.4R touch | 止賺 | fires only in profit |
| 7 | 2 cumulative closes vs opening-range edge | 止蝕 | **window-exempt** — counts from minute 0, fires loss-side only, never takes profit |
| 8 | Manual FLATTEN / LIMIT; 12:00 hard flat | both | never gated |

Notes:

- All counts are **cumulative** (no consecutive requirement). Re-arm guard: any tick back across
  the 9EMA / 50MA / range edge resets that counter — needs 2 fresh closes.
- Within 0.005 of the level counts as break-even → HELD, no fire.
- 止賺 never fires at a loss; 止蝕 never fires at a profit. Rule 7 is the only 止蝕 rule allowed to
  act inside the window, and only on the loss side.
- Rule 1 is implemented by the resting TP limit. Rule 6 (0.4R touch) — implementation location in
  `check_exit` to be confirmed before relying on it (see §12).

## 6. TP management

- On fill: resting SELL limit at the tick-rounded `entry × (1 + tp%)`, quantity = contracts held.
- Changing tp% mid-trade (GUI APPLY) takes effect **immediately**: old order cancelled, new one
  re-placed at the recomputed price (log: `TP re-armed @ x.xx`). If the TP filled during the
  re-arm, the GUI reports it instead of double-selling.

## 7. Config reference

| Field | Default | Meaning |
|---|---|---|
| `tp_pct` | per GUI row | take-profit fraction, e.g. 0.18 = +18% on premium |
| `budget_per_symbol` | 500 | sizing budget per symbol |
| `contracts` | — | fixed-contracts mode sizing |
| `strike_target_frac` | 1.1 | strike target as R offset from the range edge |
| `max_premium` | 0.0 | optional "filled above $x → instant reverse" fuse; **0 = off — keep off** |
| `max_order_wait_sec` | — | entry fill wait before cancel/probe |

(Remaining fields: see the `Config` block in `main.py` — values to be transcribed after review.)

## 8. GUI

- One row per symbol; tp% and budget editable; APPLY pushes changes (TP re-arm included).
- Exit checkboxes labelled per rule ("2 closes vs 9EMA (cumulative)", "2 catches 50MA
  (cumulative)", …).
- FLATTEN and manual LIMIT are never window-gated; LIMIT cancels the resting TP first, then works
  the order; fill detected via position → 0. Manual limit orders adopt the engine's TP slot so the
  poll keeps managing them.
- **Rows do not persist across restarts** (known gap) — re-add manually after any restart.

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
protection window until HH:MM:SS ET — 止蝕 rules (50MA×2 / 100MA) dormant; Range×2 exempt — loss-side from minute 0; 止賺 rules profit-only; manual/12:00 always OK
```

Post-session sweep:

```bash
grep -E "entry skipped|NEVER BLIND BUY|probing|adopt|retry once|unverifiable|re-armed|protection window" logs/session_YYYYMMDD.log
```

## 10. Known quirks & lessons

- SIMULATE fills take 8–12 s and may fill mid-bar; one observed fill **below** bid
  (TSLA 1.67 vs 1.78) — Futu quirk, do not code around it.
- This build has no `cancel_order` → `modify_order(ModifyOrderOp.CANCEL)` fallback.
- ~10 option-data requests / 30 s — chain snapshots are cached.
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
uv run python -c "import ast; ast.parse(open('main.py').read()); print('ok')"
uv run python -c "import ast; ast.parse(open('gui.py').read()); print('ok')"
grep -c "NoQuoteSkip" main.py        # 3
grep -c "exempt_window" main.py      # 4
grep -c "_sl_counting_open" main.py  # 3
grep -c "_loss_allows(" main.py      # 6
grep -c "_gate_allows(" main.py      # 7
grep -n "cutoff" main.py             # entry cutoff 10:30
grep -n "0\.4" main.py               # rule 6 (0.4R touch) wiring — locate & confirm
```

Each of these defs must appear exactly once:
`check_exit _gate_allows _loss_allows _sl_counting_open _log_block_once _current_exit_price place_entry _find_landed_order add_indicators _tick_round _trend_ok`

## 13. Version note

Nov 16 / Nov 18 paper P/L came from the **0.1R strike-pick era** (target at the range edge +
0.1R). The current build targets **1.1R** — do not compare P/L across the two versions.