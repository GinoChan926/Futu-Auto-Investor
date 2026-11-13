# Futu Opening-Range Options Day-Trading Bot

Fully automatic US stock **options** day-trading bot built on the Futu OpenAPI
(opening-range breakout on the underlying, entries into CALL/PUT options).
Two files only:

| File     | Role |
|----------|------|
| `main.py` | Trading engine: strategy, order placement, exits, EOD flat. Also runnable headless via CLI. |
| `gui.py`  | Tkinter control panel: symbol cart, option chain viewer, START button, live monitor & strategy editor. |

> **⚠️ Paper trading only.** The GUI is hardcoded to dry-run + `TrdEnv.SIMULATE`.
> There is no real-money path in the GUI. Real money is a later, deliberate step.

---

## Requirements

- macOS (developed on Apple Silicon), Python **3.13.7** via [uv](https://docs.astral.sh/uv/)
- `futu-api` **10.12.7208** (pinned)
- **FutuOpenD** gateway running locally at `127.0.0.1:11111`, logged in
- Futu account with US market access
- Quote entitlements:
  - US stocks/ETF: LV3 (free promo)
  - US options: **OPRA LV1** (required for live option bid/ask; purchased)
  - 期貨/futures permission may show as enabled but is **unfunded and unused** — do not fund it

---

## Setup

```bash
# 1. start FutuOpenD and log in
# 2. from the project folder:
uv sync            # or: uv pip install futu-api==10.12.7208
uv run python -c "import main"   # syntax/engine check
```

Launch order every trading morning: **FutuOpenD → `uv run gui.py`** (pre-open is ideal).
Trading **never** starts automatically — you must press ▶ START TRADING.

---

## Strategy

### 1. Opening range (per symbol)
- Build from the first **N** 1-minute candles after the 09:30 ET open
  (N = 5 / 7 / 10, or custom 1–30, set per symbol).
- `H` = range high, `L` = range low, `R = H − L`.

### 2. Sticky confirmation
- LONG: a 1-min **close** above `H`. SHORT: a 1-min **close** below `L` (收穿, close-basis).
- Intervening candles do **not** reset confirmation.
- Abort (symbol disabled for the day, over-extension): a close beyond
  `H + 0.5R` (no LONG) or below `L − 0.5R` (no SHORT).

### 3. Trigger
- **CALL**: bullish candle (close ≥ mid), `high > H + 0.1R`, `high ≤ H + 0.5R`.
- **PUT**: exact mirror.
- CALL vs PUT is always **decided by the market signal**, never chosen by the user.

### 4. Buy rules (user-selectable, one or both, AND)
- `breakout` — confirmation + trigger as above.
- `ma` — close above **all** of 9EMA / 21EMA / 200EMA / 50MA / 100MA / 250MA → CALL;
  below all → PUT. NaN indicators are skipped. MA-only mode enters early.
- Both unticked = entries paused for that symbol. Exits keep running.

### 5. Order placement & sizing
- Contract count: `max(1, floor(budget / (ask × 100)))`.
- Pre-trade estimate line: `≈N CALL @ x.xx | ≈N PUT @ y.yy`
  (falls back to last price with "(last, no live ask)" when there is no live ask).
- Entry: LIMIT at ~mid × 1.03 capped at ask; MARKET fallback.
- Proof line logged at every entry: `budget 500.00 / (2.50×100) → 2 contract(s)`.
- A resting TP limit order is placed at `fill × (1 + tp_pct)`.
- Strike: user-pinned, otherwise ATM at entry time. Expiry: user-pinned.

### 6. Exits (any one fires; each individually toggleable per symbol)
- TP limit at `fill × (1 + tp_pct)`
- 2 bearish closes < 9EMA
- 1 bearish close < 21EMA
- 2 bearish closes < 50MA
- 1 bearish close < 100MA
- 2 closes beyond the range boundary (mirrored for SHORT)
- Underlying touching ±0.4R from entry spot (touch-based, polled)
- **12:00 ET hard flat** — everything closed at market, no exceptions

### 7. One trade per symbol per day
After a symbol's position closes (TP, any exit rule, ±0.4R touch, manual flatten,
or 12:00 flat), the engine is **DONE** for the day — a later re-trigger is ignored
and logged. A failed/unfilled entry does not burn the day.

### 8. Daily timeline

| Time (ET)  | Time (HKT, Nov≈EST) | What happens |
|------------|---------------------|--------------|
| pre-open   | ~21:00–22:30        | Launch GUI, build trade list, refine rows, edit strategies |
| 09:30      | 22:30               | Open; opening range starts forming |
| +N minutes | —                   | Range locked; signals armed |
| 09:30–10:30| 22:30–23:30         | **Entries allowed** (cutoff hard-enforced) |
| after 10:30| —                   | No new entries; exits still manage open positions |
| 12:00      | 01:00               | **Hard flat** — all positions market-closed |
| 12:05      | 01:05               | Session end; weekend → idle |

---

## GUI guide

### Before START — trade list panel
- Top bar ▶ **START TRADING** is always visible.
- Build the list: pick underlying (editable combobox, ~58 preloaded US names),
  set Budget $, Range (5/7/10/custom), expiry from the list, then:
  - **Click a strike** in the chain table to pin it → estimate pins to that strike.
  - **Click the same strike again** to deselect → back to ATM (resolved at entry).
  - The nearest-strike row is highlighted orange (ATM marker, not a selection).
- TP is a radio ladder **18 / 28 / 38 / 48 / 58 / 68 / 78 / 88 / 98** + Custom % (1–500 validated).
- 7 exit checkboxes + 2 buy-rule checkboxes per row.
- **ADD TO TRADE LIST** appends the row (duplicate symbol rejected).
- **Click any row** to reload its full settings into the panel — including switching
  the symbol, expiry list, chain table, and pinned strike back to that row.
  Edit, then **↺ UPDATE SELECTED ROW** to save all fields (budget, range, TP,
  buy rules, exits, **expiry, strike**) back into the list row.
- Pre-open you can also click monitor rows and edit strategy before the bell.

### Chain table
- Columns: Strike | Call bid/ask | Put bid/ask. ATM row highlighted.
- Auto-refreshes every 30 s while displayed (cache-aware — see rate limits below).
- Pre-open: options have **no pre-market**, so bid/ask show 0.00 — last price fills in
  and the estimate falls back with "(last, no live ask)". The engine re-quotes at entry.

### After START — live monitor
- Left: all running engines (Sym / State / Dir / Option / Qty / Entry / TP / Bid / Ask / P&L / Stock).
- Click a row → full strategy editor (right panel):
  - Budget / TP / buy rules: **always applied live**.
  - Range: only before the range locks (`H` is None); afterwards kept.
  - Expiry / strike: only before the engine's first entry.
  - Editing TP% does **not** re-price an already-resting TP order — use the
    manual limit-sell row if you need to change a live TP.
  - Exit checkboxes toggle instantly.
  - Both buy rules unticked = pause new entries for that engine.
- **FLATTEN ALL** / **FLATTEN SELECTED** market-close positions immediately.
- **＋ ADD SYMBOL**: identical setup panel in a popup; ADD while trading spawns the
  engine immediately (catches up its range from history, no retro-entry, honors the
  10:30 cutoff and 12:00 flat, 7/7 exits ON, live-editable).

---

## Paper vs real trading

| Mode | Where | What it does |
|------|-------|--------------|
| Dry run (default, GUI) | `gui.py` | Full pipeline, simulated fills locally, **no orders reach Futu** |
| Paper orders | `uv run main.py --no-dry-run` | Real orders sent to the Futu **SIMULATE** account |
| Real money | not exposed in GUI | Requires REAL env config — deliberately not enabled yet |

Run at least 2–4 weeks of paper trading before considering real money.

---

## CLI reference

```bash
uv run main.py                          # dry run, default symbols AAPL,TSLA,NVDA
uv run main.py --no-dry-run             # real orders → SIMULATE account
uv run main.py --list-expiries AAPL     # show available option expiries
uv run main.py --symbols AAPL,TSLA \
               --tp 0.28 --budget 500 \
               --expiry 2026-11-14      # or --expiry 0 = nearest
               --strike-offset 1 \
               --option-code US.AMZN261113C272500 \
               --only-side BOTH
```

---

## Configuration defaults (`main.py` Config)

| Field | Default | Field | Default |
|---|---|---|---|
| host / port | 127.0.0.1 / 11111 | tp_pct | 0.18 |
| trd_env | SIMULATE | underlying_exit_r | 0.4 |
| dry_run | True | buy_rule_breakout / ma | True / True |
| symbols | AAPL, TSLA, NVDA | ema_fast/mid/slow | 9 / 21 / 200 |
| opening_minutes | 5 | ma1/ma2/ma3 | 50 / 100 / 250 |
| trigger_frac | 0.10 | contracts | 1 |
| abort_frac | 0.50 | budget_per_symbol | 0.0 |
| option_data_source | futu | expiry_pick | 0 |
| strike_offset | 0 | strike_target | None |
| only_side | BOTH | max_order_wait_sec | 90 |
| dry_run_fill_price | 1.0 | max_premium | 0.0 |
| poll_sec | 10 | live_window_min | 5 |
| allow_reentry | False | entry_cutoff_hhmm | "10:30" |
| eod_flat_hhmm | "12:00" | session_end | "12:05" |
| heartbeat_min | 5 | | |

---

## Data feeds, rate limits & known behaviors

- **Option chain quotes**: `get_option_chain` returns zero bid/ask unless each
  contract is subscribed. The GUI overlays `get_market_snapshot` quotes
  (batched 200 codes/call) onto the chain — mid-session quotes are real.
- **Rate limits** (~10 option requests / 30 s): expiries are cached per symbol for
  the session; chains are cached per (symbol, expiry) with a 60 s TTL; on a quota
  error the GUI falls back to cached quotes with a log line instead of failing.
- **OCC codes**: Futu rejects 8-digit padded strikes. The bot converts to Futu
  dialect automatically: `US.AMZN261113C272500` (strike × 1000, unpadded).
- **No option pre-market**: pre-open bid/ask are legitimately 0.00.
- Futures permission on the account is unused and must stay unfunded.
- Options trading never permission-gates *ordering* — quotes depth is what the
  entitlements control.

---

## Troubleshooting

**Console shows `Disconnected ... reason=CallClose` when quitting** — harmless.
If it appears while the app is running and quotes die: restart FutuOpenD, then the GUI.

**Chain load failed / quota errors** — built-in caching should prevent these; if one
slips through, wait ~30 s and reload.

**A stale SIMULATE order won't go away** — cancel via OpenD:

```python
from futu import OpenSecTradeContext, TrdMarket, TrdEnv, ModifyOrderOp
ctx = OpenSecTradeContext(host="127.0.0.1", port=11111, filter_trdmarket=TrdMarket.US)
ctx.modify_order(ModifyOrderOp.CANCEL, order_id="XXXXXXXX",   # your order id
                 qty=0, price=0,
                 trd_env=TrdEnv.SIMULATE, acc_id=YOUR_SIM_ACC_ID)
```

**Monitor row won't update / strange merge bugs** — this project has a history of
duplicate function definitions after edits (Python silently keeps the *last* `def`).
Check with `grep -n "def FUNCTION_NAME" gui.py` — each must appear exactly once.

**Syntax check after any edit:**

```bash
uv run python -c "import ast; ast.parse(open('gui.py').read())"
uv run python -c "import main"
```

---

## Project layout

```
freelance/
├── main.py      # engine: Config, data fetch, indicators, SymbolEngine, Trader, CLI
├── gui.py       # Tk panel: setup frame, cart, chain viewer, monitor, ADD popup
└── pyproject.toml
```

---

## Roadmap

- [ ] OCC daily-file loader → full universe of optionable US stocks (replaces hardcoded list)
- [ ] Real-money checklist + REAL-env switch (after paper-trading weeks look good)
- [ ] Optional per-symbol max loss / daily stop

---

*Educational tool. Options carry substantial risk of loss. Past paper results say
nothing about future performance. The author is not responsible for trading losses.*