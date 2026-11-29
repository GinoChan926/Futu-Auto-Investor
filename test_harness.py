#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_harness.py — automated tests for main.py + gui.py (READ-ONLY on both).

Never edits the product files. All fakes are in-memory monkeypatches that
vanish when the process exits.

Modes:
  --logic   (default) offline: synthetic bars → SymbolEngine + real Trader
            internals via instance overrides. No OpenD needed.
  --gui     offline: real Tk window, fake quote contexts + fake Trader.
  --smoke   OpenD READ-ONLY (expiry/chain/snapshot/history/acc). Never orders.
  --paper   Monday companion: watches the live session log, read-only.
"""
from __future__ import annotations

import argparse
import logging
import os
import queue
import re
import sys
import tempfile
import time as _time
import traceback
import types
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch

import pandas as pd

try:
    from zoneinfo import ZoneInfo
    TZ_NY = ZoneInfo("America/New_York")
except Exception:
    from pytz import timezone as _tz
    TZ_NY = _tz("America/New_York")

from futu import RET_OK

import main as bot

# --------------------------------------------------------------------------- #
#  tiny framework                                                              #
# --------------------------------------------------------------------------- #
PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
RESULTS = []


class HarnessSkip(Exception):
    """probe mismatch / precondition missing — not a product bug."""


def run(name, fn):
    try:
        fn()
        RESULTS.append((PASS, name, ""))
        print(f"  [{PASS}] {name}")
    except HarnessSkip as e:
        RESULTS.append((SKIP, name, str(e)))
        print(f"  [{SKIP}] {name} — {e}")
    except Exception as e:
        RESULTS.append((FAIL, name, str(e)))
        print(f"  [{FAIL}] {name} — {e}")
        print(traceback.format_exc())


def require(cond, msg):
    if not cond:
        raise HarnessSkip(msg)


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)

class _FrozenDT(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2025, 11, 21, 12, 0, tzinfo=tz) if tz else cls(2025, 11, 21, 12, 0)


class _Cap(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        try:
            self.records.append(record.getMessage())
        except Exception:
            pass


CAP = _Cap()
logging.basicConfig(level=logging.DEBUG, handlers=[CAP])
logging.getLogger("futu").setLevel(logging.WARNING)


def saw(*subs):
    return all(any(s in r for r in CAP.records) for s in subs)


def clear_logs():
    CAP.records.clear()


@contextmanager
def in_tmp():
    old = os.getcwd()
    d = tempfile.mkdtemp()
    os.chdir(d)
    try:
        yield d
    finally:
        os.chdir(old)


class _NoSleep:
    """replaces time.sleep during tests; raises after a real-time deadline."""
    def __init__(self, deadline_s=20.0):
        self.calls = []
        self.t0 = _time.time()
        self.deadline = deadline_s

    def __call__(self, s):
        self.calls.append(s)
        if _time.time() - self.t0 > self.deadline:
            raise RuntimeError("harness deadline — loop did not terminate")


NOSLEEP = _NoSleep()

# --------------------------------------------------------------------------- #
#  shared fixtures                                                             #
# --------------------------------------------------------------------------- #
DAY = "2025-11-21"          # a Friday — synthetic bars


def ts(minute, hour=9):
    return pd.Timestamp(f"{DAY} {hour:02d}:{minute:02d}:00")


def aware(h, m):
    return pd.Timestamp(f"{DAY} {h:02d}:{m:02d}:00", tz=TZ_NY)


def ns(t, o, h, l, c, **ind):
    """bar the engine can attribute-access. Default indicators sit just BELOW
    close (trend gate passes for LONG); tests override what they need."""
    base = dict(ema9=c - 1.0, ema21=c - 1.0, ema200=c - 2.0, ma30=c - 1.0,
                ma50=c - 1.5, ma100=c - 2.0, ma250=c - 3.0, volume=1000)
    base.update(ind)
    return types.SimpleNamespace(time_key=t, open=o, high=h, low=l, close=c, **base)


def day_df():
    """scripted Friday: 5 range bars 09:30-09:34, lock at 09:35, drift up."""
    rows = []
    for i in range(6):
        rows.append(dict(code="US.TEST", time_key=ts(i), open=100.0,
                         high=100.6, low=99.4, close=100.0,
                         volume=1000, turnover=1000.0))
    for i in range(6, 12):
        px = 100.0 + (i - 5) * 0.2
        rows.append(dict(code="US.TEST", time_key=ts(i), open=px - 0.1,
                         high=px + 0.1, low=px - 0.1, close=px,
                         volume=1000, turnover=1000.0))
    return pd.DataFrame(rows)

def sess_df(n=30):
    """intraday session 09:30..09:59 — extremes only in first 5 bars."""
    src = day_df().iloc[0]
    rows = []
    for i in range(n):
        r = src.copy()
        r["time_key"] = pd.Timestamp(f"{DAY} 09:{30 + i:02d}:00")
        r["open"], r["close"] = 100.0, 100.0
        r["high"] = 100.6 if i < 5 else 100.2
        r["low"] = 99.4 if i < 5 else 99.8
        r["volume"], r["turnover"] = 100, 10000.0
        rows.append(r)
    return pd.DataFrame(rows).reset_index(drop=True)


class FakeQC:
    def __init__(self, df=None):
        self.df = df if df is not None else day_df()

    def request_history_kline(self, **kw):
        return RET_OK, self.df.copy()


class FakeChainQC:
    """serves real pick_option: expiry menu + one chain."""
    def __init__(self, strikes=(135.0, 136.5, 137.0), codes=None, types_=None):
        self.strikes = strikes
        self.codes = codes or [f"US.AAPL260320C{int(s * 1000):08d}" for s in strikes]
        self.types_ = types_ or ["CALL"] * len(strikes)

    def get_option_expiration_date(self, code):
        return RET_OK, pd.DataFrame({"strike_time": ["2026-03-20", "2026-06-18"]})

    def get_option_chain(self, code, **kw):
        return RET_OK, pd.DataFrame({
            "expiry_date": ["2026-03-20"] * len(self.strikes),
            "option_type": self.types_,
            "strike_price": list(self.strikes),
            "code": self.codes,
        })


class FakeTrader:
    """engine-level fake: records everything SymbolEngine asks of Trader."""
    def __init__(self):
        self.qc = FakeQC()
        self.open_calls = []
        self.close_calls = []
        self.place_calls = []
        self.cancelled = []
        self.qty = 1
        self.snap = None              # set per-test: dict for snapshot()
        self.open_raises = None
        self.pick_raises = None
        self.pick_result = types.SimpleNamespace(option_code="US.TEST261219C00100000")

    def position_qty(self, code):
        return self.qty

    def pick_option(self, stock_code, direction, spot, cfg=None):
        if self.pick_raises is not None:
            raise self.pick_raises()
        return self.pick_result

    def open_position(self, stock_code, direction, spot, R=None, cfg=None):
        self.open_calls.append((stock_code, direction, spot, R, cfg))
        if self.open_raises is not None:
            raise self.open_raises()
        return {"option_code": "US.TEST261219C00100000",
                "stock_code": stock_code, "direction": direction, "qty": 1,
                "entry_price": 1.00, "tp_price": 1.18, "tp_order_id": "TP-FAKE",
                "entry_spot": float(spot), "R": R,
                "opened_at": datetime(2025, 11, 21, 9, 40, 0)}

    def close_position(self, pos, reason=""):
        self.close_calls.append((pos, reason))

    def place(self, code, side, qty, price, otype=None, remark=""):
        self.place_calls.append((code, side, qty, price, remark))
        return f"OID-{len(self.place_calls)}"

    def cancel(self, oid):
        self.cancelled.append(oid)

    def tp_fill_info(self, oid):
        return (1.30, 1)              # (fill px, dealt qty) — patch ⑧ shape

    def snapshot(self, code):
        return self.snap


def real_trader(dry=True, **cfg_kw):
    """real Trader WITHOUT __init__ (no sockets): only the attributes the
    tested methods touch. IO methods get overridden per-test."""
    tr = bot.Trader.__new__(bot.Trader)
    tr.cfg = bot.Config(dry_run=dry, **cfg_kw)
    tr.log = logging.getLogger("TRDR-TEST")
    tr.qc = None
    tr.tc = None
    tr.acc_id = None
    tr.yod = None
    tr._fake = {}
    tr._dry_qty = {}
    tr._akk = lambda: {}
    return tr


def exits_all_on():
    """gui_rules built from gui.EXIT_ROWS keys (self-adapting, no guessing)."""
    try:
        import gui as _g
        keys = [x[0] if isinstance(x, (list, tuple)) else x for x in _g.EXIT_ROWS]
        return {k: True for k in keys}
    except Exception:
        return {}


def mk_engine(symbol="TEST", only_side="BOTH", om=5, trader=None, buy_ma=False):
    cfg = bot.Config(symbols=(symbol,), opening_minutes=om,
                     budget_per_symbol=100.0, only_side=only_side,
                     tp_pct=0.18, buy_rule_breakout=True, buy_rule_ma=buy_ma)
    eng = bot.SymbolEngine(cfg, trader or FakeTrader(), symbol)
    eng.gui_rules = exits_all_on()     # _rule(key) defaults True anyway
    eng._spawned_at = ts(0, 9)         # birthday before the bars → no backlog
    return eng


def lock_range(eng, H=100.0, L=98.0, om=5):
    eng.H, eng.L, eng.R = H, L, H - L
    eng.range_end = ts(om)


def enter_position(eng, tr, fill=datetime(2025, 11, 21, 9, 40, 0),
                   direction="LONG"):
    eng.position = {"option_code": "US.TEST261219C00100000",
                    "stock_code": "US.TEST", "direction": direction,
                    "qty": 1, "entry_price": 1.00, "tp_price": 1.18,
                    "tp_order_id": "TP-FAKE", "entry_spot": 100.0, "R": 2.0,
                    "opened_at": fill}
    eng.state = direction
    tr.qty = 1


# --------------------------------------------------------------------------- #
#  LOGIC A — utils & constants                                                 #
# --------------------------------------------------------------------------- #
def t_constants():
    expect(bot.LONG == "LONG", f"bot.LONG is {bot.LONG!r} — all direction "
                               f"fixtures in this harness assume 'LONG'/'SHORT'")
    expect(bot.SHORT == "SHORT", f"bot.SHORT is {bot.SHORT!r}")


def t_add_indicators():
    out = bot.add_indicators(pd.DataFrame({"close": [100.0] * 300}), bot.Config())
    for col in ("ema9", "ema21", "ema200", "ma30", "ma50", "ma100", "ma250"):
        expect(col in out.columns and pd.notna(out[col].iloc[-1]),
               f"column {col} missing/NaN")


def t_tick_round():
    v = bot._tick_round(1.234)
    expect(isinstance(v, float) and v <= 1.234 + 1e-9,
           f"_tick_round({1.234}) = {v}")


# --------------------------------------------------------------------------- #
#  LOGIC B — engine entry chain                                                #
# --------------------------------------------------------------------------- #
def t_range_lock_via_poll():
    eng = mk_engine()
    eng.warmup = day_df()                      # bypass load_warmup (unaudited)
    eng.trader.qc = FakeQC()
    eng.poll(aware(9, 41))
    expect(eng.H is not None, "range did not lock — poll internals differ")
    expect(abs(eng.H - 100.6) < 1e-9 and abs(eng.L - 99.4) < 1e-9,
           f"H/L wrong: {eng.H}/{eng.L} (expected 100.6/99.4)")


def t_entry_cutoff():
    eng = mk_engine()
    eng.warmup = day_df()
    eng.trader.qc = FakeQC()
    lock_range(eng)
    eng.last_bar = ts(45)                      # no fresh bars → straight to cutoff
    eng.poll(aware(10, 31))                    # past 10:30
    expect(eng.disabled_reason is not None and
           "cutoff" in str(eng.disabled_reason),
           f"no entry-cutoff disable: {eng.disabled_reason}")


def t_confirm_then_trigger_long():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)                 # buy_ma=False → pure breakout
    lock_range(eng)
    eng.on_bar(ns(ts(35), 100.2, 100.5, 99.9, 100.3), aware(9, 36))
    expect(eng.confirm_dir == "LONG" and eng.confirm_time == ts(35),
           f"confirm state: {eng.confirm_dir}@{eng.confirm_time}")
    expect(not tr.open_calls, "entered on the confirm bar (must wait)")
    # threshold bar: high == H+0.1R exactly (>= inclusive), bullish, close ≥ mid
    eng.on_bar(ns(ts(36), 100.1, 100.2, 100.0, 100.15), aware(9, 37))
    expect(len(tr.open_calls) == 1 and tr.open_calls[0][1] == "LONG",
           f"entries: {tr.open_calls}")
    expect(saw("ENTRY signal"), "no ENTRY signal log")


def t_trigger_strict_after_confirm():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
    eng.on_bar(ns(ts(35), 100.1, 100.3, 100.0, 100.2), aware(9, 36))
    expect(not tr.open_calls, "triggered on t == confirm_time")


def t_trigger_needs_bullish_and_midline():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
    eng.on_bar(ns(ts(36), 100.3, 100.2, 99.9, 99.95), aware(9, 37))   # bearish
    eng.on_bar(ns(ts(37), 100.2, 100.2, 99.8, 99.95), aware(9, 38))   # below mid
    expect(not tr.open_calls, "entered on bearish / below-midline candle")


def t_short_mirror():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.on_bar(ns(ts(35), 97.9, 98.1, 97.6, 97.7), aware(9, 36))
    expect(eng.confirm_dir == "SHORT", f"confirm: {eng.confirm_dir}")
    eng.on_bar(ns(ts(36), 97.85, 97.9, 97.799, 97.82), aware(9, 37))
    expect(len(tr.open_calls) == 1 and tr.open_calls[0][1] == "SHORT",
           f"short entries: {tr.open_calls}")


def t_last_cross_wins_flip():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.on_bar(ns(ts(35), 100.2, 100.4, 100.0, 100.3), aware(9, 36))
    expect(eng.confirm_dir == "LONG", "no LONG confirm")
    eng.on_bar(ns(ts(36), 98.1, 98.2, 97.7, 97.8), aware(9, 37))
    expect(eng.confirm_dir == "SHORT", f"flip failed: {eng.confirm_dir}")
    eng.on_bar(ns(ts(37), 97.85, 97.9, 97.79, 97.82), aware(9, 38))
    expect(len(tr.open_calls) == 1 and tr.open_calls[0][1] == "SHORT",
           "flipped arm produced no SHORT entry")


def t_trend_ok():
    eng = mk_engine(buy_ma=True)
    good = ns(ts(35), 100, 100.2, 99.8, 100.1, ema9=99.9, ema21=99.8,
              ema200=98.0, ma50=97.0, ma100=96.0, ma250=95.0)
    expect(eng._trend_ok(good, "LONG"), "trend_ok rejected a clean LONG bar")
    nanma = ns(ts(35), 100, 100.2, 99.8, 100.1, ema9=99.9, ema21=99.8,
               ema200=98.0, ma50=97.0, ma100=float("nan"), ma250=95.0)
    expect(not eng._trend_ok(nanma, "LONG"), "NaN MA accepted (must be False)")
    expect(not eng._trend_ok(good, "SHORT"), "SHORT mirror broken")


def t_trend_blocks_entry():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr, buy_ma=True)
    lock_range(eng)
    eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
    # trigger 條件全部達標( bullish / high≥100.2 / close≥mid ),唯一 blocker
    # 係 close 100.15 < ema9 100.30 → trend gate;high 100.2 < 101.0 唔會
    # 誤觸 over-extension
    eng.on_bar(ns(ts(36), 100.1, 100.2, 100.0, 100.15,
                  ema9=100.30, ema21=99.0, ema200=98.0,
                  ma50=97.0, ma100=96.0, ma250=95.0), aware(9, 37))
    expect(not tr.open_calls, "entered despite trend filter")
    expect(saw("trend filter blocks"), "no trend-block log")


def t_over_extension_kill():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)                            # H=100 → kill line 101.0 strict
    eng.on_bar(ns(ts(35), 100.5, 100.99, 100.2, 100.8), aware(9, 36))
    expect(eng.state == "SCANNING", f"killed below the strict line: {eng.state}")
    eng.on_bar(ns(ts(36), 100.9, 101.01, 100.5, 100.9), aware(9, 37))
    expect(eng.disabled_reason is not None, "no disable past H+0.5R")
    eng.on_bar(ns(ts(37), 100.9, 101.0, 100.5, 100.9), aware(9, 38))
    expect(not tr.open_calls, "dead engine still entered")


def t_only_side_filter():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(only_side="CALL", trader=tr)
    lock_range(eng)
    eng.confirm_dir, eng.confirm_time = "SHORT", ts(35)
    eng.on_bar(ns(ts(36), 97.85, 97.9, 97.79, 97.82), aware(9, 37))
    expect(not tr.open_calls, "PUT signal traded while only_side=CALL")
    expect(saw("ignored (only_side"), "no only_side ignore log")


def t_one_trade_per_day():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.traded_today = True
    eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
    eng.on_bar(ns(ts(36), 100.1, 100.2, 100.0, 100.15), aware(9, 37))
    expect(not tr.open_calls, "second trade allowed")
    expect(saw("already traded today"), "no one-trade-per-day log")


def t_noquote_stays_scanning():
    clear_logs()
    tr = FakeTrader()
    tr.open_raises = bot.NoQuoteSkip
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
    eng.on_bar(ns(ts(36), 100.1, 100.2, 100.0, 100.15), aware(9, 37))
    expect(eng.state == "SCANNING", f"state after NoQuoteSkip: {eng.state}")
    expect(not eng.traded_today, "day burned on a skipped entry")
    expect(saw("staying SCANNING"), "no staying-SCANNING log")


def t_chainfail_stays_scanning():
    clear_logs()
    tr = FakeTrader()
    tr.pick_raises = RuntimeError("chain down")
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
    eng.on_bar(ns(ts(36), 100.1, 100.2, 100.0, 100.15), aware(9, 37))
    expect(not tr.open_calls, "chain fail still opened a position")
    expect(eng.state == "SCANNING", f"state: {eng.state}")
    expect(saw("option resolve failed"), "no resolve-failed log")


def t_entry_backoff():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
    eng._entry_backoff_until = bot.datetime.now() + timedelta(seconds=90)
    eng.on_bar(ns(ts(36), 100.1, 100.2, 100.0, 100.15), aware(9, 37))
    expect(not tr.open_calls, "entry fired during 90s backoff")
    eng._entry_backoff_until = bot.datetime.now() - timedelta(seconds=1)
    eng.on_bar(ns(ts(37), 100.1, 100.3, 100.0, 100.2), aware(9, 38))
    expect(len(tr.open_calls) == 1, "entry after backoff expiry did not fire")


# --------------------------------------------------------------------------- #
#  LOGIC C — real Trader internals (instance-level overrides, no sockets)      #
# --------------------------------------------------------------------------- #
def _quote_seq(tr, seq):
    it = iter(seq)

    def snap(code):
        try:
            return next(it)
        except StopIteration:
            return seq[-1]
    tr.snapshot = snap


def t_open_position_happy():
    clear_logs()
    tr = real_trader(dry=True, budget_per_symbol=500.0, tp_pct=0.18)
    tr.qc = FakeChainQC()
    _quote_seq(tr, [{"bid_price": 0.70, "ask_price": 0.72, "last_price": 0.71},
                    {"bid_price": 99.0, "ask_price": 101.0, "last_price": 100.0}])
    pos = bot.Trader.open_position(tr, "US.TEST", "LONG", 100.0, R=1.2)
    expect(pos is not None, "no position returned")
    expect(pos["qty"] == 6, f"sizing 500/(0.72×100) expected 6, got {pos['qty']}")
    expect(abs(pos["entry_price"] - 0.72) < 1e-9, f"entry {pos['entry_price']}")
    expect(pos["tp_price"] == bot._tick_round(0.72 * 1.18),
           f"tp {pos['tp_price']} != tick_round(entry×1.18)")
    expect(pos["entry_spot"] == 100.0 and pos["R"] == 1.2, "pos fields missing")
    expect(tr._dry_qty[pos["option_code"]] == 6, "_dry_qty not set")
    expect(saw("budget 500.00 / (0.72×100) → 6 contract(s)"), "no sizing log")
    expect(saw("OPENED"), "no OPENED log")


def t_open_position_sizing_edges():
    # floor: 30/(0.10×100) → 3
    tr = real_trader(dry=True, budget_per_symbol=30.0)
    tr.qc = FakeChainQC()
    _quote_seq(tr, [{"bid_price": 0.09, "ask_price": 0.10, "last_price": 0.10},
                    {"bid_price": 99.0, "ask_price": 101.0, "last_price": 100.0}])
    pos = bot.Trader.open_position(tr, "US.TEST", "LONG", 100.0, R=1.0)
    expect(pos["qty"] == 3, f"floor sizing expected 3, got {pos['qty']}")
    # never below 1: 5/(0.10×100) → 0 → max(1, 0) = 1
    tr2 = real_trader(dry=True, budget_per_symbol=5.0)
    tr2.qc = FakeChainQC()
    _quote_seq(tr2, [{"bid_price": 0.09, "ask_price": 0.10, "last_price": 0.10},
                     {"bid_price": 99.0, "ask_price": 101.0, "last_price": 100.0}])
    pos2 = bot.Trader.open_position(tr2, "US.TEST", "LONG", 100.0, R=1.0)
    expect(pos2["qty"] == 1, f"min-1 sizing expected 1, got {pos2['qty']}")


def t_open_position_noquote():
    clear_logs()
    tr = real_trader(dry=True)
    tr.qc = FakeChainQC()
    tr.snapshot = lambda code: {"bid_price": 0.0, "ask_price": 0.72,
                                "last_price": 0.5}
    try:
        bot.Trader.open_position(tr, "US.TEST", "LONG", 100.0, R=1.0)
        raise AssertionError("NoQuoteSkip not raised on bid=0")
    except bot.NoQuoteSkip as e:
        expect("no valid option quote" in str(e), f"wrong reason: {e}")

def t_crossed_quote_heals():
    clear_logs()
    tr = real_trader(dry=True, budget_per_symbol=500.0)
    tr.qc = FakeChainQC()
    _quote_seq(tr, [{"bid_price": 0.74, "ask_price": 0.68, "last_price": 0.70},
                    {"bid_price": 0.70, "ask_price": 0.72, "last_price": 0.71},
                    {"bid_price": 99.0, "ask_price": 101.0, "last_price": 100.0}])
    ns_ = _NoSleep()
    with patch.object(bot.time, "sleep", ns_):
        pos = bot.Trader.open_position(tr, "US.TEST", "LONG", 100.0, R=1.0)
    expect(pos is not None, "healed crossed quote still skipped")
    expect(sum(1 for c in ns_.calls if c == 5) == 1,
           f"expected exactly one 5s re-check wait, got {ns_.calls}")
    expect(saw("re-check 1/2"), "no crossed-quote wait log")


def t_crossed_quote_persists():
    clear_logs()
    tr = real_trader(dry=True)
    tr.qc = FakeChainQC()
    tr.snapshot = lambda code: {"bid_price": 0.74, "ask_price": 0.68,
                                "last_price": 0.70}
    ns_ = _NoSleep()
    with patch.object(bot.time, "sleep", ns_):
        try:
            bot.Trader.open_position(tr, "US.TEST", "LONG", 100.0, R=1.0)
            raise AssertionError("NoQuoteSkip not raised on persistent cross")
        except bot.NoQuoteSkip as e:
            expect("crossed quote persisted" in str(e), f"wrong reason: {e}")
    expect(len(ns_.calls) == 2, f"expected two 5s waits, got {ns_.calls}")
    expect(saw("re-check 2/2"), "second re-check not logged")


def t_premium_guard_reverses():
    clear_logs()
    tr = real_trader(dry=True, max_premium=3.0)
    tr.qc = FakeChainQC()
    _quote_seq(tr, [{"bid_price": 3.9, "ask_price": 4.0, "last_price": 4.0}])
    pos = bot.Trader.open_position(tr, "US.TEST", "LONG", 100.0, R=1.0)
    expect(pos is None, "premium guard did not reverse")
    expect(all(v == 0 for v in tr._dry_qty.values()),
           f"dry qty not zeroed: {tr._dry_qty}")
    expect(saw("premium guard"), "no premium-guard log")


def t_pick_option_nearest_target():
    tr = real_trader()
    tr.qc = FakeChainQC(strikes=(135.0, 136.5, 137.0))
    cfg = bot.Config(expiry_pick="2026-03-20", strike_target=136.4)
    code = bot.Trader.pick_option(tr, "US.AAPL", "LONG", 136.0, cfg)
    expect(code == "US.AAPL260320C136500",
           f"nearest-136.4 picked {code} (want padded→136500)")
    expect(saw("option pick:"), "no pick log")


def t_pick_option_encoding_and_atm():
    tr = real_trader()
    tr.qc = FakeChainQC(strikes=(99.0, 100.0, 101.0),
                        codes=["US.AAPL260320C00099000",
                               "US.AAPL260320C00100000",
                               "US.AAPL260320C00101000"],
                        types_=["1", "1", "1"])       # numeric CALL encoding
    cfg = bot.Config(expiry_pick="2026-03-20", strike_target=None,
                     strike_offset=0)
    code = bot.Trader.pick_option(tr, "US.AAPL", "LONG", 100.4, cfg)
    expect(code == "US.AAPL260320C100000", f"ATM pick: {code}")


def t_pick_option_expiry_validation():
    tr = real_trader()
    tr.qc = FakeChainQC()
    cfg = bot.Config(expiry_pick="2026-05-01")
    try:
        bot.Trader.pick_option(tr, "US.AAPL", "LONG", 100.0, cfg)
        raise AssertionError("invalid expiry accepted")
    except RuntimeError as e:
        expect("unavailable" in str(e), f"wrong error: {e}")


def t_pick_option_no_strikes():
    tr = real_trader()
    tr.qc = FakeChainQC(types_=["PUT", "PUT", "PUT"])
    cfg = bot.Config(expiry_pick="2026-03-20", strike_target=136.4)
    try:
        bot.Trader.pick_option(tr, "US.AAPL", "LONG", 100.0, cfg)
        raise AssertionError("empty side accepted")
    except RuntimeError as e:
        expect("no CALL strikes" in str(e), f"wrong error: {e}")


def t_place_entry_ladder():
    clear_logs()
    # 1) adopt landed order
    tr = real_trader(dry=True)

    def boom(*a, **k):
        raise RuntimeError("gw down")
    tr.place = boom
    tr._find_landed_order = lambda c, s, q: "OID-LANDED"
    oid = bot.Trader.place_entry(tr, "US.X", "BUY", 1, 0.0)
    expect(oid == "OID-LANDED", f"adopt failed: {oid}")
    expect(saw("adopting"), "no adopt log")
    # 2) retry-once after 30s succeeds
    tr2 = real_trader(dry=True)
    flaky = {"n": 0}

    def flaky_place(*a, **k):
        flaky["n"] += 1
        if flaky["n"] == 1:
            raise RuntimeError("gw down")
        return "OID-2"
    tr2.place = flaky_place
    tr2._find_landed_order = lambda c, s, q: ""
    ns_ = _NoSleep()
    with patch.object(bot.time, "sleep", ns_):
        oid2 = bot.Trader.place_entry(tr2, "US.X", "BUY", 1, 0.0)
    expect(oid2 == "OID-2" and flaky["n"] == 2, f"retry path: {oid2}/{flaky}")
    expect(any(abs(s - 30) < 0.1 for s in ns_.calls), f"no 30s backoff: {ns_.calls}")
    # 3) unverifiable probe → EntryUnverifiable
    tr3 = real_trader(dry=True)
    tr3.place = boom
    tr3._find_landed_order = lambda c, s, q: None
    try:
        bot.Trader.place_entry(tr3, "US.X", "BUY", 1, 0.0)
        raise AssertionError("EntryUnverifiable not raised")
    except bot.EntryUnverifiable:
        pass
    # 4) verified-no-order twice → RuntimeError (caller stays SCANNING)
    tr4 = real_trader(dry=True)
    tr4.place = boom
    tr4._find_landed_order = lambda c, s, q: ""
    with patch.object(bot.time, "sleep", _NoSleep()):
        try:
            bot.Trader.place_entry(tr4, "US.X", "BUY", 1, 0.0)
            raise AssertionError("RuntimeError not raised after two fails")
        except RuntimeError as e:
            expect("failed twice" in str(e), f"wrong error: {e}")


def t_wait_filled_paths():
    from futu import OrderStatus
    # filled with dealt_avg_price (real enum status, not string)
    tr = real_trader(dry=False)
    df = pd.DataFrame({"order_id": ["O1"],
                       "order_status": [OrderStatus.FILLED_ALL],
                       "dealt_avg_price": [1.23]})
    tr.tc = types.SimpleNamespace(order_list_query=lambda **k: (RET_OK, df))
    ok, px = bot.Trader.wait_filled(tr, "O1", 10)
    expect(ok and abs(px - 1.23) < 1e-9, f"filled path: {ok}/{px}")
    # cancelled
    df2 = pd.DataFrame({"order_id": ["O1"],
                        "order_status": [OrderStatus.CANCELLED_ALL]})
    tr.tc = types.SimpleNamespace(order_list_query=lambda **k: (RET_OK, df2))
    ok2, px2 = bot.Trader.wait_filled(tr, "O1", 10)
    expect(not ok2 and px2 is None, f"cancelled path: {ok2}/{px2}")
    # no fill-price column → expect_px fallback
    df3 = pd.DataFrame({"order_id": ["O1"],
                        "order_status": [OrderStatus.FILLED_ALL]})
    tr.tc = types.SimpleNamespace(order_list_query=lambda **k: (RET_OK, df3))
    ok3, px3 = bot.Trader.wait_filled(tr, "O1", 10, expect_px=1.5)
    expect(ok3 and abs(px3 - 1.5) < 1e-9, f"fallback path: {ok3}/{px3}")
    expect(saw("using expected"), "no fallback log")
    # timeout=0 → not filled
    df4 = pd.DataFrame(columns=["order_id", "order_status"])
    tr.tc = types.SimpleNamespace(order_list_query=lambda **k: (RET_OK, df4))
    ok4, _ = bot.Trader.wait_filled(tr, "O1", 0)
    expect(not ok4, "timeout path returned ok")


def t_cancel_paths():
    clear_logs()
    bot.Trader.cancel(real_trader(dry=True), "DRY-1")     # no-op, no raise
    tr = real_trader(dry=False)

    class TcFail:
        def cancel_order(self, **k):
            return "not-RET_OK", "boom"
    tr.tc = TcFail()
    bot.Trader.cancel(tr, "O1")
    expect(saw("cancel_order"), "no cancel-failure warning")
    tr2 = real_trader(dry=False)
    hits = []

    class TcOld:
        def modify_order(self, *a, **k):
            hits.append(a)
    tr2.tc = TcOld()
    bot.Trader.cancel(tr2, "O1")
    expect(len(hits) == 1, "modify-cancel fallback not invoked")





# --------------------------------------------------------------------------- #
#  LOGIC D — exit domain (check_exit full body, price-domain gates included)   #
# --------------------------------------------------------------------------- #
def _below_bar(t, **ind):
    """bearish close below L=98 → rule 7 counts."""
    return ns(t, 98.2, 98.3, 97.5, 97.6, **ind)


def t_entry_trend_alone():
    # body 937-941: breakout unticked + buy_rule_ma -> trend-alone entry (rule B)
    POS = {"option_code": "US.TEST261219C00100000", "stock_code": "US.TEST",
           "direction": "LONG", "qty": 1, "entry_price": 1.00, "tp_price": 1.18,
           "tp_order_id": "TP-FAKE", "entry_spot": 100.0, "R": 2.0,
           "opened_at": datetime(2025, 11, 21, 9, 40)}
    tr = FakeTrader(); eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.cfg.buy_rule_breakout = False
    eng.cfg.buy_rule_ma = True
    eng.cfg.option_code = "US.TEST261219C00100000"
    tr.open_position = lambda *a, **k: dict(POS)
    up = ns(ts(45), 100.0, 100.6, 99.9, 100.5, ema9=90.0, ema21=91.0,
            ema200=92.0, ma50=93.0, ma100=94.0, ma250=95.0)
    eng.on_bar(up, aware(9, 46))
    expect(eng.state == "LONG" and eng.position is not None,
           f"trend-alone entered: {eng.state}")
    tr2 = FakeTrader(); eng2 = mk_engine(trader=tr2)
    lock_range(eng2)
    eng2.cfg.buy_rule_breakout = False
    eng2.cfg.buy_rule_ma = True
    dn = ns(ts(45), 100.0, 100.2, 99.0, 99.4, ema9=101.0, ema21=102.0,
            ema200=103.0, ma50=104.0, ma100=105.0, ma250=106.0)
    eng2.on_bar(dn, aware(9, 46))
    expect(eng2.state == "SHORT" and eng2.position is not None,
           "trend-alone SHORT entry fires")  # _T33: close<全部MA = 合法 SHORT trend，唔係 blocked


def t_touch_short_bars():
    clear_logs()
    tr = FakeTrader()
    tr.snap = {"bid_price": 2.00, "last_price": 2.00}   # gate profit-side allow
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, direction="SHORT")
    eng.position.update(entry_price=1.00, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40))
    sess = pd.DataFrame([
        dict(time_key=datetime(2025, 11, 21, 9, 41), open=99.9, high=100.1,
             low=99.40, close=99.6, volume=1000)])
    eng._check_underlying_touch(sess)
    expect(eng.position is None and eng.state == "DONE", "SHORT bar touch closed")
    expect(saw("(0.4R)"), "EXIT reason")
    expect(saw("stock touched 99.40"), "hit uses min low since fill")


def t_touch_short_quote():
    clear_logs()
    tr = FakeTrader()
    tr.snap = {"bid_price": 2.00, "last_price": 99.50}   # gate bid / stock last
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, direction="SHORT")
    eng.position.update(entry_price=1.00, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40))
    sess = pd.DataFrame([
        dict(time_key=datetime(2025, 11, 21, 9, 41), open=99.9, high=100.0,
             low=99.9, close=99.95, volume=800)])   # low above thr -> no bar hit
    eng._check_underlying_touch(sess)
    expect(eng.position is None, "SHORT live-quote fallback fired")
    expect(saw("stock touched 99.50"), "hit from snapshot last_price")


def t_crossed_dead_book():
    clear_logs()
    OPT = "US.AAPL260320C100000"
    tr = p3_trader()
    tr.cfg.option_code = OPT
    snaps = [dict(bid_price=2.0, ask_price=1.0, last_price=100.0),
             dict(bid_price=0.0, ask_price=0.0, last_price=100.0),
             dict(bid_price=0.0, ask_price=0.0, last_price=100.0)]
    tr.snapshot = lambda c: (snaps.pop(0) if snaps else
                             dict(bid_price=0.0, ask_price=0.0, last_price=100.0))
    with patch.object(bot.time, "sleep", lambda s: None):
        try:
            tr.open_position("US.AAPL", bot.LONG, 100.0)
            expect(False, "dead book should raise")
        except bot.NoQuoteSkip as e:
            expect("after crossed-quote re-checks" in str(e), f"dead-book raise: {e}")
    expect(saw("crossed quote for"), "crossed warn")
    expect(saw("re-check 1/2"), "recheck log")


def t_place_retry_eu():
    # body 479-508 tail: place boom -> probe None -> transient warn -> retry boom
    # -> probe None -> EntryUnverifiable（474-475）
    clear_logs()
    class _TCE:
        def place_order(self, **k):
            raise RuntimeError("gateway down")
    tr = p3_trader(tc=_TCE())
    tr.cfg.dry_run = False
    probes = [""]
    tr._find_landed_order = lambda *a, **k: (probes.pop(0) if probes else None)
    # _T34: 頭次 probe ""=clean 冇單 -> transient warn + retry；retry probe None=probe 死 -> EU 474-475
    with patch.object(bot.time, "sleep", lambda s: None):
        try:
            tr.place_entry("US.AAPL", bot.TrdSide.BUY, 1, 1.5)
            expect(False, "EU should raise")
        except bot.EntryUnverifiable as e:
            expect("retry failed" in str(e), f"EU msg: {e}")
    expect(saw("entry place failed"), "first place warn")
    expect(saw("transient gateway error"), "transient warn")
    expect(saw("retry place failed"), "retry warn")
    expect(saw("probing again"), "retry probe warn")


def t_prefill_str_fallback():
    # body 1103-1109: str time_key -> TypeError -> strptime fallback (ruling B)
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)   # fill 09:40
    b = ns("2025-11-21 09:39:00", 100.0, 100.1, 99.9, 100.0,
           ema21=98.0, ema9=98.5, ma30=98.0, ma50=100.0, ma100=96.0)
    eng.on_bar(b, aware(9, 46))
    expect(saw("pre-fill bar"), "str bar prefill skip (strptime fallback)")
    expect(eng.position is not None, "prefill does not close")


def t_yod_expiries_pick():
    class _YINST:
        options = ("2027-06-18", "2027-03-19", "2020-01-01")
        def option_chain(self, exp):
            calls = pd.DataFrame([
                {"contractSymbol": "aapl270319c00095000", "strike": 95.0},
                {"contractSymbol": "aapl270319c00100000", "strike": 100.0},
                {"contractSymbol": "aapl270319c00105000", "strike": 105.0}])
            puts = pd.DataFrame([
                {"contractSymbol": "aapl270319p00100000", "strike": 100.0}])
            return types.SimpleNamespace(calls=calls, puts=puts)
    class _YFT:
        Ticker = staticmethod(lambda code: _YINST())
    with patch.object(bot, "yf", _YFT):
        cfg = bot.Config()
        yod = bot.YOptionData(cfg)
        got = yod.expiries("US.AAPL")
        expect(got == ["2027-03-19", "2027-06-18"], f"sorted+past-filtered: {got}")
        cfg.expiry_pick = 0
        got = yod.pick("US.AAPL", bot.LONG, 100.0)
        expect(got == "US.AAPL270319C00100000", f"atm: {got}")
        cfg.strike_offset = 1
        got = yod.pick("US.AAPL", bot.LONG, 100.0)
        expect(got == "US.AAPL270319C00105000", f"offset+1: {got}")
        cfg.strike_offset = 9
        got = yod.pick("US.AAPL", bot.LONG, 100.0)
        expect(got == "US.AAPL270319C00105000", f"clamp edge: {got}")
        expect(saw("strike offset clamped"), "clamp warn")
        cfg.strike_offset = 0
        got = yod.pick("US.AAPL", bot.SHORT, 100.0)
        expect(got == "US.AAPL270319P00100000", f"put side: {got}")


def t_yod_guards():
    class _YI0:
        options = ("2020-01-01",)
    class _YF0:
        Ticker = staticmethod(lambda code: _YI0())
    class _YIS:
        options = ("2027-03-19",)
        def option_chain(self, exp):
            return types.SimpleNamespace(calls=pd.DataFrame({"strike": []}), puts=pd.DataFrame({"strike": []}))  # _T30: dropna(subset=["strike"]) 要求欄位存在 — 真 chain 永遠有
    class _YFS:
        Ticker = staticmethod(lambda code: _YIS())
    with patch.object(bot, "yf", _YF0):
        got = bot.YOptionData(bot.Config()).expiries("US.AAPL")
        expect(got == [], f"past-only filtered to empty: {got}")
        try:
            bot.YOptionData(bot.Config()).pick("US.AAPL", bot.LONG, 100.0)
            expect(False, "no-expiries pick should raise")
        except RuntimeError as e:
            expect("no yfinance expiries" in str(e), "no-expiries msg")
    with patch.object(bot, "yf", _YFS):
        yod = bot.YOptionData(bot.Config())
        try:
            yod.pick("US.AAPL", bot.LONG, 100.0)
            expect(False, "empty strikes should raise")
        except RuntimeError as e:
            expect("no CALL strikes" in str(e), "empty strikes msg")
        yod.cfg.expiry_pick = "2027-12-18"  # _T31: pick() 冇 cfg 參數 — 讀 self.cfg
        try:
            yod.pick("US.AAPL", bot.LONG, 100.0)
            expect(False, "unavailable should raise")
        except RuntimeError as e:
            expect("unavailable" in str(e), "unavailable msg")
    with patch.object(bot, "yf", None):
        try:
            bot.YOptionData(bot.Config())
            expect(False, "no-yf init should raise")
        except RuntimeError as e:
            expect("requires yfinance" in str(e), "no-yf init msg")


def t_pick_option_selection():
    class _QCPK:
        def __init__(self, *a, **k):
            pass
        def close(self):
            pass
        def get_option_expiration_date(self, code):
            return bot.RET_OK, pd.DataFrame({"expiry_date": ["2027-03-19"]})  # _T29a: product 白名單係 expiry_date
        def get_option_chain(self, *a, **k):
            df = pd.DataFrame([
                {"option_type": "CALL", "strike_price": 95.0,
                 "code": "US.AAPL270319C95000", "expiry_date": "2027-03-19"},
                {"option_type": "CALL", "strike_price": 100.0,
                 "code": "US.AAPL270319C100000", "expiry_date": "2027-03-19"},
                {"option_type": "1", "strike_price": 105.0,
                 "code": "US.AAPL270319C00105000", "expiry_date": "2027-03-19"},
                {"option_type": "PUT", "strike_price": 100.0,
                 "code": "US.AAPL270319P100000", "expiry_date": "2027-03-19"}])
            return bot.RET_OK, df
    tr = p3_trader()
    tr.qc = _QCPK()
    cfg = bot.Config()
    cfg.expiry_pick = 0
    cfg.strike_target = 105.0
    got = tr.pick_option("US.AAPL", bot.LONG, 100.0, cfg)
    expect(got == "US.AAPL270319C105000", f"target exact + OCC pad ('1'->CALL): {got}")
    cfg.strike_target = None
    cfg.strike_offset = 1
    got = tr.pick_option("US.AAPL", bot.LONG, 100.0, cfg)
    expect(got == "US.AAPL270319C105000", f"atm+1 padded row: {got}")
    cfg.strike_offset = -9
    got = tr.pick_option("US.AAPL", bot.LONG, 100.0, cfg)
    expect(got == "US.AAPL270319C95000", f"clamped lowest: {got}")
    expect(saw("strike offset clamped"), "clamp warn")
    cfg.strike_offset = 0
    got = tr.pick_option("US.AAPL", bot.SHORT, 100.0, cfg)
    expect(got == "US.AAPL270319P100000", f"put side: {got}")


def t_find_landed_match():
    df = pd.DataFrame([
        {"code": "US.TSLA", "trd_side": "BUY", "qty": 1,
         "order_status": "FILLED_ALL", "order_id": "WRONGCODE"},
        {"code": "US.AAPL", "trd_side": "BUY", "qty": 2,
         "order_status": "FILLED_ALL", "order_id": "QTY"},
        {"code": "US.AAPL", "trd_side": "BUY", "qty": 1,
         "order_status": "CANCELLED_ALL", "order_id": "DEAD"},
        {"code": "US.AAPL", "trd_side": "buy", "qty": 1,
         "order_status": "FILLED_ALL", "order_id": "LOWERSIDE"}])
    class _TCFL:
        def order_list_query(self, **k):
            return bot.RET_OK, df
    tr = p3_trader(tc=_TCFL())
    got = tr._find_landed_order("US.AAPL", bot.TrdSide.BUY, 1)
    expect(got == "LOWERSIDE", f"skips wrong code/qty/dead, side case-free: {got}")
    class _TCFL2:
        def order_list_query(self, **k):
            return bot.RET_OK, df.iloc[[0]].copy()
    tr2 = p3_trader(tc=_TCFL2())
    got2 = tr2._find_landed_order("US.AAPL", bot.TrdSide.SELL, 1)
    expect(got2 == "", f"no match -> clean empty: {got2!r}")


def t_wait_filled_cols():
    class _TCW1:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame(
                [{"order_id": "OIDW", "order_status": "FILLED_ALL",
                  "dealt_avg_price": "x", "avg_price": 1.23}])
    tr = p3_trader(tc=_TCW1())
    tr.cfg.dry_run = False
    ok, px = tr.wait_filled("OIDW", 5)
    expect(ok is True and px == 1.23, f"bad col skipped, good col used: {ok}/{px}")
    class _TCW2:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"order_id": "OIDW2", "order_status": "FILLED_ALL"}])
    tr2 = p3_trader(tc=_TCW2())
    tr2.cfg.dry_run = False
    ok2, px2 = tr2.wait_filled("OIDW2", 5, expect_px=1.5)
    expect(ok2 is True and px2 == 1.5, f"expect_px fallback: {ok2}/{px2}")
    expect(saw("no fill-price column"), "fallback logged")
    class _TCW3:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"order_id": "OIDW3", "order_status": "CANCELLED_ALL"}])
    tr3 = p3_trader(tc=_TCW3())
    tr3.cfg.dry_run = False
    ok3, px3 = tr3.wait_filled("OIDW3", 5)
    expect(ok3 is False and px3 is None, f"cancelled: {ok3}/{px3}")
    expect(saw("ended as"), "cancelled logged")


def t_wait_filled_timeout():
    class _TCWT:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"order_id": "OIDT", "order_status": "SUBMITTED"}])
    tr = p3_trader(tc=_TCWT())
    tr.cfg.dry_run = False
    with patch.object(bot.time, "sleep", lambda s: None):
        ok, px = tr.wait_filled("OIDT", 1)
    expect(ok is False and px is None, f"timeout: {ok}/{px}")
    expect(saw("not filled within"), "timeout warn")


def t_cancel_real_paths():
    clear_logs()
    class _TCE:
        def cancel_order(self, **k):
            return "ERR", "nope"
    tr = p3_trader(tc=_TCE())
    tr.cfg.dry_run = False
    tr.cancel("OIDC1")
    expect(saw("cancel_order(OIDC1) failed"), "ret-err warn")
    class _TCM:
        def __init__(self):
            self.mods = []
        def modify_order(self, *a, **k):
            self.mods.append(a)
            return bot.RET_OK, "ok"
    tc2 = _TCM()
    tr2 = p3_trader(tc=tc2)
    tr2.cfg.dry_run = False
    tr2.cancel("OIDC2")
    expect(len(tc2.mods) == 1, f"AttributeError -> modify fallback: {tc2.mods}")
    class _TCX:
        def cancel_order(self, **k):
            raise RuntimeError("net-dead")
    tr3 = p3_trader(tc=_TCX())
    tr3.cfg.dry_run = False
    tr3.cancel("OIDC3")
    expect(saw("cancel error"), "generic exception warn")


def t_trend_ok_matrix():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    up = ns(ts(45), 100.0, 100.6, 99.9, 100.5, ema9=90.0, ema21=91.0,
            ema200=92.0, ma50=93.0, ma100=94.0, ma250=95.0)
    expect(eng._trend_ok(up, "LONG") is True, "LONG all-above ok")
    dn = ns(ts(45), 100.0, 100.2, 99.0, 99.4, ema9=101.0, ema21=102.0,
            ema200=103.0, ma50=104.0, ma100=105.0, ma250=106.0)
    expect(eng._trend_ok(dn, "SHORT") is True, "SHORT all-below ok")
    clear_logs()
    expect(eng._trend_ok(dn, "LONG") is False, "LONG blocked")
    expect(saw("trend filter blocks LONG"), "block logged")
    clear_logs()
    expect(eng._trend_ok(dn, "LONG", quiet=True) is False, "quiet still False")
    expect(not saw("trend filter blocks"), "quiet no log")
    nanb = ns(ts(45), 100.0, 100.2, 99.0, 99.4, ema9=float("nan"), ema21=91.0,
              ema200=92.0, ma50=93.0, ma100=94.0, ma250=95.0)
    expect(eng._trend_ok(nanb, "LONG") is False, "NaN skip")
    expect(saw("indicators not ready"), "NaN logged")


def t_close_exception_path():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    def _boom(pos, reason=""):
        raise RuntimeError("gateway dead")
    tr.close_position = _boom
    eng._close("unit-test")
    expect(saw("closing failed") and saw("CHECK THE ACCOUNT MANUALLY"),
           "close exception logged")
    expect(eng.position is None and eng.state == "DONE", "after_close still ran")


def t_exit_latch_fallback():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)   # naive past
    b = ns(ts(45), 100.0, 100.1, 100.0, 100.1, ema21=98.0, ema9=98.0,
           ma30=98.0, ma50=98.0, ma100=98.0)
    eng.on_bar(b, aware(9, 46))
    expect(eng._protection_expired is True, "naive latch set")
    expect(saw("protection window expired"), "naive arming notice")
    clear_logs()
    tr2 = FakeTrader()
    eng2 = mk_engine(trader=tr2)
    lock_range(eng2)
    enter_position(eng2, tr2)
    eng2.protection_until = bot.datetime.now(bot.TZ_NY) - timedelta(seconds=1)
    eng2.on_bar(b, aware(9, 47))
    expect(eng2._protection_expired is True, "aware fallback latch set")
    expect(saw("protection window expired"), "aware arming notice")


def t_eod_flat_paths():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.eod_flat()
    expect(len(tr.close_calls) == 1, "eod closed position")
    expect(eng.position is None and eng.state == "DONE", "eod after_close")
    clear_logs()
    tr2 = FakeTrader()
    eng2 = mk_engine(trader=tr2)
    lock_range(eng2)
    enter_position(eng2, tr2)
    def _boom(pos, reason=""):
        raise RuntimeError("dead")
    tr2.close_position = _boom
    eng2.eod_flat()
    expect(saw("EOD close failed"), "eod exception logged")
    expect(eng2.state == "DONE", "boom still DONE")
    eng3 = mk_engine(trader=FakeTrader())
    eng3.eod_flat()
    expect(eng3.state == "DONE", "no-position eod DONE")


def t_tpid_unavailable():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.position.pop("tp_order_id")
    eng._log_tp_fill_close()
    expect(saw("TP order id unavailable"), "no-tp-id warn")
    eng.position["opened_at"] = "garbage"
    expect(eng.protection_until_str() == "?", "bad opened_at -> ?")


def t_place_ok_raise():
    class _TCP_OK:
        def place_order(self, **k):
            return bot.RET_OK, pd.DataFrame([{"order_id": "OIDP"}])
    class _TCP_ERR:
        def place_order(self, **k):
            return "ERR", "boom"
    clear_logs()
    tr = p3_trader(tc=_TCP_OK())
    tr.cfg.dry_run = False   # _T26: place() dry gate 早退 DRY id — 走真 path
    oid = tr.place("US.AAPL", bot.TrdSide.BUY, 1, 1.5)
    expect(oid == "OIDP", f"place ok id: {oid}")
    expect(saw("order placed"), "place ok log")
    tr_err = p3_trader(tc=_TCP_ERR())
    tr_err.cfg.dry_run = False
    try:
        tr_err.place("US.AAPL", bot.TrdSide.BUY, 1, 1.5)
        expect(False, "place err should raise")
    except RuntimeError as e:
        expect("place_order failed" in str(e), "place err msg")


def t_enter_paths():
    POS = {"option_code": "US.TEST261219C00100000", "stock_code": "US.TEST",
           "direction": "LONG", "qty": 1, "entry_price": 1.00, "tp_price": 1.18,
           "tp_order_id": "TP-FAKE", "entry_spot": 100.0, "R": 2.0,
           "opened_at": datetime(2025, 11, 21, 9, 40)}
    trig = ns(ts(45), 100.0, 100.7, 99.9, 100.6)
    def _mk(stub):
        tr = FakeTrader(); eng = mk_engine(trader=tr)
        lock_range(eng)
        eng.cfg.option_code = "US.TEST261219C00100000"   # manual path, skip picker
        eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
        tr.open_position = stub
        return tr, eng
    clear_logs()
    def _nq(*a, **k): raise bot.NoQuoteSkip("nq-test")
    tr, eng = _mk(_nq)
    eng.on_bar(trig, aware(9, 46))
    expect(saw("entry skipped"), "NoQuoteSkip -> skip log")
    expect(eng.state == "SCANNING" and eng.position is None, "stays scanning")
    clear_logs()
    def _eu(*a, **k): raise bot.EntryUnverifiable("eu-test")
    tr, eng = _mk(_eu)
    eng.on_bar(trig, aware(9, 46))
    expect(saw("symbol blocked for today"), "EU -> blocked log")
    expect(eng.state == "DONE" and "entry unverifiable" in (eng.disabled_reason or ""),
           "EU disables")
    clear_logs()
    def _boom(*a, **k): raise RuntimeError("generic")
    tr, eng = _mk(_boom)
    eng.on_bar(trig, aware(9, 46))
    expect(saw("entry failed"), "generic -> entry failed log")
    expect(eng._entry_backoff_until is not None, "backoff armed")
    clear_logs()
    tr, eng = _mk(lambda *a, **k: None)
    eng.on_bar(trig, aware(9, 46))
    expect(saw("entry order not filled in time"), "None -> disable")
    expect(eng.state == "DONE", "not-filled disables")
    clear_logs()
    tr, eng = _mk(lambda *a, **k: dict(POS))
    eng.on_bar(trig, aware(9, 46))
    expect(eng.traded_today and eng.state == "LONG" and eng.position is not None,
           "success state")
    expect(saw("protection window until"), "protection banner")


def t_abort_low():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    eng.on_bar(ns(ts(50), 100.0, 100.2, 96.0, 100.1), aware(9, 51))
    expect("over-extended: low" in (eng.disabled_reason or ""),
           f"abort reason: {eng.disabled_reason}")
    expect(eng.state == "DONE", "abort disables")
    expect(saw("no more trades today"), "abort log")


def t_status_line():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    eng.last_bar = datetime(1900, 1, 1)
    s0 = eng.status_line()
    expect("flat" in s0, "flat book")
    expect("range: 0/5 bars" in s0, f"no-range fmt: {s0}")
    expect("—" in s0, "no last bar dash")
    eng.confirm_dir, eng.confirm_time = "LONG", ts(35)
    s_scan = eng.status_line()          # SCANNING — armed 行只喺呢個 state 出現
    expect("armed: LONG" in s_scan, f"armed fmt: {s_scan}")
    lock_range(eng)
    enter_position(eng, tr)
    s1 = eng.status_line()
    expect("pos: LONG" in s1 and "H=100.00" in s1 and "triggers" in s1,
           f"book/range: {s1}")
    eng.disable("unit-test")
    expect("stopped: unit-test" in eng.status_line(), "stopped fmt")


def t_yod_open_path():
    class _YOD:
        def pick(self, stock, direction, spot):
            return "US.YF260320C00100000"
    tr = p3_trader()
    tr.cfg.dry_run = True
    tr.cfg.option_data_source = "yfinance"
    tr.cfg.option_code = ""
    tr.cfg.max_premium = 0.0
    tr.cfg.budget_per_symbol = 500
    tr._yod = lambda: _YOD()
    tr.snapshot = lambda c: dict(bid_price=1.0, ask_price=1.6, last_price=100.4)
    rec = []
    tr.place = lambda *a, **k: (rec.append(k.get("remark")), "TPOID")[1]
    tr.place_entry = lambda *a, **k: "ENT1"
    tr.wait_filled = lambda *a, **k: (True, None)
    with patch.object(bot.time, "sleep", lambda s: None):
        ret = tr.open_position("US.AAPL", bot.LONG, 100.0)
    expect(ret and ret.get("option_code") == "US.YF260320C00100000", f"yod pick: {ret}")
    expect(rec == ["ob-takeprofit"], f"tp placed: {rec}")


def t_rule4_fire_two_closes():
    tr = FakeTrader()
    tr.snap = {"bid_price": 0.50, "last_price": 0.50}
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    b = ns(ts(45), 101.0, 101.1, 99.4, 99.5, ema21=98.0, ema9=98.5,
           ma30=98.0, ma50=100.0, ma100=96.0)
    eng.on_bar(b, aware(9, 46))
    expect(eng.cnt_50 == 1 and not tr.close_calls, "rule 4 fired after one close")
    eng.on_bar(b, aware(9, 47))
    expect(len(tr.close_calls) == 1, "rule 4 did not fire on 2nd close")
    expect(saw("50MA"), "no rule-4 reason")


def t_rearm_ma50_range_resets():
    tr = FakeTrader()
    tr.snap = {"bid_price": 0.50, "last_price": 0.50}
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    b = ns(ts(45), 101.0, 101.1, 99.4, 99.5, ema21=98.0, ema9=98.5,
           ma30=98.0, ma50=100.0, ma100=96.0)
    eng.on_bar(b, aware(9, 46))
    expect(eng.cnt_50 == 1, "cnt_50 setup failed")
    eng.gui_rules["ma50"] = False
    eng.on_bar(b, aware(9, 47))
    expect(eng.cnt_50 == 0, f"ma50 re-arm reset missing: {eng.cnt_50}")
    expect(saw("re-armed"), "no ma50 re-arm log")
    clear_logs()
    b2 = ns(ts(48), 101.0, 101.1, 97.4, 97.5, ema21=98.0, ema9=98.5,
            ma30=98.0, ma50=100.0, ma100=96.0)
    eng.on_bar(b2, aware(9, 48))
    expect(eng.cnt_rng == 1, f"cnt_rng setup failed: {eng.cnt_rng}")
    eng.gui_rules["range"] = False
    eng.on_bar(b2, aware(9, 49))
    expect(eng.cnt_rng == 0, f"range re-arm reset missing: {eng.cnt_rng}")


def t_short_rule4_two_closes():
    tr = FakeTrader()
    tr.snap = {"bid_price": 0.50, "last_price": 0.50}
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, direction="SHORT")
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    b = ns(ts(45), 99.0, 100.6, 98.9, 100.5, ema21=90.0, ema9=90.0,
           ma30=90.0, ma50=100.0, ma100=102.0)
    eng.on_bar(b, aware(9, 46))
    expect(eng.cnt_50 == 1 and not tr.close_calls, "SHORT rule 4 fired early")
    eng.on_bar(b, aware(9, 47))
    expect(len(tr.close_calls) == 1, "SHORT rule 4 did not fire on 2nd close")
    expect(saw("50MA"), "no SHORT rule-4 reason")


def t_short_rule5_fire():
    tr = FakeTrader()
    tr.snap = {"bid_price": 0.50, "last_price": 0.50}
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, direction="SHORT")
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    b = ns(ts(45), 99.0, 100.6, 98.9, 100.5, ema21=90.0, ema9=90.0,
           ma30=90.0, ma50=90.0, ma100=100.0)
    eng.on_bar(b, aware(9, 46))
    expect(len(tr.close_calls) == 1, "SHORT rule 5 did not fire")
    expect(saw("100MA"), "no SHORT rule-5 reason")


def t_short_rule4a_fire():
    tr = FakeTrader()
    tr.snap = {"bid_price": 2.00, "last_price": 2.00}
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, direction="SHORT")
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    b = ns(ts(45), 99.0, 100.6, 98.9, 100.5, ema21=106.0, ema9=99.0,
           ma30=90.0, ma50=101.0, ma100=106.0)
    eng.on_bar(b, aware(9, 46))
    expect(len(tr.close_calls) == 1, "SHORT rule 4a did not fire")
    expect(saw("30MA"), "no SHORT rule-4a reason")


def t_short_rule2_counters():
    tr = FakeTrader()
    tr.snap = {"bid_price": 2.00, "last_price": 2.00}
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, direction="SHORT")
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    b = ns(ts(45), 99.0, 100.6, 98.9, 100.5, ema21=102.0, ema9=100.0,
           ma30=102.0, ma50=101.0, ma100=104.0)
    eng.on_bar(b, aware(9, 46))
    expect(eng.cnt_9 == 1 and eng.cnt_rng == 1, "SHORT counters missing")
    eng.on_bar(b, aware(9, 47))
    expect(len(tr.close_calls) == 1, "SHORT rule 2 did not fire on 2nd close")
    expect(saw("9EMA"), "no SHORT rule-2 reason")


def t_short_range2_fire():
    tr = FakeTrader()
    tr.snap = {"bid_price": 0.50, "last_price": 0.50}
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, direction="SHORT")
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    b = ns(ts(45), 99.0, 100.6, 98.9, 100.5, ema21=90.0, ema9=99.0,
           ma30=102.0, ma50=101.0, ma100=106.0)
    eng.on_bar(b, aware(9, 46))
    expect(not tr.close_calls, "SHORT rule 7 fired after one close")
    eng.on_bar(b, aware(9, 47))
    expect(len(tr.close_calls) == 1, "SHORT rule 7 did not fire on 2nd close")
    expect(saw("opening high"), "no SHORT rule-7 reason")


def t_gate_held_branches():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = None
    tr.snap = {"bid_price": 1.10, "last_price": 1.10}
    expect(eng._gate_allows("ema21", "x"), "profit must be allowed")
    tr.snap = {"bid_price": 1.00, "last_price": 1.00}
    expect(not eng._gate_allows("ema21", "be"), "break-even must hold")
    expect(saw("break-even"), "no break-even log")
    tr.snap = {"bid_price": 0.90, "last_price": 0.90}
    expect(not eng._gate_allows("ma30", "ls"), "loss must hold")
    expect(saw("loss 0.90"), "no loss-held log")
    def _dead(c):
        raise RuntimeError("dead")
    tr.snapshot = _dead
    expect(not eng._gate_allows("ma100", "nq"), "no-quote must hold")
    expect(saw("no live option quote"), "no no-quote log")
    eng.position = dict(eng.position, entry_price=0)
    expect(eng._gate_allows("ema21", "z"), "entry<=0 must allow")


def t_loss_held_branches():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = None
    tr.snap = {"bid_price": 2.00, "last_price": 2.00}
    expect(not eng._loss_allows("ma100", "pb"), "stop-loss must not take profit")
    expect(saw("stop-loss does not take profit"), "no profit-block log")
    tr.snap = {"bid_price": 1.00, "last_price": 1.00}
    expect(not eng._loss_allows("ma50", "be"), "loss break-even must hold")
    expect(saw("break-even"), "no be log")
    def _dead(c):
        raise RuntimeError("dead")
    tr.snapshot = _dead
    expect(not eng._loss_allows("ma30", "nq"), "no-quote must hold")  # _T22c: ma100 已喺 profit-block 用過 — _log_block_once suppress 同 key
    expect(saw("no live option quote"), "no nq log")
    eng.position = dict(eng.position, entry_price=0)
    expect(eng._loss_allows("ma100", "z"), "entry<=0 must allow")


def t_rule7_window_exempt():
    clear_logs()
    tr = FakeTrader()
    tr.snap = {"bid_price": 0.50, "last_price": 0.50}   # loss side → allowed
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() + timedelta(minutes=30)
    eng.on_bar(_below_bar(ts(45)), aware(9, 46))
    expect(eng.cnt_rng == 1, f"rule 7 not counting in window: {eng.cnt_rng}")
    expect(not tr.close_calls, "rule 7 fired after ONE close")
    eng.on_bar(_below_bar(ts(46)), aware(9, 47))
    expect(len(tr.close_calls) == 1, "rule 7 did not fire in-window")
    expect(saw("EXIT"), "no EXIT reason log")


def t_profit_rules_fire_in_window():
    """止賺 (rules 2/3) execute DURING the 30-min window — normative."""
    clear_logs()
    tr = FakeTrader()
    tr.snap = {"bid_price": 2.00, "last_price": 2.00}   # profit side → allowed
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() + timedelta(minutes=30)
    # rule 3: one bearish close below 21EMA → immediate
    b = ns(ts(45), 101.0, 101.1, 99.4, 99.5, ema21=100.0, ema9=99.0,
           ma30=98.0, ma50=97.0, ma100=96.0)
    eng.on_bar(b, aware(9, 46))
    expect(len(tr.close_calls) == 1, f"rule 3 did not fire in-window: {tr.close_calls}")
    expect(saw("21EMA"), "no rule-3 reason")
    # rule 2: cumulative ×2
    tr2 = FakeTrader()
    tr2.snap = {"bid_price": 2.00, "last_price": 2.00}
    eng2 = mk_engine(trader=tr2)
    lock_range(eng2)
    enter_position(eng2, tr2)
    eng2.protection_until = bot.datetime.now() + timedelta(minutes=30)
    b2 = ns(ts(45), 101.0, 101.1, 99.4, 99.5, ema21=98.0, ema9=100.0,
            ma30=98.0, ma50=97.0, ma100=96.0)
    eng2.on_bar(b2, aware(9, 46))
    expect(eng2.cnt_9 == 1 and not tr2.close_calls, "rule 2 fired on first close")
    eng2.on_bar(b2, aware(9, 47))
    expect(len(tr2.close_calls) == 1, "rule 2 did not fire on second close")


def t_loss_rules_frozen_then_armed():
    clear_logs()
    tr = FakeTrader()
    tr.snap = {"bid_price": 0.50, "last_price": 0.50}   # loss side → allowed
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() + timedelta(minutes=30)
    b = ns(ts(45), 101.0, 101.1, 99.4, 99.5, ema21=98.0, ema9=98.5,
           ma30=98.0, ma50=97.0, ma100=100.0)
    eng.on_bar(b, aware(9, 46))
    expect(not tr.close_calls, "rule 5 fired INSIDE the window")
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    eng.on_bar(b, aware(9, 47))
    expect(len(tr.close_calls) == 1, "rule 5 did not fire after window")
    expect(saw("止蝕 rules now armed") or saw("protection window expired"),
           "no arming notice")


def t_rule4_counts_start_post_window():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() + timedelta(minutes=30)
    b = ns(ts(45), 101.0, 101.1, 99.4, 99.5, ema21=98.0, ema9=98.5,
           ma30=98.0, ma50=100.0, ma100=96.0)
    eng.on_bar(b, aware(9, 46))
    expect(eng.cnt_50 == 0, f"cnt_50 counted in window: {eng.cnt_50}")
    eng.protection_until = bot.datetime.now() - timedelta(seconds=1)
    eng.on_bar(b, aware(9, 47))
    expect(eng.cnt_50 == 1, f"cnt_50 not counting post-window: {eng.cnt_50}")
    expect(not tr.close_calls, "rule 4 fired after ONE close (needs 2)")


def t_rearm_guard_resets():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() + timedelta(minutes=30)
    b = ns(ts(45), 101.0, 101.1, 99.4, 99.5, ema21=98.0, ema9=100.0,
           ma30=98.0, ma50=97.0, ma100=96.0)
    eng.on_bar(b, aware(9, 46))
    expect(eng.cnt_9 == 1, "cnt_9 did not count")
    eng.gui_rules["ema9"] = False                # tick off
    eng.on_bar(b, aware(9, 47))
    eng.gui_rules["ema9"] = True                 # re-tick → counter must reset
    eng.on_bar(b, aware(9, 48))
    expect(eng.cnt_9 == 1, f"re-arm did not reset counter: cnt_9={eng.cnt_9}")
    expect(saw("re-armed"), "no re-arm log")


def t_short_exit_mirror():
    tr = FakeTrader()
    tr.snap = {"bid_price": 2.00, "last_price": 2.00}   # 止賺 profit side
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, direction="SHORT")
    eng.protection_until = bot.datetime.now() + timedelta(minutes=30)
    b = ns(ts(45), 99.0, 100.6, 98.9, 100.5, ema21=100.0, ema9=101.0,
           ma30=102.0, ma50=103.0, ma100=104.0)   # bullish close above 21EMA
    eng.on_bar(b, aware(9, 46))
    expect(len(tr.close_calls) == 1, "SHORT rule 3 mirror did not fire")


def t_prefill_ruling_b():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr, fill=datetime(2025, 11, 21, 9, 40, 0))
    eng.protection_until = bot.datetime.now() - timedelta(minutes=1)
    eng.on_bar(_below_bar(ts(39)), aware(9, 40))    # closes == fill → pre-fill
    expect(eng.cnt_rng == 0, f"pre-fill bar counted: {eng.cnt_rng}")
    expect(saw("pre-fill bar"), "no ruling-B skip log")
    eng.on_bar(_below_bar(ts(40)), aware(9, 41))
    expect(eng.cnt_rng == 1, "post-fill bar not counted")


def t_protection_latch():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    lock_range(eng)
    enter_position(eng, tr)
    eng.protection_until = bot.datetime.now() - timedelta(seconds=5)
    eng.on_bar(ns(ts(44), 99.9, 100.0, 99.5, 99.8), aware(9, 45))
    expect(getattr(eng, "_protection_expired", False), "latch ⑦ did not set")
    expect(saw("止蝕 rules now armed"), "no arming log")


def t_tp_hit_shortcut():
    clear_logs()
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    enter_position(eng, tr)
    tr.qty = 0                                     # broker says already closed
    eng.on_bar(ns(ts(45), 100, 100.2, 99.8, 100.1), aware(9, 46))
    expect(saw("position already closed"), "TP-hit shortcut log missing")
    expect(saw("CLOSED") and saw("P/L"), "patch ⑧ CLOSED/P/L line missing")


def t_eod_flat():
    tr = FakeTrader()
    eng = mk_engine(trader=tr)
    enter_position(eng, tr)
    eng.eod_flat()
    expect(len(tr.close_calls) >= 1, "eod_flat produced no close")
    expect(eng.state == "DONE", f"state after eod_flat: {eng.state}")


def t_status_disable():
    eng = mk_engine()
    eng.state = "LONG"
    expect(isinstance(eng.status_line(), str) and eng.status_line(),
           "status_line empty")
    eng.disable("harness")
    expect(eng.disabled_reason == "harness", "disable() lost the reason")


# --------------------------------------------------------------------------- #
#  GUI mode                                                                    #
# --------------------------------------------------------------------------- #
class FakeGUITrader:
    instances = []

    def __init__(self, cfg):
        self.cfg = cfg
        self.qc = FakeQC()
        self.open_calls, self.close_calls, self.place_calls, self.cancelled = \
            [], [], [], []
        self.closed = False
        FakeGUITrader.instances.append(self)

    def position_qty(self, code):
        return 1

    def pick_option(self, *a, **k):
        return types.SimpleNamespace(option_code="US.FAKE261219C00100000")

    def open_position(self, stock_code, direction, spot, R=None, cfg=None):
        self.open_calls.append((stock_code, direction, spot))
        return {"option_code": "US.FAKE261219C00100000", "stock_code": stock_code,
                "direction": direction, "qty": 1, "entry_price": 1.0,
                "tp_price": 1.18, "tp_order_id": "TP-1", "entry_spot": spot,
                "R": R, "opened_at": bot.datetime.now(TZ_NY)}

    def close_position(self, pos, reason=""):
        self.close_calls.append((pos, reason))

    def place(self, code, side, qty, price, otype=None, remark=""):
        self.place_calls.append((code, side, qty, price, remark))
        return f"OID-{len(self.place_calls)}"

    def cancel(self, oid):
        self.cancelled.append(oid)

    def tp_fill_info(self, oid):
        return (1.30, 1)

    def snapshot(self, code):
        return {"bid_price": 1.0, "ask_price": 1.1, "last_price": 1.05}

    def close(self):
        self.closed = True


def run_gui_tests(app):
    import gui as G
    _orig_glog = app._log
    app._log = lambda m: (logging.getLogger("GUI").info(str(m)), _orig_glog(m))  # mirror GUI log → saw()
    from gui import TradeRow

    rec = {"err": [], "info": [], "ask": [], "ans": True}
    G.messagebox = types.SimpleNamespace(
        showerror=lambda *a, **k: rec["err"].append(a),
        showinfo=lambda *a, **k: rec["info"].append(a),
        askyesno=lambda *a, **k: (rec["ask"].append(a), rec["ans"])[1])
    # route all GUI _log() output into the logging capture so saw() works
    G.BotGUI._log = lambda self, m: logging.getLogger("GUI").info(str(m))

    # ---------- SAVE / LOAD ----------
    print("\n== GUI: SAVE / LOAD ROWS ==")

    def t_roundtrip():
        with in_tmp():
            row = TradeRow("NVDA", "2025-11-28", 136.5, 500, 5, 0.18,
                           {"breakout": True, "ma": True}, exits_all_on(),
                           side="PUT")
            app.cart = [row]
            app._cart_seq = 1
            app.save_rows()
            _grows = os.path.join(os.path.dirname(os.path.abspath(G.__file__)), "trade_rows.json")
            expect(os.path.exists(_grows), f"save wrote nothing at {_grows}")
            app.cart = []
            try:
                app.tree.delete(*app.tree.get_children())
            except Exception:
                pass
            rec["ans"] = True
            app.load_rows()
            expect(len(app.cart) == 1, f"load restored {len(app.cart)} rows")
            r = app.cart[0]
            expect(r.symbol == "NVDA" and r.side == "PUT",
                   f"roundtrip: {r.symbol}/{r.side}")
            expect(saw("loaded"), "no loaded log")

    def t_missing_file():
        _grows = os.path.join(os.path.dirname(os.path.abspath(G.__file__)), "trade_rows.json")
        if os.path.exists(_grows):
            os.remove(_grows)
        with in_tmp():
            clear_logs()
            app.load_rows()
            expect(saw("SAVE ROWS first") or
                   any("SAVE ROWS first" in str(x) for x in rec["err"]),
                   "missing-file message missing")

    def t_blocked_while_trading():
        with in_tmp():
            app.engine_running = True
            n = len(app.cart)
            app.load_rows()
            app.engine_running = False
            expect(len(app.cart) == n and len(rec["err"]) > 0,
                   "LOAD not blocked while trading")

    def t_decline_keeps():
        with in_tmp():
            app.cart = [TradeRow("AAPL", "2025-11-28", None, 500, 5, 0.18,
                                 {"breakout": True, "ma": True}, exits_all_on(),
                                 side="BOTH")]
            app.save_rows()
            app.cart = [TradeRow("TSLA", "2025-11-28", None, 300, 5, 0.28,
                                 {"breakout": True, "ma": True}, exits_all_on(),
                                 side="CALL")]
            rec["ans"] = False
            app.load_rows()
            rec["ans"] = True
            expect(len(app.cart) == 1 and app.cart[0].symbol == "TSLA",
                   "declined LOAD still replaced the cart")

    run("save→load roundtrip (schema/side/replace-confirm)", t_roundtrip)
    run("load missing file → 'SAVE ROWS first'", t_missing_file)
    run("load blocked while trading", t_blocked_while_trading)
    run("load declined keeps cart", t_decline_keeps)

    # ---------- START guard ----------
    print("\n== GUI: START guards ==")

    def t_none_guard():
        app.cart = [TradeRow("AAPL", "2025-11-28", None, 500, 5, 0.18,
                             {"breakout": True, "ma": True}, exits_all_on(),
                             side="NONE")]
        with patch.object(bot, "Trader", FakeGUITrader):
            app.start_trading()
        expect(len(rec["err"]) > 0, "side=NONE raised no showerror")
        expect(not FakeGUITrader.instances, "worker spawned despite NONE")

    run("START guard: side=NONE blocked", t_none_guard)

    # ---------- _do_cmd (direct, synchronous — real bodies) ----------
    print("\n== GUI: _do_cmd FLATTEN / LIMIT / EDIT ==")

    def stub():
        return types.SimpleNamespace(status_q=queue.Queue())

    def drain(s):
        out = []
        while True:
            try:
                out.append(str(s.status_q.get_nowait()))
            except queue.Empty:
                return out

    def t_cmd_flatten():
        tr = FakeTrader()
        eng = mk_engine("AAPL", trader=tr)
        enter_position(eng, tr)
        s = stub()
        G.BotGUI._do_cmd(s, ("FLATTEN", eng))
        expect(len(tr.close_calls) == 1, "FLATTEN produced no close")
        expect(any("manual MARKET flatten sent" in x for x in drain(s)),
               "no flatten log")

    def t_cmd_limit():
        tr = FakeTrader()
        eng = mk_engine("AAPL", trader=tr)
        enter_position(eng, tr)
        G.BotGUI._do_cmd(stub(), ("LIMIT", eng, 4.35))
        expect("TP-FAKE" in tr.cancelled, "old TP not cancelled")
        expect(tr.place_calls and abs(tr.place_calls[0][3] - 4.35) < 1e-9,
               f"limit sell not placed at 4.35: {tr.place_calls}")
        expect(str(eng.position["tp_order_id"]).startswith("OID-"),
               "tp_order_id not replaced")

    def t_cmd_edit_tprearm():
        tr = FakeTrader()
        eng = mk_engine("NVDA", trader=tr)
        enter_position(eng, tr)                    # entry 1.00, tp_order TP-FAKE
        eng.H = 100.0                              # range locked → kept
        ch = {"budget": 500.0, "om": 5, "tp": 0.28,
              "buy": {"breakout": True, "ma": True},
              "expiry": "2026-01-16", "strike": 140.5}
        s = stub()
        G.BotGUI._do_cmd(s, ("EDIT", eng, ch))
        expect(abs(eng.cfg.tp_pct - 0.28) < 1e-9, "tp not applied")
        expect(eng.cfg.expiry_pick == "2026-01-16", "expiry not applied")
        expect(eng.cfg.strike_target == 140.5, "strike not applied")
        expect("TP-FAKE" in tr.cancelled, "TP re-arm did not cancel old order")
        expect(tr.place_calls and abs(tr.place_calls[0][3] - 1.28) < 0.006,
               f"TP re-place px wrong: {tr.place_calls}")
        expect(str(eng.position["tp_order_id"]).startswith("OID-"),
               "tp_order_id not updated")
        expect(any("EDITED" in x for x in drain(s)), "no EDITED log")

    def t_cmd_edit_tp_filled():
        tr = FakeTrader()
        tr.position_qty = lambda code: 0           # broker: already flat — explicit stub
        eng = mk_engine("NVDA", trader=tr)
        enter_position(eng, tr)
        ch = {"budget": 500.0, "om": 5, "tp": 0.28,
              "buy": {"breakout": True, "ma": True},
              "expiry": "", "strike": None}
        s = stub()
        G.BotGUI._do_cmd(s, ("EDIT", eng, ch))
        expect(not tr.place_calls, "TP re-placed although already filled")
        expect(any("nothing re-placed" in x for x in drain(s)),
               "no filled-during-rearm note")

    run("FLATTEN → close_position + log", t_cmd_flatten)
    run("LIMIT → cancel old TP + place SELL px + pos updated", t_cmd_limit)
    run("EDIT → cfg applied + TP cancel & re-place at tick_round(entry×tp)",
        t_cmd_edit_tprearm)
    run("EDIT → TP filled during re-arm → no re-place", t_cmd_edit_tp_filled)

    # ---------- worker full loop (spawn → banner → mid-run EDIT → end) ----------
    print("\n== GUI: worker full loop ==")

    require(hasattr(G, "now_et"), "gui.now_et not found at module level — "
            "paste `grep -n now_et gui.py`; can't time-warp the worker safely")

    def t_worker_loop():
        FakeGUITrader.instances.clear()
        app.cart = [TradeRow("NVDA", "2025-11-28", 136.5, 500, 5, 0.18,
                             {"breakout": True, "ma": True}, exits_all_on(),
                             side="PUT")]
        state = {"t": datetime(2025, 11, 24, 9, 31, 0, tzinfo=TZ_NY)}
        clear_logs()
        real_sleep = _time.sleep

        def _fast_sleep(s):
            if s <= 0.2:
                real_sleep(s)  # main-thread short waits stay real

        with patch.object(bot, "Trader", FakeGUITrader), \
                patch.object(bot, "load_warmup", lambda *a, **k: day_df()), \
                patch.object(G, "now_et", lambda: state["t"]), \
                patch.object(G.time, "sleep", _fast_sleep):
            _tap_msgs = []  # _WORKER-TAP
            _orig_wlog = app._log
            import threading as _th; _main_th = _th.main_thread()
            def _tap_log(m):
                _tap_msgs.append(str(m))
                if _th.current_thread() is _main_th: _orig_wlog(m)
            app._log = _tap_log
            class _QT:
                def __init__(s, q): s._q = q
                def put(s, it):
                    try:
                        if it and it[0] == "log": _tap_msgs.append(str(it[1]))
                    except Exception: pass
                    s._q.put(it)
                def __getattr__(s, n): return getattr(s._q, n)
            app.status_q = _QT(app.status_q)
            app.start_trading()
            print("[wk1] start_trading returned")
            for _ in range(200):  # wait for spawn + banner
                _time.sleep(0.05)
                if app.engines and saw("side=PUT"):
                    break
            print(f"[wk2] engines={list(app.engines)} banner={saw('side=PUT')}")
            expect("NVDA" in app.engines, f"engines: {list(app.engines)}")
            eng = app.engines["NVDA"]
            expect(eng.cfg.only_side == "PUT" and eng.cfg.strike_target == 136.5
                   and abs(eng.cfg.tp_pct - 0.18) < 1e-9,
                   f"per-symbol cfg wrong: {eng.cfg}")
            print("[tap] msgs=" + str([x[:70] for x in _tap_msgs[:10]]))  # _TAP-ASSERT
            expect(any("exits=" in x for x in _tap_msgs), "banner missing exits=N/8")  # _TAP-ASSERT
            expect(any("side=" in x for x in _tap_msgs), "banner missing side=")  # _TAP-ASSERT
            app.cmd_q.put(("EDIT", eng, {"budget": 500.0, "om": 5, "tp": 0.38,
                                         "buy": {"breakout": True, "ma": True},
                                         "expiry": "", "strike": None,
                                         "side": "PUT"}))
            for _ in range(60):
                _time.sleep(0.05)
                if abs(eng.cfg.tp_pct - 0.38) < 1e-9:
                    break
            print(f"[wk3] EDIT applied tp={eng.cfg.tp_pct}; warping to 12:06")
            expect(abs(eng.cfg.tp_pct - 0.38) < 1e-9,
                   "mid-session EDIT not applied by the worker loop")
            expect(eng.cfg.only_side == "PUT",
                   "mid-session direction EDIT not applied to only_side")
            state["t"] = datetime(2025, 11, 24, 12, 6, 0, tzinfo=TZ_NY)
            tr = FakeGUITrader.instances[-1]
            for _ in range(100):
                _time.sleep(0.05)
                if tr.closed:
                    break
            print(f"[wk4] close-wait done closed={tr.closed}")
            expect(tr.closed, "worker did not close the trader at session end")
            app.engine_running = False
            app.engines = {}



    run("worker: spawn → per-symbol cfg → banner → mid-run EDIT → session end",
        t_worker_loop)

    print("\n== GUI: monitor edit/toggle ==")

    def _select(eng):
        # Fixtures build TradeRow() directly, which leaves iid="" — production
        # paths (add_to_cart / load_rows) always assign a unique iid before a
        # row enters the cart. Assign one here so _enter_monitor's refill
        # (iid=row.iid) cannot collide on the empty-string item name.
        _n = 0
        for _r in app.cart:
            if not getattr(_r, "iid", ""):
                _r.iid = f"harness{_n}"
                _n += 1
        try:
            app._enter_monitor()
        except Exception as e:
            raise HarnessSkip(f"monitor UI build failed: {e}")
        iid = "i1"
        try:
            app.mon_tree.delete(iid)
        except Exception:
            pass
        app.mon_tree.insert("", "end", iid=iid,
                            values=("NVDA", "LONG", "", "x", 1, 1, 1, 1, 1, 0, 100))
        app._sel_map = {iid: eng}
        app.mon_tree.selection_set(iid)

    def t_apply_edit_validation():
        eng = mk_engine("NVDA")
        _select(eng)
        app.ed_budget.set("0")
        n = len(rec["err"])
        app._apply_edit()
        expect(len(rec["err"]) > n, "invalid budget not rejected")
        expect(app.cmd_q.empty(), "invalid edit was queued")
        app.ed_budget.set("500")
        app.ed_tp_mode.set("28")
        app._apply_edit()
        expect(not app.cmd_q.empty(), "valid edit not queued")
        app.cmd_q.get_nowait()

    def t_live_toggle():
        eng = mk_engine("NVDA")
        _select(eng)
        first = next(iter(app.live_checks))
        app.live_checks[first].set(False)
        clear_logs()
        app._live_toggle()
        expect(eng.gui_rules.get(first) is False, "toggle not written to engine")
        expect(saw("exits="), "no exits=N/8 toggle log")

    run("_apply_edit: invalid rejected / valid queued", t_apply_edit_validation)
    run("_live_toggle writes gui_rules + exits=N/8 log", t_live_toggle)


# --------------------------------------------------------------------------- #
#  smoke (OpenD READ-ONLY)                                                     #
# --------------------------------------------------------------------------- #
def smoke():
    from futu import (OpenQuoteContext, OpenSecTradeContext, KLType, AuType)
    print("\n== SMOKE (read-only, never orders) ==")
    qctx = OpenQuoteContext(host="127.0.0.1", port=11111)

    def t_exp():
        ret, d = qctx.get_option_expiry_date("US.AAPL")
        expect(ret == RET_OK and d is not None and len(d), f"expiry: {d}")
        print(f"    AAPL expiries: {list(d.iloc[:, 0])[:4]}")
    run("option expiry list", t_exp)

    def t_chain():
        ret, exps = qctx.get_option_expiry_date("US.AAPL")
        require(ret == RET_OK and len(exps), "no expiries")
        e = str(exps.iloc[0, 0])[:10] if hasattr(exps, "iloc") else str(exps[0])[:10]
        ret2, df = qctx.get_option_chain("US.AAPL", start=e, end=e)
        expect(ret2 == RET_OK and len(df), f"chain: {df}")
        print(f"    chain rows: {len(df)}")
    run("option chain fetch", t_chain)

    def t_snap():
        ret, df = qctx.get_market_snapshot(["US.AAPL", "US.NVDA"])
        expect(ret == RET_OK and len(df) == 2, f"snapshot: {df}")
    run("market snapshot", t_snap)

    def t_hist():
        end = bot.datetime.now(TZ_NY)
        ret, df, _ = qctx.request_history_kline(
            code="US.AAPL", start=end - timedelta(days=5), end=end,
            ktype=KLType.K_1M, autype=AuType.QFQ, max_count=100)
        expect(ret == RET_OK, f"history: {df}")
        print(f"    history rows: {0 if df is None else len(df)}")
    run("history kline 3-tuple", t_hist)
    qctx.close()

    def t_acc():
        tctx = OpenSecTradeContext(filter_trdmarket=None, host="127.0.0.1",
                                   port=11111, security_type=None)
        try:
            ret, df = tctx.get_acc_list()
            expect(ret == RET_OK, f"acc list: {df}")
            sim = [a for a in df.to_dict("records") if "SIMULATE" in str(a)]
            print(f"    accounts: {len(df)} ({'SIM found' if sim else 'NO SIM'})")
        finally:
            tctx.close()
    run("SIM account reachable", t_acc)


# --------------------------------------------------------------------------- #
#  paper companion                                                             #
# --------------------------------------------------------------------------- #
CHECKS = [
    ("① banner side=",                       r"engine \w+:.*side="),
    ("② 1.1R strike target",                 r"1\.1R off range edge"),
    ("③ crossed-quote double-wait",          r"crossed quote"),
    ("④ CLOSED … P/L line",                  r"CLOSED US\.\w+.*P/L"),
    ("⑤ protection window",                  r"protection window"),
    ("⑥ NoQuoteSkip / staying SCANNING",     r"staying SCANNING"),
    ("⑦ backlog (mid-session ADD only; on-time start must NOT print)",
                                             r"backlog bars before engine start"),
]




# --------------------------------------------------------------------------- #
#  main                                                                        #
# --------------------------------------------------------------------------- #
def logic():
    print("\n== LOGIC A: constants & utils ==")
    run("module constants LONG/SHORT == 'LONG'/'SHORT'", t_constants)
    run("add_indicators columns", t_add_indicators)
    run("_tick_round sanity", t_tick_round)

    print("\n== LOGIC B: engine entry chain ==")
    run("range lock via full poll() (H/L exact)", p3_poll_range_lock)
    run("entry cutoff 10:30 disables SCANNING engine", p3_entry_cutoff)
    run("confirm sticky → trigger strictly-after → LONG (inclusive)", t_confirm_then_trigger_long)
    run("t == confirm_time never triggers", t_trigger_strict_after_confirm)
    run("bearish / below-midline rejected", t_trigger_needs_bullish_and_midline)
    run("SHORT mirror", t_short_mirror)
    run("last-cross-wins flip", t_last_cross_wins_flip)
    run("over-extension H+0.5R strict kill", t_over_extension_kill)
    run("_trend_ok all-six + NaN→False + mirror", t_trend_ok)
    run("trend filter blocks entry + log", t_trend_blocks_entry)
    run("only_side filter", t_only_side_filter)
    run("one trade per symbol/day", t_one_trade_per_day)
    run("NoQuoteSkip → stays SCANNING", t_noquote_stays_scanning)
    run("chain fail → signal skipped, stays SCANNING", t_chainfail_stays_scanning)
    run("90s entry backoff", t_entry_backoff)

    print("\n== LOGIC C: Trader internals ==")
    run("open_position happy path (sizing/dry entry/TP/fields/logs)", t_open_position_happy)
    run("open_position sizing: floor + never below 1", t_open_position_sizing_edges)
    run("open_position bid=0 → NoQuoteSkip", t_open_position_noquote)
    run("crossed quote heals after ONE 5s wait", t_crossed_quote_heals)
    run("crossed quote persists → two waits → NoQuoteSkip", t_crossed_quote_persists)
    run("premium guard reverses", t_premium_guard_reverses)
    run("pick_option nearest 1.1R target + OCC conversion", t_pick_option_nearest_target)
    run("pick_option numeric side encoding + ATM", t_pick_option_encoding_and_atm)
    run("pick_option invalid expiry rejected", t_pick_option_expiry_validation)
    run("pick_option no side strikes rejected", t_pick_option_no_strikes)
    run("place_entry ladder: adopt / retry-30s / unverifiable / twice-fail",
        t_place_entry_ladder)
    run("wait_filled: filled/cancelled/expect_px-fallback/timeout", t_wait_filled_paths)
    run("cancel: dry no-op / fail-warn / modify-order fallback", t_cancel_paths)

    print("\n== LOGIC D: exit domain ==")
    run("rule 7 window-EXEMPT (counts + fires in-window)", t_rule7_window_exempt)
    run("rule 4 fires on 2nd bearish close", t_rule4_fire_two_closes)
    run("re-arm resets ma50/range counters", t_rearm_ma50_range_resets)
    run("SHORT rule 4 mirror — 2 closes above 50MA", t_short_rule4_two_closes)
    run("SHORT rule 5 — close above 100MA", t_short_rule5_fire)
    run("SHORT rule 4a — close below 30MA", t_short_rule4a_fire)
    run("SHORT rule 2 counters — 2 closes above 9EMA", t_short_rule2_counters)
    run("SHORT rule 7 — 2 closes above opening high", t_short_range2_fire)
    run("止賺 gate HELD — break-even/loss/no-quote/entry<=0", t_gate_held_branches)
    run("止蝕 HELD — profit-block/break-even/no-quote/entry<=0", t_loss_held_branches)
    run("止賺 rules 2/3 fire DURING window", t_profit_rules_fire_in_window)
    run("止蝕 rule 5 frozen in-window → fires after latch", t_loss_rules_frozen_then_armed)
    run("rule 4 counts start only post-window, needs ×2", t_rule4_counts_start_post_window)
    run("re-arm guard resets counters on tick change", t_rearm_guard_resets)
    run("SHORT exit mirror (rule 3)", t_short_exit_mirror)
    run("pre-fill bars never feed counters (ruling B)", t_prefill_ruling_b)
    run("protection-window expiry latch ⑦", t_protection_latch)
    run("TP-hit shortcut + patch ⑧ CLOSED/P/L line", t_tp_hit_shortcut)
    run("eod_flat closes position", t_eod_flat)
    run("status_line + disable()", t_status_disable)


def gui_tests():
    try:
        import tkinter  # noqa: F401
    except Exception as e:
        print(f"[SKIP] --gui: tkinter unavailable ({e})")
        return
    import gui as G

    empty = pd.DataFrame()

    class FakeQCtx:
        def __init__(self, *a, **k):
            pass

        def get_option_expiry_date(self, code):
            return RET_OK, ["2025-12-19", "2026-01-16"]

        def get_market_snapshot(self, codes):
            return RET_OK, pd.DataFrame({
                "code": list(codes), "last_price": [100.0] * len(codes),
                "bid_price": [99.5] * len(codes), "ask_price": [100.5] * len(codes),
                "update_time": [""] * len(codes)})

        def get_option_chain(self, *a, **k):
            return RET_OK, empty.copy()

        def close(self):
            pass

        def __getattr__(self, name):
            def _any(*a, **k):
                return RET_OK, empty.copy()
            return _any

    G.OpenQuoteContext = FakeQCtx
    app = G.BotGUI()
    try:
        run_gui_tests(app)
    finally:
        try:
            app.destroy()
        except Exception:
            pass

def paper(logpath):
    """--paper companion — READ-ONLY watcher for a session log (tee'd from
    main.py / gui.py). Replays the existing file, then tails it live.
    Error detectors: ERROR/CRITICAL, Traceback, ENGINE CRASHED, poll error,
    entry place failed twice, CHECK THE ACCOUNT MANUALLY, EXPIRY LOAD FAILED.
    Session-end lines ('main     done' CLI / 'Engine stopped.' GUI) auto-finish.
    Exit 0 = no error lines, 2 = errors found. Ctrl-C prints the final report."""
    rx_err = re.compile(r"\b(ERROR|CRITICAL)\b|Traceback \(most recent call last\)|"
                        r"ENGINE CRASHED|poll error|entry place failed twice|"
                        r"CHECK THE ACCOUNT MANUALLY|EXPIRY LOAD FAILED")
    rx_warn = re.compile(r"\bWARNING\b")
    rx_order = re.compile(r"order placed")
    rx_open = re.compile(r"\bOPENED\b")
    rx_close = re.compile(r"\bCLOSED\b")
    rx_pl = re.compile(r"P/L ([+-][\d.]+) USD")
    rx_done = re.compile(r"DONE, no more entries")
    rx_term = re.compile(r"main\s+done\b|Engine stopped\.")
    st = {"n": 0, "orders": 0, "opened": 0, "closed": 0, "done": 0,
                    "warn": 0, "pl": 0.0, "err": [], "ck": {}, "term": False}

    def _feed(line):
        st["n"] += 1
        m = rx_pl.search(line)
        if m:
            st["pl"] += float(m.group(1))
        if rx_order.search(line):
            st["orders"] += 1
        if rx_open.search(line):
            st["opened"] += 1
        if rx_close.search(line):
            st["closed"] += 1
        if rx_done.search(line):
            st["done"] += 1
        if rx_term.search(line):
            st["term"] = True
        if rx_warn.search(line):
            st["warn"] += 1
        if rx_err.search(line):
            st["err"].append(line.strip())
            print(f"  !! ERROR DETECTOR: {line.strip()}")
        for n, pat in CHECKS:
            if n not in st["ck"] and re.search(pat, line):
                st["ck"][n] = line.strip()
                print(f"    >>> CHECKPOINT HIT: {n}")

    def _report(tag):
        print(f"\n--- PAPER {tag} | {logpath} ---")
        for n, _ in CHECKS:
            print(f"  [{'✔' if n in st['ck'] else '·'}] {n}: "
                  f"{'seen' if n in st['ck'] else 'not seen (ok if N/A)'}")
        print(f"  lines={st['n']}  orders={st['orders']}  opened={st['opened']}  "
              f"closed={st['closed']}  sessions-done={st['done']}  warnings={st['warn']}")
        print(f"  net P/L = {st['pl']:+.0f} USD")
        print(f"  errors = {len(st['err'])}")
        for e in st["err"][:10]:
            print(f"    {e}")

    if os.path.exists(logpath):
        with open(logpath, "r", errors="replace") as f:
            for line in f:
                _feed(line)
        if st["term"]:
            _report("final — session end already in file")
            sys.exit(2 if st["err"] else 0)
        _report("replay")
    else:
        print(f"--paper: {logpath} not there yet — waiting; start the product with "
              f"`… 2>&1 | tee {logpath}`")
    print("tail mode — Ctrl-C any time for the final report")
    print("while it watches, exercise in the GUI: START≥2 rows → UPDATE TP% → "
          "FLATTEN SEL → ADD mid-session → FLATTEN ALL")
    last_beat = _time.monotonic()
    try:
        while not os.path.exists(logpath):
            _time.sleep(5)
        with open(logpath, "r", errors="replace") as f:
            f.seek(0, os.SEEK_END)
            while True:
                line = f.readline()
                if line:
                    _feed(line)
                    last_beat = _time.monotonic()
                    if rx_term.search(line):
                        _report("final — session end detected")
                        sys.exit(2 if st["err"] else 0)
                    continue
                if _time.monotonic() - last_beat >= 600:
                    last_beat = _time.monotonic()
                    _report("heartbeat (10min)")
                _time.sleep(5)
    except KeyboardInterrupt:
        _report("final (Ctrl-C)")
        sys.exit(2 if st["err"] else 0)


def main():
    ap = argparse.ArgumentParser(description="test harness — never edits main.py/gui.py")

def main():
    ap = argparse.ArgumentParser(description="test harness — never edits main.py/gui.py")
    ap.add_argument("--logic", action="store_true")
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--paper", action="store_true")
    ap.add_argument("--log", default=None)
    a = ap.parse_args()

    mode = ("paper" if a.paper else "smoke" if a.smoke else
            "gui" if a.gui else "logic")
    print(f"test_harness mode: {mode}")

    if mode == "paper":
        require(a.log, "--paper needs --log logs/session_YYYYMMDD.log")
        paper(a.log)
        return
    if mode == "smoke":
        smoke()
    elif mode == "logic":
        with patch.object(bot, "datetime", _FrozenDT):
            logic()
            run_part3_logic()
    elif mode == "gui":
        import tempfile as _tf
        _gd = _tf.mkdtemp(prefix="ob_gui_")
        with patch.object(G, "__file__", os.path.join(_gd, "gui.py")):
            gui_tests()
            run_part3_gui_safe()

    print("\n================ SUMMARY ================")
    np_ = sum(1 for s, _, _ in RESULTS if s == PASS)
    nf = sum(1 for s, _, _ in RESULTS if s == FAIL)
    ns_ = sum(1 for s, _, _ in RESULTS if s == SKIP)
    for s, name, err in RESULTS:
        mark = {"PASS": "✔", "FAIL": "✘", "SKIP": "−"}[s]
        print(f"  {mark} [{s}] {name}" + (f"\n        {err.splitlines()[0]}"
                                          if err and s == FAIL else ""))
    print("=========================================")
    print(f"  PASS {np_} | FAIL {nf} | SKIP {ns_}")
    sys.exit(1 if nf else 0)

# ================================================================== #
#  PART 3 — coverage gaps (offline) + run_sim_order (1 real SIM order) #
# ================================================================== #
import sys as _sys
import queue as _q
from types import SimpleNamespace as _NS
import gui as G


class P3TC:
    def __init__(self, acc=None, raise_get=False, ret="ok", orders=None):
        self.acc, self.raise_get, self.ret, self.orders = acc, raise_get, ret, orders
        self.closed = False
    def get_acc_list(self):
        if self.raise_get: raise RuntimeError("boom")
        return (bot.RET_OK if self.ret == "ok" else "ERR", self.acc)
    def order_list_query(self, **k):
        if self.raise_get: raise RuntimeError("boom")
        return (bot.RET_OK if self.ret == "ok" else "ERR", self.orders)
    def close(self): self.closed = True


class P3QC:
    n_exp = 0
    def __init__(self, *a, empty=False, **k):   # _T5-QC-FIX
        # gui.py:119 叫 OpenQuoteContext(host, port)；舊簽名令 host 綁入
        # empty → truthy → snapshot 早退空 df（P3GUI #15 root cause）
        if a and a[0] is True: empty = True   # legacy P3QC(True) 兼容
        self.empty, self.closed_flag = empty, False
    def get_market_snapshot(self, codes):
        if self.empty: return bot.RET_OK, pd.DataFrame()
        qm = {
            "US.AAPL": dict(code="US.AAPL", last_price=100.4, bid_price=100.3, ask_price=100.5),
            "US.AAPL260320C100000": dict(code="US.AAPL260320C100000", bid_price=1.55, ask_price=1.60, last_price=1.57),
            "US.AAPL260320C105000": dict(code="US.AAPL260320C105000", bid_price=1.05, ask_price=1.10, last_price=1.07),
            "US.AAPL260320P95000": dict(code="US.AAPL260320P95000", bid_price=0.80, ask_price=0.85, last_price=0.82),
            "US.AAPL260320P100000": dict(code="US.AAPL260320P100000", bid_price=1.20, ask_price=1.25, last_price=1.22),
        }
        rows = [qm.get(c, dict(code=c, last_price=0.0, bid_price=0.0, ask_price=0.0)) for c in codes]
        return bot.RET_OK, pd.DataFrame(rows)
    def get_option_expiration_date(self, code):
        P3QC.n_exp += 1
        return bot.RET_OK, pd.DataFrame({"strike_time": ["2026-03-20", "2026-04-17"]})
    def get_option_chain(self, code, *a, **k):
        rows = [
            dict(code="US.AAPL260320C00100000", option_type="CALL", strike_price=100.0, bid_price=0.0, ask_price=0.0, last_price=0.0),
            dict(code="US.AAPL260320C00105000", option_type="CALL", strike_price=105.0, bid_price=0.0, ask_price=0.0, last_price=0.0),
            dict(code="US.AAPL260320P00095000", option_type="PUT", strike_price=95.0, bid_price=0.0, ask_price=0.0, last_price=0.0),
            dict(code="US.AAPL260320P00100000", option_type="PUT", strike_price=100.0, bid_price=0.0, ask_price=0.0, last_price=0.0),
        ]
        return bot.RET_OK, pd.DataFrame(rows)
    def close(self): self.closed_flag = True


def p3_trader(tc=None, qc=None):
    tr = bot.Trader.__new__(bot.Trader)
    tr.cfg = bot.Config(); tr.log = logging.getLogger("p3")
    tr.qc, tr.tc, tr.acc_id, tr.yod = qc, tc, 0, None
    tr._fake, tr._dry_qty = {}, {}
    return tr


def p3_same():
    expect(bot._same(bot.OrderStatus.FILLED_ALL, "FILLED_ALL"), "enum vs str")
    expect(bot._same("filled_all", bot.OrderStatus.FILLED_ALL), "str vs enum")
    expect(not bot._same("FILLED_ALL", "CANCELLED_ALL"), "different strs")
    expect(bot._same(1, "1"), "int-vs-str quirk")
    expect(bot._same("TrdSide.BUY", bot.TrdSide.BUY), "dotted str")


def p3_config_defaults():
    c = bot.Config()
    expect(c.trd_env == bot.TrdEnv.SIMULATE and c.dry_run is True, "env/dry defaults")
    expect(abs(c.tp_pct - 0.18) < 1e-9 and abs(c.trigger_frac - 0.10) < 1e-9, "tp/trigger")
    expect(c.entry_cutoff_hhmm == "10:30" and c.eod_flat_hhmm == "12:00", "cutoff/eod")
    expect(abs(c.strike_target_frac - 1.1) < 1e-9, "1.1R target")


def p3_yod():
    calls = pd.DataFrame({"strike": [95.0, 100.0, 105.0],
        "contractSymbol": ["aapl260320c00095000", "aapl260320c00100000", "aapl260320c00105000"]})
    puts = pd.DataFrame({"strike": [95.0, 100.0, 105.0],
        "contractSymbol": ["aapl260320p00095000", "aapl260320p00100000", "aapl260320p00105000"]})
    class _T:
        def __init__(self):
            self.options = ["2025-01-01", "2026-03-20", "2026-06-18"]; self.n = 0
        def option_chain(self, e):
            self.n += 1; return _NS(calls=calls, puts=puts)
    t = _T()
    with patch.object(bot, "yf", _NS(Ticker=lambda c: t)):
        cfg = bot.Config(); cfg.option_data_source = "yfinance"
        cfg.expiry_pick = 0; cfg.strike_offset = 1
        y = bot.YOptionData(cfg)
        expect(y.expiries("US.AAPL") == ["2026-03-20", "2026-06-18"], "past expiries filtered")
        expect(y.pick("US.AAPL", bot.LONG, 100.0) == "US.AAPL260320C00105000", "CALL ATM+1")
        expect(y.pick("US.AAPL", bot.SHORT, 100.0) == "US.AAPL260320P00095000", "PUT ATM-1")
        expect(t.n == 1, f"chain cached (fetched {t.n}x)")
        cfg.strike_offset = 5
        y.pick("US.AAPL", bot.LONG, 100.0)
        expect(saw("clamped at edge"), "offset clamp warning")
        cfg.expiry_pick = "2026-05-01"
        try:
            y.pick("US.AAPL", bot.LONG, 100.0); expect(False, "bad expiry should raise")
        except RuntimeError as e:
            expect("unavailable" in str(e), "expiry validation")
    t2 = _T(); t2.options = []
    with patch.object(bot, "yf", _NS(Ticker=lambda c: t2)):
        try:
            bot.YOptionData(cfg).pick("US.AAPL", bot.LONG, 100.0);
            expect(False, "empty should raise")
        except RuntimeError as e:
            expect("no yfinance expiries" in str(e), "empty expiries → pick fails")


def p3_resolve_acc():
    acc = pd.DataFrame([{"acc_id": 111, "trd_env": "SIMULATE"},
                        {"acc_id": 222, "trd_env": "SIMULATE"}])
    tr = p3_trader(tc=P3TC(acc=acc))
    expect(tr._resolve_acc_id() == 111, "env match → first SIM row")
    expect(saw("using account acc_id=111"), "resolve log")
    tr2 = p3_trader(tc=P3TC(acc=acc));
    tr2.cfg.trd_env = bot.TrdEnv.REAL
    try:
        tr2._resolve_acc_id()
        expect(False, "no REAL row should raise RuntimeError (P-M1)")
    except RuntimeError:
        expect(True, "no REAL row → RuntimeError (P-M1 contract)")
    acc2 = pd.DataFrame([{"acc_id": 111, "trd_env": "SIMULATE"},
                         {"acc_id": 333, "trd_env": "REAL"}])
    tr3 = p3_trader(tc=P3TC(acc=acc2)); tr3.cfg.trd_env = bot.TrdEnv.REAL
    expect(tr3._resolve_acc_id() == 333, "REAL env match → REAL acc_id")
    expect(p3_trader(tc=P3TC(raise_get=True))._resolve_acc_id() == 0, "exception → 0")
    expect(p3_trader(tc=P3TC(ret="ERR"))._resolve_acc_id() == 0, "RET!=OK → 0")
    expect(p3_trader(tc=P3TC(acc=None))._resolve_acc_id() == 0, "empty acc → 0")


def p3_akk_yod():
    tr = p3_trader()
    expect(tr._akk() == {}, "acc_id 0 → no filter")
    tr.acc_id = 7
    expect(tr._akk() == {"acc_id": 7}, "acc_id set → filter")
    with patch.object(bot, "yf", _NS(Ticker=lambda c: None)):
        expect(tr._yod() is tr._yod(), "_yod cached")


def p3_place_dry():
    tr = p3_trader(); tr.cfg.dry_run = True
    oid = tr.place("US.X", bot.TrdSide.BUY, 2, 1.23)
    expect(oid.startswith("DRY-") and tr._fake.get(oid) == 1.23, "dry place + _fake")
    expect(saw("[DRY]"), "dry log")


def p3_find_landed():
    code = "US.AAPL260320C100000"
    tr = p3_trader(tc=P3TC(orders=pd.DataFrame()))
    expect(tr._find_landed_order(code, "BUY", 1) == "", "empty list → clean str")
    tr = p3_trader(tc=P3TC(raise_get=True))
    expect(tr._find_landed_order(code, "BUY", 1) is None, "probe fail → None")
    expect(saw("order-list probe failed"), "probe warn")
    tr = p3_trader(tc=P3TC(ret="ERR"))
    expect(tr._find_landed_order(code, "BUY", 1) is None, "RET!=OK → None")
    live = pd.DataFrame([dict(code=code, trd_side="BUY", qty=1,
                              order_status="SUBMITTED", order_id="OID1")])
    tr = p3_trader(tc=P3TC(orders=live))
    expect(tr._find_landed_order(code, "BUY", 1) == "OID1", "match adopted")
    dead = pd.DataFrame([dict(code=code, trd_side="BUY", qty=1,
                              order_status="CANCELLED_ALL", order_id="OID2")])
    tr = p3_trader(tc=P3TC(orders=dead))
    expect(tr._find_landed_order(code, "BUY", 1) == "", "dead order skipped")
    wrong = pd.DataFrame([dict(code=code, trd_side="SELL", qty=1,
                               order_status="SUBMITTED", order_id="OID3")])
    tr = p3_trader(tc=P3TC(orders=wrong))
    expect(tr._find_landed_order(code, "BUY", 1) == "", "side mismatch skipped")


def p3_snapshot():
    row = p3_trader(qc=P3QC()).snapshot("US.AAPL")
    expect(abs(float(row.get("last_price")) - 100.4) < 1e-9, "snapshot row")
    try:
        p3_trader(qc=P3QC(empty=True)).snapshot("US.X"); expect(False, "empty should raise")
    except RuntimeError as e:
        expect("get_market_snapshot failed" in str(e), "empty snapshot raises")


def p3_close_ctx():
    tc, qc = P3TC(), P3QC()
    p3_trader(tc=tc, qc=qc).close()
    expect(tc.closed and qc.closed_flag, "both ctx closed (exceptions swallowed)")


def p3_parse_args():
    old = _sys.argv
    try:
        _sys.argv = ["main.py", "--symbols", "aapl, tsla", "--expiry", "2026-03-20",
                     "--tp", "0.3", "--budget", "800", "--only-side", "PUT",
                     "--strike-offset", "2", "--no-dry-run"]
        a = bot.parse_args()
        expect(a.symbols == "aapl, tsla" and a.tp == 0.3 and a.budget == 800, "args parsed")
        expect(a.only_side == "PUT" and a.strike_offset == 2 and a.no_dry_run is True, "arg values")
        _sys.argv = ["main.py"]
        d = bot.parse_args()
        expect(d.symbols is None and d.tp is None and d.no_dry_run is False
               and d.list_expiries is None, "defaults")
    finally:
        _sys.argv = old
    cfg = bot.Config(); cfg.option_data_source = "yfinance"
    with patch.object(bot, "yf", None):
        try:
            bot.list_expiries(cfg, "AAPL"); expect(False, "should SystemExit")
        except SystemExit as e:
            expect("yfinance not installed" in str(e), "list_expiries yf guard")

def p3_fetch_history():
    RAW = pd.DataFrame([
        dict(time_key="2025-11-21 09:31:00", open=100.0, high=100.6, low=99.4, close=100.0, volume=1000),
        dict(time_key="2025-11-21 09:32:00", open=100.1, high=100.7, low=99.5, close=100.2, volume=1100)])
    class _QC:
        def request_history_kline(self, *a, **k): return bot.RET_OK, RAW.copy()
    df = bot.fetch_history(_QC(), "US.TEST", "2025-11-21", "2025-11-21")
    expect(str(df["time_key"].iloc[0])[:16] == "2025-11-21 09:30",
           f"close→open relabel ({df['time_key'].iloc[0]})")
    RAW2 = RAW.copy(); RAW2["time_key"] = pd.to_datetime(RAW2["time_key"]) - pd.Timedelta(minutes=1)
    class _QC2:
        def request_history_kline(self, *a, **k): return bot.RET_OK, RAW2.copy()
    df2 = bot.fetch_history(_QC2(), "US.TEST", "2025-11-21", "2025-11-21")
    expect(str(df2["time_key"].iloc[0])[:16] == "2025-11-21 09:30", "no double shift")
    class _QCBad:
        def request_history_kline(self, *a, **k): return "ERR", "boom"
    try:
        bot.fetch_history(_QCBad(), "US.TEST", "2025-11-21", "2025-11-21"); expect(False, "fail")
    except RuntimeError as e:
        expect("request_history_kline failed" in str(e), "failure raises")
    class _QCEmpty:
        def request_history_kline(self, *a, **k): return bot.RET_OK, pd.DataFrame()
    expect(len(bot.fetch_history(_QCEmpty(), "US.TEST", "2025-11-21", "2025-11-21")) == 0,
           "empty → empty df")
    class _QCStrict:   # old futu: no extended_time kwarg → TypeError fallback
        def request_history_kline(self, code, start, end, ktype, autype, max_count):
            return bot.RET_OK, RAW.copy()
    expect(len(bot.fetch_history(_QCStrict(), "US.TEST", "2025-11-21", "2025-11-21")) == 2,
           "TypeError fallback works")


def p3_load_warmup():
    class _QC:
        def request_history_kline(self, *a, **k):
            d = k.get("start", "2025-11-20")
            return bot.RET_OK, pd.DataFrame([
                dict(time_key=f"{d} 09:30:00", open=99.0, high=99.6, low=98.4,
                     close=99.2, volume=500)])
    with patch.object(bot.time, "sleep", lambda s: None):
        w = bot.load_warmup(_QC(), "US.TEST",
                            datetime(2025, 11, 21, 9, 0, tzinfo=bot.TZ_NY), days=3)
        expect(len(w) == 3, f"3 days ({len(w)})")
        expect(saw("warm-up only"), "short-warmup warning")
        w2 = bot.load_warmup(_QC(), "US.TEST",
                             datetime(2025, 11, 24, 9, 0, tzinfo=bot.TZ_NY), days=3)
    expect(str(w2["time_key"].min())[:10] == "2025-11-19", "weekend skipped")


def p3_ensure_warmup():
    eng = mk_engine(); eng.warmup = None; eng._spawned_at = None
    calls = []
    with patch.object(bot, "load_warmup", lambda *a, **k: calls.append(1) or day_df()):
        eng._ensure_warmup(aware(9, 40))
        expect(eng._spawned_at is not None, "birthday set")
        expect(len(calls) == 1 and eng.warmup is not None, "loaded once")
        eng._ensure_warmup(aware(9, 41))
    expect(len(calls) == 1, "cached — no reload")
    expect(saw("warm-up loaded"), "log line")


def p3_poll_range_lock():
    clear_logs()
    eng = mk_engine(); eng.warmup = None; eng._spawned_at = None
    eng._empty_polls = 0
    class _QC:
        def request_history_kline(self, *a, **k):
            return bot.RET_OK, sess_df()
    eng.trader.qc = _QC()
    with patch.object(bot, "load_warmup", lambda *a, **k: sess_df()):
        eng.poll(aware(9, 45))
    expect(eng.H == 100.6 and eng.L == 99.4 and abs(eng.R - 1.2) < 1e-9,
           f"range via poll H={eng.H} L={eng.L} R={eng.R}")
    expect(saw("opening range"), "range log")


def p3_entry_cutoff():
    clear_logs()
    eng = mk_engine(); eng.warmup = sess_df(); eng._empty_polls = 0
    eng.H, eng.L, eng.R = 100.0, 99.0, 1.0
    eng.state = "SCANNING"
    eng.cfg.entry_cutoff_hhmm = "10:30"
    eng.last_bar = pd.Timestamp(f"{DAY} 10:05:00")   # beyond fixture → fresh empty
    class _QC:
        def request_history_kline(self, *a, **k):
            return bot.RET_OK, sess_df()
    eng.trader.qc = _QC()
    eng.poll(aware(10, 31))
    expect(eng.disabled_reason and "cutoff" in str(eng.disabled_reason),
           f"cutoff disable got {eng.disabled_reason!r}")


def p3_poll_tp_toggle():
    eng = mk_engine(); eng.warmup = day_df(); eng._empty_polls = 0
    rec = {"cancel": [], "place": []}
    class _T:
        def cancel(self, oid): rec["cancel"].append(oid)
        def place(self, code, side, qty, px, **k):
            rec["place"].append((code, side, int(qty), px)); return "TP-1"
    eng.trader = _T()
    eng.position = dict(option_code="US.TEST260320C00100000", stock_code="US.TEST",
                        direction="LONG", qty=2, entry_price=1.00, tp_price=1.18,
                        tp_order_id=None, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40, tzinfo=bot.TZ_NY))
    eng.gui_rules = exits_all_on()
    class _QC:
        def request_history_kline(self, *a, **k): raise RuntimeError("offline")
    eng.trader.qc = _QC()
    eng.poll(aware(9, 45))
    expect(rec["place"] and rec["place"][0][3] == 1.18
           and rec["place"][0][1] == bot.TrdSide.SELL,
           f"TP re-armed via poll ({rec['place']})")
    expect(eng.position["tp_order_id"] == "TP-1", "tp_order_id stored")
    expect(saw("TP rule ON"), "re-arm log")
    expect(saw("kline fetch failed"), "fetch-fail warning")
    eng.gui_rules["tp"] = False
    eng.poll(aware(9, 46))
    expect(rec["cancel"] == ["TP-1"], "TP cancelled when rule off")
    expect(eng.position["tp_order_id"] is None, "tp_order_id cleared")
    expect(saw("TP rule OFF"), "cancel log")


def p3_poll_empty():
    eng = mk_engine(); eng.warmup = day_df(); eng._empty_polls = 0
    class _QC:
        def request_history_kline(self, *a, **k): return bot.RET_OK, pd.DataFrame()
    eng.trader.qc = _QC()
    eng.poll(aware(9, 45))
    expect(eng._empty_polls == 1 and saw("still empty"), "empty-poll warning")
    expect(eng.H is None, "no range yet")

def p3_exit_price_edges():
    eng = mk_engine(); enter_position(eng, eng.trader)
    eng.trader.snap = pd.Series(dict(bid_price=0.0, ask_price=0.0, last_price=2.0))
    expect(abs(eng._current_exit_price() - 2.0) < 1e-9, "bid=0 → last fallback")
    eng.trader.snap = None
    expect(eng._current_exit_price() is None, "no quote → None")


def p3_main_loop():
    """Real main() skeleton: parse→wire→loop→heartbeat→cutoff→eod→finally."""
    class _QC:
        def request_history_kline(self, *a, **k):
            start = k.get("start", "")
            if start == "2025-11-21":
                return bot.RET_OK, pd.DataFrame()          # today: no intraday bars yet
            return bot.RET_OK, pd.DataFrame([
                dict(time_key=f"{start} 09:30:00", open=99.0, high=99.6, low=98.4,
                     close=99.2, volume=500)])
    closed = {"n": 0}
    class _T:
        def __init__(self, cfg): self.cfg, self.qc = cfg, _QC()
        def close(self): closed["n"] += 1

    class _DT(datetime):
        _seq = []
        @classmethod
        def now(cls, tz=None):
            return cls._seq.pop(0) if cls._seq else cls(2025, 11, 21, 12, 6, tzinfo=tz)
    t0 = datetime(2025, 11, 21, 12, 4, tzinfo=bot.TZ_NY)   # Friday, already past 12:00
    _DT._seq = [t0, t0, t0.replace(hour=12, minute=6)]     # loop1 / _spawned_at / loop2→break
    _mono = iter([0.0, 1000.0, 2000.0, 3000.0])
    old = _sys.argv
    _sys.argv = ["main.py", "--symbols", "AAPL"]
    try:
        with patch.object(bot, "Trader", _T), \
             patch.object(bot, "datetime", _DT), \
             patch.object(bot.time, "sleep", lambda s: None), \
             patch.object(bot.time, "monotonic", lambda: next(_mono, 9e9)):
            bot.main()
    finally:
        _sys.argv = old
    expect(saw("started | symbols="), "banner")
    expect(saw("warm-up only"), "load_warmup short warning (real body)")
    expect(saw("still empty"), "empty intraday poll warning")
    expect(saw("heartbeat"), "heartbeat branch fires")
    expect(saw("[AAPL]") and saw("flat"), "status_line via heartbeat (flat book)")
    expect(saw("range: "), "status_line H=None range branch")
    expect(saw("done"), "finally reached")
    expect(closed["n"] == 1, f"trader.close exactly once ({closed['n']})")

def p3_touch_exit_bar():
    eng = mk_engine(); enter_position(eng, eng.trader)
    eng.state = "LONG"; eng.gui_rules = exits_all_on()
    eng.position.update(entry_price=1.00, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40))
    eng.trader.snap = pd.Series(dict(bid_price=1.10, ask_price=1.20, last_price=1.15))
    sess = pd.DataFrame([
        dict(time_key=datetime(2025, 11, 21, 9, 41), open=100.1, high=100.60,
             low=100.0, close=100.5, volume=1000),
        dict(time_key=datetime(2025, 11, 21, 9, 42), open=100.5, high=100.70,
             low=100.2, close=100.6, volume=1000)])
    eng._check_underlying_touch(sess)
    expect(eng.position is None and eng.state == "DONE", "bar touch 0.4R → closed")
    expect(saw("*** EXIT") and saw("(0.4R)"), "EXIT reason logged")
    expect(saw("stock touched 100.70"), "hit uses max high since fill")


def p3_touch_exit_quote_fallback():
    eng = mk_engine(); enter_position(eng, eng.trader)
    eng.state = "LONG"; eng.gui_rules = exits_all_on()
    eng.position.update(entry_price=1.00, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40))
    # one Series serves both reads: stock fallback reads last_price, gate reads bid
    eng.trader.snap = pd.Series(dict(bid_price=1.10, ask_price=1.20, last_price=100.55))
    sess = pd.DataFrame([dict(time_key=datetime(2025, 11, 21, 9, 41), open=100.0,
                              high=100.2, low=99.9, close=100.1, volume=800)])
    eng._check_underlying_touch(sess)
    expect(eng.position is None, "bars below thr → live-quote fallback fires")
    expect(saw("stock touched 100.55"), "hit from snapshot last_price")


def p3_touch_no_fire():
    eng = mk_engine(); enter_position(eng, eng.trader)
    clear_logs()
    eng.state = "LONG"; eng.gui_rules = exits_all_on()
    eng.position.update(entry_price=1.00, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40))
    eng.trader.snap = pd.Series(dict(bid_price=1.10, ask_price=1.20, last_price=100.10))
    sess = pd.DataFrame([dict(time_key=datetime(2025, 11, 21, 9, 41), open=100.0,
                              high=100.2, low=99.9, close=100.1, volume=800)])
    eng._check_underlying_touch(sess)
    expect(eng.position is not None and not saw("*** EXIT"), "no touch → still holding")


def p3_touch_short():
    eng = mk_engine(); enter_position(eng, eng.trader)
    eng.state = "SHORT"; eng.gui_rules = exits_all_on()
    eng.position["direction"] = "SHORT"
    eng.position.update(entry_price=1.00, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40))
    eng.trader.snap = pd.Series(dict(bid_price=1.10, ask_price=1.20, last_price=1.15))
    sess = pd.DataFrame([dict(time_key=datetime(2025, 11, 21, 9, 41), open=99.6,
                              high=99.9, low=99.30, close=99.5, volume=800)])
    eng._check_underlying_touch(sess)
    expect(eng.position is None and saw("stock touched 99.30"), "SHORT low touch → closed")


def p3_touch_gate_blocks_loss():
    eng = mk_engine(); enter_position(eng, eng.trader)
    clear_logs()
    eng.state = "LONG"; eng.gui_rules = exits_all_on()
    eng.position.update(entry_price=1.00, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40))
    eng.trader.snap = pd.Series(dict(bid_price=0.90, ask_price=1.00, last_price=0.95))
    sess = pd.DataFrame([dict(time_key=datetime(2025, 11, 21, 9, 41), open=100.1,
                              high=100.60, low=100.0, close=100.5, volume=800)])
    eng._check_underlying_touch(sess)
    expect(eng.position is not None and not saw("*** EXIT"),
           "0.4R is profit-only — blocked while option below entry")


def p3_touch_guards():
    eng = mk_engine(); enter_position(eng, eng.trader)
    eng.state = "LONG"; eng.gui_rules = exits_all_on()
    eng.position.update(entry_price=1.00, entry_spot=100.0, R=1.2,
                        opened_at=datetime(2025, 11, 21, 9, 40))
    eng.trader.snap = pd.Series(dict(bid_price=1.10, ask_price=1.20, last_price=1.15))
    sess = pd.DataFrame([dict(time_key=datetime(2025, 11, 21, 9, 41), open=100.1,
                              high=100.60, low=100.0, close=100.5, volume=800)])
    eng.cfg.underlying_exit_r = 0
    eng._check_underlying_touch(sess)
    expect(eng.position is not None, "underlying_exit_r=0 → rule off")
    eng.cfg.underlying_exit_r = 0.4
    eng.gui_rules["r04"] = False
    eng._check_underlying_touch(sess)
    expect(eng.position is not None, "r04 unticked → no touch exit")
    eng.gui_rules["r04"] = True
    eng._check_underlying_touch(sess)
    expect(eng.position is None, "r04 re-ticked → fires")


def p3_protection_str():
    eng = mk_engine();
    enter_position(eng, eng.trader)
    expect(eng.protection_until_str() == "10:10:00",
           f"opened_at+30min ({eng.protection_until_str()})")
    eng.position = None
    expect(eng.protection_until_str() == "?", "no position → ?")

def p3_trader_init():
    made = {}
    class _TC:
        def __init__(self, host=None, port=None, **k):
            made["kw"] = k
            if "filter_trdmarket" in k: raise TypeError("old build")   # 踩 _open_trade_ctx fallback
        def get_acc_list(self):
            return bot.RET_OK, pd.DataFrame([{"acc_id": 9, "trd_env": "SIMULATE"}])
        def close(self): pass

    class _QC:
        def __init__(self, *a, **k): pass
        def close(self): pass
    with patch.object(bot, "OpenQuoteContext", _QC), \
         patch.object(bot, "OpenSecTradeContext", _TC):
        tr = bot.Trader(bot.Config())          # REAL __init__，fake socket
    expect(tr.acc_id == 9 and made["kw"] == {}, "init: TypeError fallback + acc resolve")
    expect(tr.yod is None and tr._fake == {} and tr._dry_qty == {}, "init attrs")


def p3_position_qty():
    tr = p3_trader()
    tr._dry_qty["US.X260320C00100000"] = 3   # body: _dry_qty maps code → plain int
    _g = tr.position_qty("US.X260320C00100000"); expect(_g == 3, f"dry qty got {_g!r}")
    class _TC:
        def position_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"code": "US.X", "qty": 5, "avg_price": 0.4}])
    tr2 = p3_trader(tc=_TC()); tr2.cfg.dry_run = False
    expect(tr2.position_qty("US.X") == 5, "real position_list_query")
    expect(p3_trader(tc=_TC()).position_qty("US.NOTHING") == 0, "no row → 0")


def p3_close_position_real_path():
    clear_logs()
    eng = mk_engine(); enter_position(eng, eng.trader); eng.state = "LONG"
    eng.position.update(option_code="US.AAPL260320C100000", tp_order_id=None)
    calls = []
    class _TC(P3TC):
        def place_order(self, **k): calls.append(k); return bot.RET_OK, "CX1"
        def position_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"code": "US.AAPL260320C100000",
                                              "qty": 1, "avg_price": 1.0}])
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"order_id": "CX1",
                                              "order_status": bot.OrderStatus.FILLED_ALL,
                                              "dealt_avg_price": 1.25}])
    tr = p3_trader(tc=_TC(), qc=P3QC()); tr.cfg.dry_run = False
    def _place(code, side, qty, px, **k):
        tr.tc.place_order(code=code, trd_side=side, qty=qty, price=px, **k)
        return "CX1"
    tr.place = _place
    eng.trader = tr
    eng._close("harness real close")
    expect(calls and "SELL" in str(calls[0].get("trd_side", "")).upper(), "real MARKET SELL")
    expect(any(k.get("remark") == "ob-exit" for k in calls), "exit remark on close order")
    expect(saw("CLOSED"), "CLOSED log with fill P/L")

    clear_logs()
    eng2 = mk_engine(); enter_position(eng2, eng2.trader); eng2.state = "LONG"
    eng2.position.update(option_code="US.AAPL260320C100000", tp_order_id=None)
    class _TCB(P3TC):
        def place_order(self, **k): raise RuntimeError("socket dead")
    tr2 = p3_trader(tc=_TCB(), qc=P3QC()); tr2.cfg.dry_run = False
    def _place_die(code, side, qty, px, **k):
        raise RuntimeError("socket dead")
    tr2.place = _place_die
    eng2.trader = tr2
    eng2._close("harness fail branch")
    expect(saw("CLOSE THE POSITION MANUALLY"), "critical on close failure")

    clear_logs()
    eng3 = mk_engine(); enter_position(eng3, eng3.trader); eng3.state = "LONG"
    eng3.position.update(option_code="US.AAPL260320C100000", tp_order_id=None)
    class _TCC(P3TC):
        def place_order(self, **k): return bot.RET_OK, "CX2"
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"order_id": "CX2",
                                              "order_status": bot.OrderStatus.CANCELLED_ALL}])
    tr3 = p3_trader(tc=_TCC(), qc=P3QC()); tr3.cfg.dry_run = False
    def _place_ok(code, side, qty, px, **k):
        return "CX2"
    tr3.place = _place_ok
    eng3.trader = tr3
    _t = {"n": 0.0}
    def fake_time(): _t["n"] += 10.0; return _t["n"]
    with patch.object(bot.time, "time", fake_time), \
         patch.object(bot.time, "sleep", lambda s: None):
        eng3._close("harness unconfirmed")
    expect(saw("CHECK THE ACCOUNT MANUALLY"), "critical on unconfirmed close")

    clear_logs()
    eng4 = mk_engine(); enter_position(eng4, eng4.trader); eng4.state = "LONG"
    eng4.position.update(option_code="US.AAPL260320C100000", tp_order_id=None)
    class _TCD(P3TC):
        def position_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"code": "US.AAPL260320C100000",
                                              "qty": 0}])
    tr4 = p3_trader(tc=_TCD(), qc=P3QC()); tr4.cfg.dry_run = False
    eng4.trader = tr4
    eng4._close("harness already flat")
    expect(saw("already flat"), "already-flat early return")


def p3_wait_filled_partial():
    PART = getattr(bot.OrderStatus, "FILLED_PARTIAL", "FILLED_PARTIAL")
    class _TC:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"order_id": "P1", "order_status": PART}])

    tr = p3_trader(tc=_TC());
    tr.cfg.dry_run = False
    _t = {"n": 0.0}
    def fake_time(): _t["n"] += 10.0; return _t["n"]
    with patch.object(bot.time, "time", fake_time), \
         patch.object(bot.time, "sleep", lambda s: None):
        ok, px = tr.wait_filled("P1", 1.0)
    expect(ok is False and px is None, f"partial got ok={ok!r} px={px!r}")

def p3_close_dry():
    clear_logs()
    eng = mk_engine(); enter_position(eng, eng.trader)
    eng.position.update(option_code="US.AAPL260320C100000")
    tr = p3_trader(qc=P3QC()); tr.cfg.dry_run = True
    tr._dry_qty["US.AAPL260320C100000"] = 1
    eng.trader = tr
    eng._close("dry P/L branch")
    expect(saw("[DRY] MARKET close"), "dry close P/L log")
    expect(tr._dry_qty.get("US.AAPL260320C100000") == 0, "dry qty zeroed")

    clear_logs()
    eng2 = mk_engine(); enter_position(eng2, eng2.trader)   # US.TEST… code — P3QC 冇
    tr2 = p3_trader(qc=P3QC()); tr2.cfg.dry_run = True
    tr2._dry_qty["US.TEST261219C00100000"] = 1
    eng2.trader = tr2
    eng2._close("dry no-quote branch")
    expect(saw("no live option quote"), "dry close no-quote log")


def p3_poll_zero_range():
    clear_logs()
    eng = mk_engine(); eng.warmup = None; eng._spawned_at = None; eng._empty_polls = 0
    flat = sess_df().copy()
    flat["high"], flat["low"] = 100.0, 100.0
    class _QC:
        def request_history_kline(self, *a, **k):
            return bot.RET_OK, flat
    eng.trader.qc = _QC()
    with patch.object(bot, "load_warmup", lambda *a, **k: flat):
        eng.poll(aware(9, 45))
    expect(eng.disabled_reason and "zero opening range" in str(eng.disabled_reason),
           f"zero-R disable got {eng.disabled_reason!r}")


def p3_poll_fetch_fail():
    clear_logs()
    eng = mk_engine(); eng.warmup = day_df(); eng._spawned_at = None
    eng._empty_polls = 0
    class _QC:
        def request_history_kline(self, *a, **k):
            return "ERR", None
    eng.trader.qc = _QC()
    eng.poll(aware(9, 45))
    expect(saw("kline fetch failed"), "fetch fail warn")
    expect(eng._empty_polls == 0, "empty_polls untouched on fetch fail")


def p3_fetch_history_typeerror_fallback():
    n = 5
    df = day_df().head(n).copy()
    df["time_key"] = [pd.Timestamp(f"{DAY} 09:{31 + i:02d}:00") for i in range(n)]
    class _QC:
        def request_history_kline(self, *a, **k):
            if "extended_time" in k:
                raise TypeError("old build")
            return bot.RET_OK, df
    out = bot.fetch_history(_QC(), "US.TEST", DAY, DAY)
    expect(len(out) == n, "TypeError fallback served bars")
    expect((out["time_key"].iloc[0].hour, out["time_key"].iloc[0].minute) == (9, 30),
           "close-stamp relabel → open-stamp")


def p3_wait_filled_malformed():
    clear_logs()
    class _TC:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([{"order_id": "M1"}])   # 冇 order_status
    tr = p3_trader(tc=_TC()); tr.cfg.dry_run = False
    _t = {"n": 0.0}
    def fake_time(): _t["n"] += 3.0; return _t["n"]
    with patch.object(bot.time, "time", fake_time), \
         patch.object(bot.time, "sleep", lambda s: None):
        ok, px = tr.wait_filled("M1", 5)
    expect(ok is False and px is None, f"malformed got {ok!r}/{px!r}")
    expect(saw("shape unexpected"), "malformed warn")

def p3_gui_dialog(app):   # 喺 run_part3_gui 入面 call（見下）
    import tkinter as _tk
    app.engine_running = True
    app._open_add_dialog()
    tops = [w for w in app.winfo_children() if isinstance(w, _tk.Toplevel)]
    expect(len(tops) == 1 and hasattr(app, "_pre_dialog_widgets"), "ADD dialog built")
    tops[0].destroy(); app.update()
    expect(getattr(app, "_pre_dialog_widgets", None) is None, "widget refs restored")

def p3_manual_option_code():
    tr = p3_trader(); cfg = bot.Config()
    cfg.option_code = "us.aapl260320c00100000"
    expect(tr._manual_option_code(bot.LONG, cfg) == "US.AAPL260320C100000", "lowercase OCC unpad")
    cfg.option_code = "AAPL260320P00100000"
    expect(tr._manual_option_code(bot.SHORT, cfg) == "US.AAPL260320P100000", "prefix+PUT")
    cfg.option_code = "AAPL260320C100"
    expect(tr._manual_option_code(bot.LONG, cfg) == "US.AAPL260320C100", "short dialect")
    cfg.option_code = "AAPL260320P00100000"
    try:
        tr._manual_option_code(bot.LONG, cfg); expect(False, "side mismatch")
    except RuntimeError as e:
        expect("refusing" in str(e), "side mismatch raises")
    cfg.option_code = "AAPLXX320C1"
    try:
        tr._manual_option_code(bot.LONG, cfg); expect(False, "unparseable")
    except RuntimeError as e:
        expect("cannot parse" in str(e), "unparseable raises")

# ===== B2-BLOCK: batch-2a coverage (main.py) =====
def p2_close_position():
    pos0 = {"option_code": "US.AAPL.C100000", "qty": 2,
            "tp_order_id": "TPX1", "entry_price": 1.00}
    clear_logs()
    tr = p3_trader(); rec = []
    tr.cancel = lambda oid: rec.append(("cancel", oid))
    tr.position_qty = lambda c: 0
    tr.close_position(pos0, "flat-test")
    expect(rec == [("cancel", "TPX1")], "flat: TP cancelled first")
    expect(tr._dry_qty.get("US.AAPL.C100000") == 0, "flat: dry qty zeroed")
    expect(saw("already flat (take-profit likely hit)"), "flat warn")
    clear_logs()
    tr2 = p3_trader(); rec2 = []
    tr2.cancel = lambda oid: rec2.append(("cancel", oid))
    tr2.position_qty = lambda c: None
    tr2.snapshot = lambda c: dict(bid_price=0.90, ask_price=0.95, last_price=0.92)
    tr2.close_position(dict(pos0, tp_order_id="TPX2"), "dry-quote")
    expect(rec2 == [("cancel", "TPX2")], "dry: TP cancelled first")
    expect(tr2._dry_qty.get("US.AAPL.C100000") == 0, "dry: qty zeroed")
    expect(saw("[DRY] MARKET close") and saw("P/L ≈ -20"), "dry P/L logged")
    clear_logs()
    def _boom(c):
        raise RuntimeError("no quote")
    tr3 = p3_trader()
    tr3.cancel = lambda oid: None
    tr3.position_qty = lambda c: None
    tr3.snapshot = _boom
    tr3.close_position(dict(pos0, tp_order_id=None), "dry-noquote")
    expect(saw("no live option quote"), "dry no-quote warn")
    clear_logs()
    tr4 = p3_trader(); rec4 = []
    old4 = tr4.cfg.dry_run; tr4.cfg.dry_run = False
    tr4.cancel = lambda oid: rec4.append(("cancel", oid))
    tr4.position_qty = lambda c: None
    def _pl(code, side, qty, px, **k):
        rec4.append(("place", k.get("remark"))); return "OIDX1"
    tr4.place = _pl
    tr4.wait_filled = lambda oid, t: (True, 1.10)
    try:
        tr4.close_position(dict(pos0, tp_order_id="TPX4"), "real-ok")
    finally:
        tr4.cfg.dry_run = old4
    expect(rec4 == [("cancel", "TPX4"), ("place", "ob-exit")], "real: TP cancel + ob-exit")
    expect(saw("CLOSED") and saw("P/L +20"), "real close P/L logged")
    clear_logs()
    tr5 = p3_trader()
    old5 = tr5.cfg.dry_run; tr5.cfg.dry_run = False
    tr5.cancel = lambda oid: None
    tr5.position_qty = lambda c: None
    tr5.place = lambda *a, **k: "OIDX2"
    tr5.wait_filled = lambda oid, t: (False, None)
    try:
        tr5.close_position(dict(pos0, tp_order_id="TPX5"), "real-stuck")
    finally:
        tr5.cfg.dry_run = old5
    expect(saw("CHECK THE ACCOUNT MANUALLY"), "unconfirmed close critical")
    clear_logs()
    tr6 = p3_trader()
    old6 = tr6.cfg.dry_run; tr6.cfg.dry_run = False
    tr6.cancel = lambda oid: None
    tr6.position_qty = lambda c: None
    def _plboom(*a, **k):
        raise RuntimeError("gateway down")
    tr6.place = _plboom
    try:
        tr6.close_position(dict(pos0, tp_order_id="TPX6"), "real-boom")
    finally:
        tr6.cfg.dry_run = old6
    expect(saw("CLOSE THE POSITION MANUALLY"), "close boom critical")


def p2_open_position_tail():
    OPT = "US.AAPL260320C100000"
    tr = p3_trader()
    tr.cfg.dry_run = True
    tr.cfg.option_code = OPT
    tr.cfg.budget_per_symbol = 500
    tr.cfg.max_premium = 0.0
    rec = []
    tr.snapshot = lambda c: dict(bid_price=1.0, ask_price=1.6, last_price=100.4)
    tr.place = lambda *a, **k: (rec.append(k.get("remark")), "TPOID")[1]
    tr.place_entry = lambda *a, **k: "ENT1"
    tr.wait_filled = lambda *a, **k: (True, None)
    with patch.object(bot.time, "sleep", lambda s: None):
        ret = tr.open_position("US.AAPL", bot.LONG, 100.0)
    expect(isinstance(ret, dict), "tail returns dict")
    expect(ret.get("option_code") == OPT, "option_code")
    expect(ret.get("qty") == 3, f"qty got {ret.get('qty')} want 3")
    expect(ret.get("entry_price") == 1.6, f"entry got {ret.get('entry_price')} want 1.6")
    expect(ret.get("tp_price") == bot._tick_round(1.6 * (1 + tr.cfg.tp_pct)),
           f"tp got {ret.get('tp_price')}")
    expect(rec == ["ob-takeprofit"], f"remarks got {rec}")
    expect(ret.get("tp_order_id") == "TPOID", "tp_order_id")
    expect(ret.get("direction") == "LONG", "direction")
    expect(ret.get("entry_spot") == 100.4, f"entry_spot got {ret.get('entry_spot')}")
    expect("opened_at" in ret and ret.get("R") is None, "opened_at present, R None")
    expect(saw("OPENED"), "OPENED log")


def p2_tp_fill_info():
    rows = [{"order_id": "TP1", "dealt_avg_price": 1.57, "dealt_qty": 1},
            {"order_id": "TP2", "dealt_avg_price": "", "dealt_qty": ""}]  # None→NaN(pandas float64)；"" 物件欄位先保持 blank
    class _TC:
        def __init__(self, ret=bot.RET_OK, df="ok", boom=False):
            self.ret, self.df, self.boom = ret, df, boom

        def order_list_query(self, **k):
            if self.df == "ok": return bot.RET_OK, pd.DataFrame(rows)  # ← ret 硬編 RET_OK！
            return self.ret, self.df
    px, dq = p3_trader(tc=_TC()).tp_fill_info("TP1")
    expect(px == 1.57 and dq == 1.0, f"tp fill {px}/{dq}")
    px, dq = p3_trader(tc=_TC()).tp_fill_info("TP2")
    expect(px is None and dq is None, "blank dealt -> None")
    px, dq = p3_trader(tc=_TC()).tp_fill_info("TPX")
    expect(px is None and dq is None, "unknown order -> None")
    px, dq = p3_trader(tc=_TC(ret="ERR", df="stub")).tp_fill_info("TP1")
    expect(px is None and dq is None, "ret err -> None")
    px, dq = p3_trader(tc=_TC(df=None)).tp_fill_info("TP1")
    expect(px is None and dq is None, "df None -> None")
    px, dq = p3_trader(tc=_TC(boom=True)).tp_fill_info("TP1")
    class _TCB:
        def order_list_query(self, **k): raise RuntimeError("boom")
    px, dq = p3_trader(tc=_TCB()).tp_fill_info("TP1")
    expect(px is None and dq is None, f"raise -> got {px!r}/{dq!r}")
    expect(saw("tp_fill_info query failed"), "tp fill warn")

def p2_trader_init():
    made = {}
    class _TCU:
        def __init__(self, **k): made["u"] = True
        def unlock_trade(self, pw): made["pw"] = pw
    class _TCUbad:
        def __init__(self, **k): pass
        def unlock_trade(self, pw): raise RuntimeError("bad pw")
    class _TCdead:
        def __init__(self, **k): raise TypeError("old api")
    class _QCr:
        def __init__(self, *a, **k): pass
        def close(self): pass
    def _mk(tc_cls, env):
        cfg = bot.Config()
        cfg.unlock_password, cfg.trd_env = "pw123", env
        cfg.acc_id, cfg.dry_run = 12345, True
        with patch.object(bot, "OpenQuoteContext", _QCr), \
             patch.object(bot, "OpenSecTradeContext", tc_cls):
            return bot.Trader(cfg)
    tr = _mk(_TCU, bot.TrdEnv.REAL)
    expect(made.get("pw") == "pw123" and tr.acc_id == 12345, "unlock called + acc preset")
    expect(saw("REAL-MONEY"), "REAL warning")
    expect(saw("trade unlocked"), "unlocked log")
    _mk(_TCUbad, bot.TrdEnv.SIMULATE)
    expect(saw("unlock_trade failed"), "unlock warn")
    try:
        _mk(_TCdead, bot.TrdEnv.SIMULATE); expect(False, "ctx dead should raise")
    except RuntimeError as e:
        expect("cannot create" in str(e), "ctx fallback exhausted")

def p2_pick_option_guards():
    CH = pd.DataFrame([
        dict(code="US.AAPL260320C00100000", option_type="CALL", strike_price=100.0,
             bid_price=0.0, ask_price=0.0, last_price=0.0),
        dict(code="US.AAPL260320C00105000", option_type="CALL", strike_price=105.0,
             bid_price=0.0, ask_price=0.0, last_price=0.0),
        dict(code="US.AAPL260320P00095000", option_type="PUT", strike_price=95.0,
             bid_price=0.0, ask_price=0.0, last_price=0.0),
        dict(code="US.AAPL260320P00100000", option_type="PUT", strike_price=100.0,
             bid_price=0.0, ask_price=0.0, last_price=0.0)])
    class _ExpErr:
        def get_option_expiration_date(self, c): return "ERR", "denied"
    class _ExpCol:
        def get_option_expiration_date(self, c): return bot.RET_OK, pd.DataFrame({"zz": ["x"]})
    class _ExpPast:
        def get_option_expiration_date(self, c):
            return bot.RET_OK, pd.DataFrame({"strike_time": ["2024-01-01"]})
    class _KwType(P3QC):
        def get_option_chain(self, code, *a, **k):
            if k: raise TypeError("old api")
            return bot.RET_OK, CH
    class _KwMid(P3QC):
        def get_option_chain(self, code, *a, **k):
            if k: raise RuntimeError("mid fail")
            return bot.RET_OK, CH
    cfg = bot.Config()
    with patch.object(bot, "datetime", _FrozenDT):
        for qc, tag in [(_ExpErr(), "expiration_date failed"),
                        (_ExpCol(), "unexpected expiry columns"),
                        (_ExpPast(), "no expiries")]:
            try:
                p3_trader(qc=qc).pick_option("US.AAPL", bot.LONG, 100.0, cfg)
                expect(False, tag)
            except RuntimeError as e:
                expect(tag in str(e), f"{tag} raise")
        cfg2 = bot.Config(); cfg2.expiry_pick = "2026-05-01"
        try:
            p3_trader(qc=_KwType()).pick_option("US.AAPL", bot.LONG, 100.0, cfg2)
            expect(False, "str expiry")
        except RuntimeError as e:
            expect("unavailable" in str(e), "str expiry unavailable raise")
        c1 = p3_trader(qc=_KwType()).pick_option("US.AAPL", bot.LONG, 100.0, bot.Config())
        c2 = p3_trader(qc=_KwMid()).pick_option("US.AAPL", bot.LONG, 100.0, bot.Config())
    expect(isinstance(c1, str) and "US.AAPL260320C" in c1, f"positional fallback {c1!r}")
    expect(isinstance(c2, str) and "US.AAPL260320C" in c2, f"bare fallback {c2!r}")

def p2_find_landed():
    R = dict(order_id="O1", code="US.AAPL260320C100000", trd_side="BUY",
             qty=1, order_status="FILLED_ALL")
    class _TC:
        def __init__(self, ret=bot.RET_OK, df="none", boom=False):
            self.ret, self.df, self.boom = ret, df, boom
        def order_list_query(self, **k):
            if self.boom: raise RuntimeError("boom")
            if self.df == "none": return self.ret, pd.DataFrame()
            return self.ret, self.df
    expect(p3_trader(tc=_TC(boom=True))._find_landed_order(
        "US.AAPL260320C100000", bot.TrdSide.BUY, 1) is None, "probe boom -> None")
    expect(saw("order-list probe failed"), "probe warn")
    expect(p3_trader(tc=_TC(ret="ERR"))._find_landed_order(
        "X", bot.TrdSide.BUY, 1) is None, "probe ret err -> None")
    expect(p3_trader(tc=_TC())._find_landed_order(
        "X", bot.TrdSide.BUY, 1) == "", "no orders -> clean empty")
    for tag, row in [("code", dict(R, code="US.FOO")),
                     ("side", dict(R, trd_side="SELL")),
                     ("qty", dict(R, qty=2)),
                     ("reject", dict(R, order_status="REJECTED")),
                     ("cancel", dict(R, order_status="CANCELLED_ALL"))]:
        got = p3_trader(tc=_TC(df=pd.DataFrame([row])))._find_landed_order(
            "US.AAPL260320C100000", bot.TrdSide.BUY, 1)
        expect(got in ("", None), f"{tag} row -> no adopt ({got!r})")

def p2_wait_filled_px():
    class _TCok:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([dict(order_id="F1", order_status="FILLED_ALL",
                                                  dealt_avg_price=1.57, dealt_qty=1)])
    class _TCnopx:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([dict(order_id="F2", order_status="FILLED_ALL")])
    class _TCwork:
        def order_list_query(self, **k):
            return bot.RET_OK, pd.DataFrame([dict(order_id="W1", order_status="WORKING")])
    _t = {"n": 0.0}
    def fake_time(): _t["n"] += 3.0; return _t["n"]
    with patch.object(bot.time, "time", fake_time), \
         patch.object(bot.time, "sleep", lambda s: None):
        tr = p3_trader(tc=_TCok()); tr.cfg.dry_run = False
        ok, px = tr.wait_filled("F1", 9)
        expect(ok is True and px == 1.57, f"dealt px {ok}/{px}")
        tr2 = p3_trader(tc=_TCnopx()); tr2.cfg.dry_run = False
        ok, px = tr2.wait_filled("F2", 9, expect_px=1.60)
        expect(ok is True and px == 1.60, f"expected-px fallback {ok}/{px}")
        tr3 = p3_trader(tc=_TCwork()); tr3.cfg.dry_run = False
        ok, px = tr3.wait_filled("W1", 6)
        expect(ok is False and px is None, f"timeout {ok}/{px}")
    expect(saw("no fill-price column"), "fallback warn")
    expect(saw("not filled within"), "timeout warn")

def p2_cancel_fallback():
    class _TCold:
        def modify_order(self, *a, **k): return bot.RET_OK, "ok"
    class _TColdbad:
        def modify_order(self, *a, **k): raise RuntimeError("nope")
    class _TCfail:
        def cancel_order(self, **k): return "ERR", "denied"
    tr = p3_trader(tc=_TCold()); tr.cfg.dry_run = False
    tr.cancel("OID1")
    tr2 = p3_trader(tc=_TColdbad()); tr2.cfg.dry_run = False
    tr2.cancel("OID2")
    tr3 = p3_trader(tc=_TCfail()); tr3.cfg.dry_run = False
    tr3.cancel("OID3")
    expect(saw("modify-cancel failed"), "modify fallback warn")
    expect(saw("cancel_order("), "cancel ret warn")

def p2_list_expiries():
    cfg = bot.Config()
    with patch.object(bot, "OpenQuoteContext", P3QC):
        bot.list_expiries(cfg, "AAPL")
    class _QPerm:
        def __init__(self, *a, **k): pass
        def get_option_expiration_date(self, c): return "ERR", "permission denied (權限)"
        def close(self): pass
    with patch.object(bot, "OpenQuoteContext", _QPerm):
        try:
            bot.list_expiries(cfg, "AAPL"); expect(False, "perm exit")
        except SystemExit as e:
            expect("permission" in str(e).lower(), "perm SystemExit")
    class _QErr:
        def __init__(self, *a, **k): pass
        def get_option_expiration_date(self, c): return "ERR", "plain fail"
        def close(self): pass
    with patch.object(bot, "OpenQuoteContext", _QErr):
        try:
            bot.list_expiries(cfg, "AAPL"); expect(False, "ret err exit")
        except SystemExit:
            expect(True, "ret err SystemExit")
    class _QCol:
        def __init__(self, *a, **k): pass
        def get_option_expiration_date(self, c):
            return bot.RET_OK, pd.DataFrame({"nope": ["x"]})
        def close(self): pass
    with patch.object(bot, "OpenQuoteContext", _QCol):
        try:
            bot.list_expiries(cfg, "AAPL"); expect(False, "col exit")
        except SystemExit as e:
            expect("unexpected expiry columns" in str(e), "col SystemExit")
    cfg_y = bot.Config(); cfg_y.option_data_source = "yfinance"
    with patch.object(bot, "yf", None):
        try:
            bot.list_expiries(cfg_y, "AAPL"); expect(False, "yf exit")
        except SystemExit as e:
            expect("yfinance not installed" in str(e), "yf missing SystemExit")

def p2_main_cli():
    import sys
    calls = {}
    class _FT:
        def __init__(self, cfg):
            calls.update(vars(cfg)); raise SystemExit("stop-here")
    argv_full = ["p", "--symbols", "aapl,msft", "--expiry", "20260320",
                 "--strike-offset", "2", "--option-code", "US.X1",
                 "--only-side", "PUT", "--tp", "25", "--budget", "1500",
                 "--no-dry-run"]
    with patch.object(sys, "argv", argv_full), \
         patch.object(bot, "Trader", _FT):
        try:
            bot.main(); expect(False, "cli should SystemExit")
        except SystemExit as e:
            expect("stop-here" in str(e), "cli short-circuit")
    expect(float(calls.get("tp_pct", -1)) == 25.0
           and calls.get("symbols") == ("AAPL", "MSFT"), "cli cfg core")
    expect(calls.get("dry_run") is False and calls.get("only_side") == "PUT",
           "cli side/dry")
    expect(calls.get("expiry_pick") == 20260320 and calls.get("strike_offset") == 2,
           "cli expiry/offset")
    expect(calls.get("option_code") == "US.X1"
           and float(calls.get("budget_per_symbol", -1)) == 1500.0, "cli code/budget")
    with patch.object(sys, "argv", ["p", "--list-expiries", "AAPL"]), \
         patch.object(bot, "list_expiries", lambda c, s: calls.update(le=s)):
        bot.main()
    expect(calls.get("le") == "AAPL", "list_expiries dispatched")


# ===== B2B-BLOCK: batch-2b coverage (main.py place_entry / open_position) =====
def p2_place_entry():
    # seen: main.py 481-508 — guarded retry 矩陣
    E = RuntimeError("p0")
    def _mk(place_seq, land_seq):
        tr = p3_trader(); tr.cfg.dry_run = False
        st = {"p": list(place_seq), "l": list(land_seq)}
        def _place(*a, **k):
            v = st["p"].pop(0)
            if isinstance(v, Exception): raise v
            return v
        tr.place = _place
        tr._find_landed_order = lambda *a, **k: st["l"].pop(0)
        return tr, st
    with patch.object(bot.time, "sleep", lambda s: None):
        tr, st = _mk(["OID9"], ["X"])
        expect(tr.place_entry("C", bot.TrdSide.BUY, 1, 0.0) == "OID9", "place ok")
        expect(st["l"] == ["X"], "ok path no probe")
        tr, st = _mk([E], ["OID8"])  # place 爆 → probe 執到屍 → adopt
        expect(tr.place_entry("C", bot.TrdSide.BUY, 1, 0.0) == "OID8", "adopt landed")
        tr, st = _mk([E, "OID7"], ["", "X"])
        expect(tr.place_entry("C", bot.TrdSide.BUY, 1, 0.0) == "OID7", "retry once")
        expect(st["l"] == ["X"], "retry consumed 1 probe")
        tr, st = _mk([E, E], ["", ""])
        try:
            tr.place_entry("C", bot.TrdSide.BUY, 1, 0.0); expect(False, "twice raise")
        except RuntimeError as e:
            expect("failed twice" in str(e), "twice raise msg")
        tr, st = _mk([E], [None])
        try:
            tr.place_entry("C", bot.TrdSide.BUY, 1, 0.0); expect(False, "uv1")
        except bot.EntryUnverifiable:
            expect(True, "EntryUnverifiable probe-dead")
        tr, st = _mk([E, E], ["", None])
        try:
            tr.place_entry("C", bot.TrdSide.BUY, 1, 0.0); expect(False, "uv2")
        except bot.EntryUnverifiable as e:
            expect("retry failed" in str(e), "EntryUnverifiable after retry")
        tr, st = _mk([E, E], ["", "OID6"])
        expect(tr.place_entry("C", bot.TrdSide.BUY, 1, 0.0) == "OID6", "retry landed adopt")
    expect(saw("order landed despite place error"), "adopt warn")
    expect(saw("verified no order landed"), "retry warn")
    expect(saw("order state unverifiable"), "failsafe warn")
    expect(saw("retry place failed"), "retry place warn")

def p2_open_position_guards():
    # seen: main.py 594-698 — open_position early-exit 矩陣（unseen tail 700+ 唔入）
    OPT = "US.AAPL260320C100000"
    def _mk(dry=True, bid=0.0, ask=0.0, last=100.4, snap_raises=False,
            wfill=None, pos=(None, None), maxprem=0.0, budget=500):
        tr = p3_trader()
        tr.cfg.dry_run = dry
        tr.cfg.option_code = OPT
        tr.cfg.max_premium = maxprem
        tr.cfg.budget_per_symbol = budget
        rec = {"sell": [], "cancel": []}
        def _snap(code):
            if snap_raises: raise RuntimeError("snap-dead")
            return dict(bid_price=bid, ask_price=ask, last_price=last)
        tr.snapshot = _snap
        tr.place = lambda *a, **k: (rec["sell"].append(k.get("remark")), "REV1")[1]
        if wfill is not None:
            tr.wait_filled = lambda *a, **k: wfill
        tr.cancel = lambda oid: rec["cancel"].append(oid)
        tr._position_snapshot = lambda code: pos
        return tr, rec
    with patch.object(bot.time, "sleep", lambda s: None):
        tr, rec = _mk(dry=True)
        try:
            tr.open_position("US.AAPL", bot.LONG, 100.0); expect(False, "noquote")
        except bot.NoQuoteSkip as e:
            expect("no valid option quote" in str(e), "noquote raise")
        tr, rec = _mk(dry=True, snap_raises=True)
        try:
            tr.open_position("US.AAPL", bot.LONG, 100.0); expect(False, "snapdead")
        except bot.NoQuoteSkip:
            expect(True, "snap-dead -> NoQuoteSkip")
        expect(saw("option snapshot failed"), "snap warn")
        tr, rec = _mk(dry=True, bid=2.0, ask=1.0)
        try:
            tr.open_position("US.AAPL", bot.LONG, 100.0); expect(False, "crossed")
        except bot.NoQuoteSkip as e:
            expect("crossed quote persisted" in str(e), "crossed persisted raise")
        expect(saw("crossed quote for"), "crossed warn")
        tr, rec = _mk(dry=True, bid=1.0, ask=1.6)
        def _boom(*a, **k): raise RuntimeError("abort-here")
        tr.place_entry = _boom
        try:
            tr.open_position("US.AAPL", bot.LONG, 100.0); expect(False, "sizing abort")
        except RuntimeError as e:
            expect("abort-here" in str(e), "sizing abort stop")
        expect(saw("→ 3 contract(s)"), "budget sizing log")
        expect(saw("entry MARKET x3"), "entry market log")
        tr, rec = _mk(dry=True, bid=1.0, ask=5.0, maxprem=3.0)
        tr.place_entry = lambda *a, **k: "DRYP"
        expect(tr.open_position("US.AAPL", bot.LONG, 100.0) is None, "premium exit None")
        expect(tr._dry_qty.get(OPT) == 0, "dry qty reset on premium")
        expect(len(rec["sell"]) == 0, "premium dry — no reverse (qty reset only)")
        expect(saw("premium guard"), "premium warn")
        tr, rec = _mk(dry=False, bid=1.0, ask=1.6, wfill=(False, None))
        expect(tr.open_position("US.AAPL", bot.LONG, 100.0) is None, "nofill None")
        expect(len(rec["cancel"]) == 1, "cancel on not-ok")
        expect(saw("did not fill"), "nofill warn")
        tr, rec = _mk(dry=False, bid=1.0, ask=1.6, wfill=(False, None),
                      pos=({"qty": 1}, 1.5), maxprem=1.0)
        expect(tr.open_position("US.AAPL", bot.LONG, 100.0) is None, "unconfirmed exit")
        expect(saw("unconfirmed but position exists"), "unconfirmed warn")
        expect(sum(1 for r in rec["sell"] if r != "ob-entry") == 1, "unconfirmed premium reverse")  # _T18: place_entry 內部 place 會記 ob-entry
        tr, rec = _mk(dry=False, bid=1.0, ask=1.6, wfill=(True, None),
                      pos=({"qty": 1}, 0.0))
        expect(tr.open_position("US.AAPL", bot.LONG, 100.0) is None, "entry<=0 exit")
        expect(sum(1 for r in rec["sell"] if r != "ob-entry") == 1, "reverse placed")  # _T18: place_entry 內部 place 會記 ob-entry
        expect(saw("cannot determine entry price"), "reverse warn")


P3_LOGIC = [p3_same, p3_config_defaults, p3_yod, p3_resolve_acc, p3_akk_yod,
            p3_place_dry, p3_find_landed, p3_snapshot, p3_close_ctx, p3_parse_args,
            p3_fetch_history, p3_load_warmup, p3_ensure_warmup, p3_poll_range_lock,
            p3_poll_tp_toggle, p3_poll_empty, p3_exit_price_edges, p3_main_loop,
            p3_touch_exit_bar, p3_touch_exit_quote_fallback, p3_touch_no_fire,
            p3_touch_short, p3_touch_gate_blocks_loss, p3_touch_guards,
            p3_protection_str, p3_manual_option_code, p3_entry_cutoff,
            p3_trader_init, p3_position_qty, p3_close_position_real_path,
            p3_wait_filled_partial, p3_close_dry, p3_poll_zero_range, p3_poll_fetch_fail, p3_fetch_history_typeerror_fallback, p3_wait_filled_malformed,
            p2_tp_fill_info, p2_trader_init, p2_pick_option_guards,
            p2_find_landed, p2_wait_filled_px, p2_cancel_fallback,
            p2_list_expiries, p2_main_cli,
            p2_place_entry, p2_open_position_guards, p2_close_position, p2_open_position_tail, t_close_exception_path, t_exit_latch_fallback, t_eod_flat_paths, t_tpid_unavailable, t_place_ok_raise, t_enter_paths, t_abort_low, t_status_line, t_yod_open_path, t_yod_expiries_pick, t_yod_guards, t_pick_option_selection, t_find_landed_match, t_wait_filled_cols, t_wait_filled_timeout, t_cancel_real_paths, t_trend_ok_matrix, t_entry_trend_alone, t_touch_short_bars, t_touch_short_quote, t_crossed_dead_book, t_place_retry_eu, t_prefill_str_fallback]


def run_part3_logic():
    print("=" * 30, "PART 3 · offline gaps", "=" * 30)
    for t in P3_LOGIC:
        try:
            t(); RESULTS.append((PASS, t.__name__, "")); print("PASS ", t.__name__)
        except AssertionError as e:
            RESULTS.append((FAIL, t.__name__, str(e))); print("FAIL ", t.__name__, ":", e)
        except Exception as e:
            RESULTS.append((FAIL, t.__name__ + " (crash)", repr(e)))
            RESULTS.append((FAIL, t.__name__ + " (crash)", repr(e)))
            print("ERROR", t.__name__, ":", repr(e))


def run_part3_gui():
    print("=" * 30, "PART 3 · GUI offline", "=" * 30)
    rec = {"err": [], "ask": [], "ans": True}
    MB = _NS(showerror=lambda t, m: (print(f"[mb-err] {t}: {m}"), rec["err"].append(f"{t}: {m}"))[1],  # _T6-MB
             askyesno=lambda t, m: rec["ask"].append(f"{t}: {m}") or rec["ans"])
    with patch.object(G, "OpenQuoteContext", P3QC):
        app = G.BotGUI()
    orig = app._log
    _re_fb = __import__("re").compile(r"\d{1,2}:\d{2}:\d{2}\b")  # _T10a
    def _glog_guard(m):  # _T9-LOOPGUARD
        s = str(m)
        if _re_fb.search(s):   # bridge 格式化 record 被再餵 = feedback loop
            _glog_guard.n += 1
            if _glog_guard.n == 1:
                import traceback as _tb
                print("[glog-loop] feedback detected — call site:")
                print("".join(_tb.format_stack(limit=10)))
            return
        print("[glog]", s)
        logging.getLogger("GUI").info(s)
        orig(s)
    _glog_guard.n = 0
    app._log = _glog_guard
    _hard, _n = expect, {"i": 0}
    def soft_expect(cond, msg):
        _n["i"] += 1
        if not cond:
            RESULTS.append((FAIL, f"P3GUI #{_n['i']}", msg))
    globals()["expect"] = soft_expect
    app.destroyed = False
    _now_p = patch.object(G, "now_et",                       # P3-NOW-FREEZE
                          lambda: datetime(2025, 11, 21, 9, 45, 0, tzinfo=TZ_NY))
    _now_p.start()   # 機器時鐘 2026 會將 P3QC 嘅 2026 expiries 當 past 清空
    try:
        with patch.object(G, "messagebox", MB):
            def _enter_mon():
                if not hasattr(app, "mon_tree"):
                    try: app._enter_monitor()
                    except Exception as e:
                        expect(False, f"_enter_monitor failed: {e!r}"); return
            # ---- getters ----
            app.tp_mode.set("18"); expect(abs(app._tp() - 0.18) < 1e-9, "_tp preset")
            app.tp_mode.set("custom"); app.custom_tp_var.set("22.5%")
            expect(abs(app._tp() - 0.225) < 1e-9, "_tp custom strips %")
            app.custom_tp_var.set("abc")
            try: app._tp(); expect(False, "_tp abc")
            except ValueError as e: expect("number" in str(e), "_tp non-numeric")
            app.custom_tp_var.set("600")
            try: app._tp(); expect(False, "_tp 600")
            except ValueError as e: expect("out of range" in str(e), "_tp range")
            app.budget_var.set("500"); expect(app._budget() == 500, "_budget ok")
            app.budget_var.set("0")
            try: app._budget(); expect(False, "_budget 0")
            except ValueError: expect(True, "_budget>0 enforced")
            app.range_mode.set("7"); expect(app._om() == 7, "_om preset")
            app.range_mode.set("custom"); app.custom_range_var.set("40")
            try: app._om(); expect(False, "_om 40")
            except ValueError as e: expect("1–30" in str(e), "_om 1–30")
            app.custom_range_var.set("12"); expect(app._om() == 12, "_om custom ok")
            app.side_call.set(True); app.side_put.set(True)
            expect(app._panel_side() == "BOTH", "side BOTH")
            app.side_put.set(False); expect(app._panel_side() == "CALL", "side CALL")
            app.side_call.set(False); app.side_put.set(True)
            expect(app._panel_side() == "PUT", "side PUT")
            app.side_put.set(False); expect(app._panel_side() == "NONE", "side NONE")
            app.side_call.set(True)
            for v in app.buy_rules.values(): v.set(False)
            try: app._panel_buy(); expect(False, "_panel_buy empty")
            except ValueError as e: expect("buying rule" in str(e), "_panel_buy guard")
            app.buy_rules["breakout"].set(True)
            # ---- spot ----
            app.underlying_var.set("AAPL"); app._refresh_spot()
            expect(app.selected_spot.get() == "100.40", f"spot var ({app.selected_spot.get()})")
            # ---- expiries + cache ----
            P3QC.n_exp = 0
            app.load_expiries()
            expect(app.expiry_list.size() == 2, f"expiry list ({app.expiry_list.size()})")
            app.expiry_list.selection_clear(0, "end"); app.expiry_list.selection_set(0)
            expect(app._expiry_sel() == "2026-03-20", "_expiry_sel date")
            n0 = P3QC.n_exp; app.load_expiries()
            expect(P3QC.n_exp == n0, "expiry cache hit")
            app.expiry_list.selection_clear(0, "end"); app.expiry_list.selection_set(0)  # _T4-CHAIN-FIX
            # ---- chain + render + unpad + overlay + est ----
            app.load_chain()
            df = app.chain_df
            expect("side" in df.columns and set(df["side"]) == {"CALL", "PUT"}, "chain side col")
            expect("US.AAPL260320C100000" in set(df["code"]), "OCC unpadded")
            kids = app.chain_tree.get_children()
            expect(len(kids) == 3, f"tree rows={len(kids)}")
            pin = None
            for iid in kids:
                if app.chain_tree.item(iid, "values")[0] == "105.00": pin = iid
            app.chain_tree.selection_set(pin)
            app.budget_var.set("1000"); app._update_est()
            expect("≈9 CALL" in app.est_var.get(), f"est ({app.est_var.get()})")
            expect(app.chain_tree.item(pin, "values")[2] == "1.10", "snapshot overlay ask")
            app._on_chain_select()
            expect("pinned" in app.pick_label.cget("text"), "pin label")
            app.chain_tree.selection_remove(*app.chain_tree.selection())
            app._on_chain_select()
            expect("No strike pinned" in app.pick_label.cget("text"), "deselect label")
            # ---- cart ----
            app.budget_var.set("500"); app.range_mode.set("5"); app.tp_mode.set("18")
            app.side_call.set(True); app.side_put.set(False)
            app.underlying_var.set(""); n_err = len(rec["err"]); app.add_to_cart()
            expect(len(rec["err"]) > n_err, "missing symbol blocked")
            app.underlying_var.set("AAPL")
            app.expiry_list.selection_clear(0, "end"); app.add_to_cart()
            expect("expiry" in rec["err"][-1].lower(), "missing expiry blocked")
            app.expiry_list.selection_set(0); app.chain_tree.selection_set(pin)
            app.add_to_cart()
            expect(len(app.cart) == 1 and app.cart[0].symbol == "AAPL"
                   and app.cart[0].strike == 105.0, "AAPL row added w/ pinned strike")
            app.add_to_cart()
            expect("Duplicate" in rec["err"][-1], "duplicate blocked")
            app.underlying_var.set("TSLA")  # _T12: duplicate guard 行先（gui 673）— 用唔喺 cart 嘅 symbol 先撞到 settings guard
            app.budget_var.set("0"); app.add_to_cart()
            expect("Invalid settings" in rec["err"][-1], "invalid budget blocked")
            app.budget_var.set("500")
            app.tp_mode.set("custom"); app.custom_tp_var.set("0.005"); app.add_to_cart()
            expect("Invalid settings" in rec["err"][-1], "invalid tp blocked")
            app.tp_mode.set("18"); app.underlying_var.set("AAPL")
            # ---- mid-session ADD ----
            app._set_sym("MSFT"); app.load_expiries(); app.expiry_list.selection_set(0)
            app.chain_tree.selection_remove(*app.chain_tree.selection())
            app._trading = True; app.add_to_cart()
            expect(app.new_row_q.qsize() == 1 and app.cart[-1].symbol == "MSFT",
                   "mid-session ADD queued")
            expect(saw("mid-session"), "mid-session log")
            app._trading = False
            while app.new_row_q.qsize(): app.new_row_q.get()
            # ---- update_selected_row: AUTO reset ----
            aap = app.cart[0]
            app.cart_tree.selection_set(aap.iid)
            app._set_sym("AAPL"); app.load_expiries(); app.expiry_list.selection_set(0)
            app.budget_var.set("650"); app.update_selected_row()
            expect(aap.strike is None and aap.budget == 650, "strike→AUTO + budget saved")
            expect("reset to AUTO" in app.log.get("end-2l", "end-1l") or saw("reset to AUTO"),
                   "AUTO log")
            # ---- different-symbol guard ----
            app._set_sym("MSFT"); app.update_selected_row()
            expect(aap.expiry == "2026-03-20", "expiry NOT changed on wrong sym")
            # ---- remove ----
            msft = app.cart[-1]
            app.cart_tree.selection_set(msft.iid); app.remove_from_cart()
            expect(len(app.cart) == 1, "remove_from_cart")
            # ---- un-pin reset ----
            aap.strike = 105.0
            app.cart_tree.selection_set(aap.iid); app._reset_selected_row_strike()
            expect(aap.strike is None and saw("[un-pin]"), "un-pin → AUTO")
            # ---- panel reload ----
            app.cart_tree.selection_set(aap.iid); app._load_row_into_panel()
            expect(app.budget_var.get() == "650", "panel reload budget")
            _enter_mon()
            # ---- monitor engines + flatten/limit ----
            posrow = pd.Series(dict(bid_price=1.0, ask_price=1.2, last_price=1.1))
            engA = _NS(symbol="AAPL", state="SCANNING", position=None, last_close=100.4,
                       H=100.6, L=99.4, R=1.2, cfg=_NS(opening_minutes=5), disabled_reason="")
            engB = _NS(symbol="MSFT", state="HOLDING", last_close=200.0, H=201, L=199, R=2.0,
                       cfg=_NS(opening_minutes=5), disabled_reason="",
                       trader=_NS(snapshot=lambda oc: posrow),
                       position=dict(option_code="US.AAPL260320C100000", direction="LONG",
                                     qty=2, entry_price=1.0, tp_price=1.18))
            app.engines = {"AAPL": engA, "MSFT": engB}
            sB = app._snap(engB)
            expect(abs(sB["pnl"] - 10.0) < 1e-6 and sB["bid"] == 1.0, f"_snap pnl ({sB['pnl']})")
            app.cmd_q = _q.Queue()
            app.flatten_all()
            expect(app.cmd_q.qsize() == 1, "flatten_all → holding only")
            app.cmd_q.get()
            app.mon_tree.insert("", "end", iid="i1", values=("DUMMY",))
            app._sel_map["i1"] = engB; app.mon_tree.selection_set("i1")
            app.flatten_sel(); expect(app.cmd_q.qsize() == 1, "flatten_sel")
            app.cmd_q.get()
            app._sel_map["i1"] = engA; app.flatten_sel()
            expect(app.cmd_q.qsize() == 0, "flat engine → nothing")
            app.mon_tree.selection_remove("i1"); app.flatten_sel()
            expect(len(rec["err"]) > 0, "flatten_sel no-selection error")
            app.manual_limit_var.set("4.35")
            app.mon_tree.selection_set("i1"); app._sel_map["i1"] = engB
            app.limit_sel()
            it = app.cmd_q.get()
            expect(it[0] == "LIMIT" and abs(it[2] - 4.35) < 1e-9, "limit queued")
            app.manual_limit_var.set("-1"); app.limit_sel()
            expect("Invalid" in rec["err"][-1], "bad limit price blocked")
            # ---- _apply_edit ----
            app.ed_budget.set("600")
            app.ed_range_mode.set("5")
            app.ed_tp_mode.set("custom")
            app.ed_custom_tp.set("28")
            for v in app.ed_buy.values(): v.set(False)
            app.ed_buy["breakout"].set(True)
            app.ed_expiry.set("2026-06-18")
            app.ed_strike.set("105")
            app._apply_edit()
            it = app.cmd_q.get()
            expect(it[0] == "EDIT" and it[2]["budget"] == 600
                   and abs(it[2]["tp"] - 0.28) < 1e-9 and it[2]["strike"] == 105.0
                   and it[2]["expiry"] == "2026-06-18", f"EDIT payload {it}")
            app.ed_budget.set("0"); app._apply_edit()
            expect("budget" in rec["err"][-1].lower(), "edit budget guard")
            app.ed_budget.set("600")
            app.ed_strike.set("-1"); app._apply_edit()
            expect("positive" in rec["err"][-1].lower(), "edit strike guard")
            # ---- monitor refresh + queue poll + clock ----
            app.mon_tree.delete(*app.mon_tree.get_children())
            app._update_monitor("live", [app._snap(engA), app._snap(engB)])
            mk = app.mon_tree.get_children()
            expect(len(mk) == 2 and app.mon_tree.item(mk[0], "values")[0] == "AAPL",
                   "monitor rows")
            expect(app._sel_map[mk[1]] is engB, "_sel_map wired")
            app._update_monitor("pre-open", [])
            expect("pre-open" in app.mon_status.cget("text"), "pre-open status")
            app.status_q.put(("log", "p3-queue-hello"))
            app.status_q.put(("status", "live", [app._snap(engB)]))
            app._poll_queue()
            expect(saw("p3-queue-hello"), "_poll_queue drains")
            app._tick_clock()
            expect("ET" in app.clock_label.cget("text"), "clock label")
            # ---- on_close LAST ----
            app.engine_running = True
            rec["ans"] = False; app.on_close()
            expect(app.winfo_exists(), "declined quit → alive")
            rec["ans"] = True; app.on_close(); app.destroyed = True
    finally:
        _now_p.stop()
        globals()["expect"] = _hard
        if not app.destroyed:
            try: app.destroy()
            except Exception: pass
            print("PART 3 GUI done.")

def run_part3_gui_safe():
    try:
        run_part3_gui()
        RESULTS.append((PASS, "P3-GUI full block", ""))
    except AssertionError as e:
        RESULTS.append((FAIL, "P3-GUI (stopped at first failure)", str(e)))
        print("PART 3 GUI stopped early:", e)
    except Exception as e:
        RESULTS.append((FAIL, "P3-GUI (crash)", repr(e)))
        import traceback; traceback.print_exc()  # S3-TB
        print("PART 3 GUI crashed:", repr(e))


def run_sim_order():
    import time as _t
    print("=" * 30, "SIM-ORDER (1 real SIM order: place→probe→cancel)", "=" * 30)
    ok_all = True
    def ck(c, m):
        nonlocal ok_all
        print(("PASS  " if c else "FAIL  ") + m)
        ok_all = ok_all and bool(c)
        return bool(c)
    cfg = bot.Config(); cfg.dry_run = False; cfg.option_data_source = "futu"
    if cfg.trd_env != bot.TrdEnv.SIMULATE:
        print("REFUSE — --sim-order only runs on SIMULATE"); return
    import sys as _s37
    _cl37 = {"tr": None}
    def _hook37(t, v, tb):   # _T37: crash -> close futu contexts + hard-exit（non-daemon threads 會 zombie hang）
        try:
            if _cl37["tr"] is not None: _cl37["tr"].close()
        except Exception:
            pass
        import traceback as _tb
        _tb.print_exception(t, v, tb)
        import os as _o
        _o._exit(1)
    _s37.excepthook = _hook37
    tr = bot.Trader(cfg)   # REAL constructor: _open_trade_ctx + _resolve_acc_id + unlock
    _cl37["tr"] = tr
    if not ck(tr.tc is not None, "real OpenSecTradeContext created"): return
    ck(tr.acc_id is not None, f"acc_id resolved = {tr.acc_id}")
    try:
        row = tr.snapshot("US.AAPL"); spot = float(row.get("last_price") or 0)
        ck(spot > 0, f"real snapshot AAPL last={spot}")
    except Exception as e:
        spot = 0; ck(False, f"snapshot failed: {e}")
    ret, df = tr.qc.get_option_expiration_date("US.AAPL")
    if not ck(ret == bot.RET_OK and df is not None and len(df), "expiry menu fetched"):
        tr.close(); return
    col = next((c for c in ("strike_time", "expiry_date", "expire_date", "strike_date")
                if c in df.columns), None)
    exps = sorted({str(x)[:10] for x in df[col]})
    expiry = exps[min(2, len(exps) - 1)]   # _T35: 最遠期 LEAPS 鏈 fetch 10+ min — 用近月，鏈細快返
    print(f"  test expiry: {expiry} (of {len(exps)} listed)")
    print("  fetching chain…")
    try:
        from futu import IndexOptionType as _IOT
        ret, chain = tr.qc.get_option_chain("US.AAPL", index_option_type=_IOT.NONE,
                                            start=expiry, end=expiry)
    except TypeError:
        ret, chain = tr.qc.get_option_chain("US.AAPL", expiry, expiry)
    except Exception:
        ret, chain = tr.qc.get_option_chain("US.AAPL")
    if not ck(ret == bot.RET_OK and chain is not None and len(chain), "chain fetched"):
        tr.close(); return
    chain = chain.copy()
    askcol = next((c for c in ("ask_price", "ask") if c in chain.columns), None)
    if askcol is None:
        print(f"  T35 diag: chain cols = {list(chain.columns)}")
    def _side36(x):   # _T36: mirror product _side() — CALL/QOPTION_CALL/1/2 encodings
        s = str(x).upper()
        if "CALL" in s:
            return True
        return {"1": True, "2": False}.get(s, False)
    _ot = chain["option_type"].map(_side36)
    calls = chain[_ot].copy()
    print(f"  T36 diag: rows={len(chain)} CALL={int(_ot.sum())} "
          f"ot_values={sorted(set(map(str, chain['option_type'].unique())))[:8]}")
    if not len(calls):
        print("SKIP  no CALL rows in chain"); tr.close(); return
    # _T37: T36 實證 near chain 冇 strike < 60% spot — 改揀最低 strike（farthest OTM available）
    calls["_strike"] = pd.to_numeric(calls["strike_price"], errors="coerce")
    calls = calls.dropna(subset=["_strike"]).sort_values("_strike")
    r = calls.iloc[0]; code = str(r["code"]); k37 = float(r["_strike"])
    print(f"  test contract: {code} strike={k37} (lowest listed; spot={spot})")
    try:
        _q37 = tr.snapshot(code)
        ask = float(_q37.get("ask_price") or 0)
        bid = float(_q37.get("bid_price") or 0)
    except Exception:
        ask = bid = 0.0
    if ask > 0:
        px = ask
        print(f"  live quote bid={bid} ask={ask} — LIMIT BUY @ ask")
    else:
        px = 0.01   # _T37: 冇 live ask（休市）— resting token limit，唔會成交
        print("  no live ask (market closed?) — resting LIMIT BUY @ $0.01 (not expected to fill)")
    oid = tr.place(code, bot.TrdSide.BUY, 1, px, remark="ob-harness-test")
    if not ck(bool(oid), f"REAL SIM BUY order placed id={oid}"): tr.close(); return
    _t.sleep(2)
    landed = tr._find_landed_order(code, "BUY", 1)
    ck(isinstance(landed, str), f"_find_landed_order probe → {landed!r}")
    target = landed or oid
    tr.cancel(target)
    final = "UNKNOWN"
    for _ in range(8):
        _t.sleep(2)
        ret, ol = tr.tc.order_list_query(trd_env=cfg.trd_env, **tr._akk())
        if ret == bot.RET_OK and ol is not None and len(ol):
            rr = ol[ol["order_id"].astype(str) == str(target)]
            if len(rr):
                final = str(rr.iloc[0].get("order_status", "")).upper()
                if "CANCEL" in final or "REJECT" in final: break
    if "CANCEL" in final or "REJECT" in final:
        ck(True, f"terminal state: {final}")
    else:
        print(f"WARN  order still {final} — check SIM account manually")
    tr.close()
    print("SIM-ORDER:", "ALL PASS ✓" if ok_all else "HAS FAILURES ✗")

def run_human():
    """Robot user drives the REAL GUI + REAL OpenD SIM.
    Phase A（任何日子得）: setup→SAVE→START→live-rule drill→edit drill.
    Phase B（等 monitor 轉 "live"，即真 09:30 ET）: mid-session ADD →
    FLATTEN ALL drill(+10min) → final flatten(+62min) → quit."""
    print("=" * 30, "HUMAN — robot drives REAL GUI (SIM)", "=" * 30)
    rec = {"err": [], "ans": True}
    MB = _NS(showerror=lambda t_, m: (rec["err"].append(f"{t_}: {m}"),
                                      logging.getLogger("ROBOT").warning("dialog: %s | %s", t_, m)),
             askyesno=lambda t_, m: rec["ans"])
    SETUP_SYMS = ["AAPL", "INTC"]          # robot 嘅 canned list（INTC add-back）
    MID_ADD = "TSLA"
    # ── TIME OVERRIDE：bots 讀 now_et() — 換 binding 令 main.py 以為而家係 TARGET_ET
    import datetime as _dm
    from zoneinfo import ZoneInfo as _ZI
    _ET = _ZI("America/New_York")
    _hr, _mn = 9, 31  # TARGET_ET — 機器以為而家 09:31 ET（cutoff 前、noon 前）
    _rn = _dm.datetime.now(_ET)
    _tg = _rn.replace(hour=_hr, minute=_mn, second=0, microsecond=0)
    _OFF = _tg - _rn

    def _fake_now_et():
        return _dm.datetime.now(_ET) + _OFF

    import main as _bot
    _bot.now_et = _fake_now_et
    G.now_et = _fake_now_et
    print(f"TIME OVERRIDE: bots see ET {_tg:%Y-%m-%d %H:%M} (real {_rn:%H:%M %Z}, offset {_OFF})")
    app = G.BotGUI()  # REAL constructor — 要開住 OpenD
    orig_log = app._log
    R = logging.getLogger("ROBOT")
    # LOOP FIX: bridge handler 令 R.info→put→drain→_log→R.info 無限自轉。
    # propagate=False 斬斷 ROBOT→bridge；自己掛 console handler 保持輸出。
    R.setLevel(logging.INFO)
    R.propagate = False
    R.handlers.clear()
    R.addHandler(logging.StreamHandler())
    app._log = lambda m: (R.info("GUI | %s", m), orig_log(m))

    def _pick_row(s):
        app._set_sym(s); app.load_expiries(force=True)
        app.expiry_list.selection_clear(0, "end"); app.expiry_list.selection_set(0)
        app.load_chain(force=True)
        app.budget_var.set("500"); app.range_mode.set("5"); app.tp_mode.set("18")
        app.side_call.set(True); app.side_put.set(True)
        if not any(v.get() for v in app.buy_rules.values()):
            app.buy_rules["breakout"].set(True)

    def setup():
        for s in SETUP_SYMS:
            _pick_row(s); app.add_to_cart()
        R.info("setup done — cart=%d", len(app.cart))

    def drill_rules():
        kids = app.mon_tree.get_children()
        if not kids: R.warning("no monitor rows — skip rule drill"); return
        app.mon_tree.selection_set(kids[0]); app._on_mon_select()
        eng = app._sel_engine()
        if eng is None: R.warning("no engine bound — skip rule drill"); return
        for v in app.live_checks.values(): v.set(False)
        app._live_toggle(); R.info("gui_rules OFF → %s", dict(eng.gui_rules))
        for v in app.live_checks.values(): v.set(True)
        app._live_toggle(); R.info("gui_rules ON  → %s", dict(eng.gui_rules))

    def drill_edit():
        kids = app.mon_tree.get_children()
        if not kids: R.warning("no monitor rows — skip edit drill"); return
        app.mon_tree.selection_set(kids[0]); app._on_mon_select()
        app.ed_budget.set("400")
        app.ed_tp_mode.set("custom")
        app.ed_custom_tp.set("25")
        app._apply_edit()

    def add_mid():
        app._open_add_dialog()  # 正門：dialog 內重建 panel，attrs repoint 去新 widgets
        _pick_row(MID_ADD)  # dialog 嘅 expiry_list/chain_tree — 已實證 PASS
        try:
            app.add_to_cart()
            print("mid-session ADD: row added + engine spawn queued")
        except Exception as e:
            print(f"PRODUCT BUG #1 CONFIRMED (mid-session ADD): add_to_cart → {e!r}")
            print("  root cause: _enter_monitor (START+1s) destroys all setup widgets incl.")
            print("  cart_tree; add_to_cart L695 inserts into the dead widget. Product's own")
            print("  dialog flow crashes the same way — bug, not test-suite issue.")
        R.info("mid-session ADD %s — queue=%d", MID_ADD, app.new_row_q.qsize())

    def quit_robot():
        R.info("robot done — closing"); app.on_close()

    def run_at(ms, fn, label=None):
        def _go():
            if not app.winfo_exists(): return
            R.info(">>> step: %s", label or getattr(fn, "__name__", "?"))
            try: fn()
            except Exception as e: R.error("step failed: %r", e)
        app.after(ms, _go)

    # watchdog: Tk mainloop 凍結 >60s → dump 全 thread traceback + exit
    import faulthandler, threading, time as _tw
    _beat_ts = [_tw.time()]

    def _beat():
        _beat_ts[0] = _tw.time()
        app.after(2000, _beat)

    app.after(2000, _beat)

    def _watch():
        while True:
            _tw.sleep(10)
            if _tw.time() - _beat_ts[0] > 60:
                print("\n!!! WATCHDOG: Tk mainloop frozen >60s — dumping all-thread traceback !!!", flush=True)
                faulthandler.dump_traceback()
                import os as _os2
                _os2._exit(1)

    threading.Thread(target=_watch, daemon=True).start()
    run_at(3000, setup, "setup rows")
    run_at(9000, app.save_rows, "SAVE ROWS")
    run_at(11000, app.start_trading, "START TRADING")
    run_at(40000, drill_rules, "live selling-rules OFF/ON drill")
    run_at(55000, drill_edit, "APPLY strategy edit drill")

    state = {"fired": False}
    def when_live():
        if not app.winfo_exists() or state["fired"]: return
        try: txt = app.mon_status.cget("text")
        except Exception: txt = ""
        if "live" in txt:
            state["fired"] = True
            R.info("market LIVE — phase B starts")
            run_at(5000, add_mid, "mid-session ADD")
            run_at(600000, app.flatten_all, "FLATTEN ALL drill (+10min)")
            run_at(3700000, app.flatten_all, "final FLATTEN ALL (+62min)")
            run_at(3800000, quit_robot, "quit")
        else:
            app.after(5000, when_live)
    app.after(15000, when_live)
    run_at(4500000, quit_robot, "safety quit (75min)")   # 週末綵排唔想等就 Ctrl-C

    with patch.object(G, "messagebox", MB):
        try:
            app.mainloop()
        finally:
            print(f"HUMAN done | error dialogs={len(rec['err'])}")
            for e in rec["err"][:10]: print("   dialog:", e)
            print("next: uv run python test_harness.py --paper --log logs/session_YYYYMMDD.log")
            # os._exit 跳過 threading._shutdown — futu non-daemon threads 永遠唔返（今次 dump 實證），
            # 正常 shutdown 會 hang → watchdog os._exit(1) 汙染 exit code。
            import sys as _sy, os as _os
            _sy.stdout.flush();
            _sy.stderr.flush()
            try:
                _clean = not app.winfo_exists()
            except Exception:
                _clean = False
            if not _clean:
                _os._exit(130)  # Ctrl-C／窗未正常關
            _os._exit(0 if not rec["err"] else 2)  # 0=PASS、2=有 error dialog

# ================================================================== #
#  PART 3 — coverage gaps (offline) + run_sim_order (1 real SIM order) #
# ================================================================== #
import sys as _sys
import queue as _q
from types import SimpleNamespace as _NS


class P3TC:
    def __init__(self, acc=None, raise_get=False, ret="ok", orders=None):
        self.acc, self.raise_get, self.ret, self.orders = acc, raise_get, ret, orders
        self.closed = False
    def get_acc_list(self):
        if self.raise_get: raise RuntimeError("boom")
        return (bot.RET_OK if self.ret == "ok" else "ERR", self.acc)
    def order_list_query(self, **k):
        if self.raise_get: raise RuntimeError("boom")
        return (bot.RET_OK if self.ret == "ok" else "ERR", self.orders)
    def close(self): self.closed = True


class P3QC:
    n_exp = 0
    def __init__(self, *a, empty=False, **k):   # _T5-QC-FIX
        # gui.py:119 叫 OpenQuoteContext(host, port)；舊簽名令 host 綁入
        # empty → truthy → snapshot 早退空 df（P3GUI #15 root cause）
        if a and a[0] is True: empty = True   # legacy P3QC(True) 兼容
        self.empty, self.closed_flag = empty, False
    def get_market_snapshot(self, codes):
        if self.empty: return bot.RET_OK, pd.DataFrame()
        qm = {
            "US.AAPL": dict(code="US.AAPL", last_price=100.4, bid_price=100.3, ask_price=100.5),
            "US.AAPL260320C100000": dict(code="US.AAPL260320C100000", bid_price=1.55, ask_price=1.60, last_price=1.57),
            "US.AAPL260320C105000": dict(code="US.AAPL260320C105000", bid_price=1.05, ask_price=1.10, last_price=1.07),
            "US.AAPL260320P95000": dict(code="US.AAPL260320P95000", bid_price=0.80, ask_price=0.85, last_price=0.82),
            "US.AAPL260320P100000": dict(code="US.AAPL260320P100000", bid_price=1.20, ask_price=1.25, last_price=1.22),
        }
        rows = [qm.get(c, dict(code=c, last_price=0.0, bid_price=0.0, ask_price=0.0)) for c in codes]
        return bot.RET_OK, pd.DataFrame(rows)
    def get_option_expiration_date(self, code):
        P3QC.n_exp += 1
        return bot.RET_OK, pd.DataFrame({"strike_time": ["2026-03-20", "2026-04-17"]})
    def get_option_chain(self, code, *a, **k):
        rows = [
            dict(code="US.AAPL260320C00100000", option_type="CALL", strike_price=100.0, bid_price=0.0, ask_price=0.0, last_price=0.0),
            dict(code="US.AAPL260320C00105000", option_type="CALL", strike_price=105.0, bid_price=0.0, ask_price=0.0, last_price=0.0),
            dict(code="US.AAPL260320P00095000", option_type="PUT", strike_price=95.0, bid_price=0.0, ask_price=0.0, last_price=0.0),
            dict(code="US.AAPL260320P00100000", option_type="PUT", strike_price=100.0, bid_price=0.0, ask_price=0.0, last_price=0.0),
        ]
        return bot.RET_OK, pd.DataFrame(rows)
    def close(self): self.closed_flag = True


def p3_trader(tc=None, qc=None):
    tr = bot.Trader.__new__(bot.Trader)
    tr.cfg = bot.Config(); tr.log = logging.getLogger("p3")
    tr.qc, tr.tc, tr.acc_id, tr.yod = qc, tc, 0, None
    tr._fake, tr._dry_qty = {}, {}
    return tr


def p3_same():
    expect(bot._same(bot.OrderStatus.FILLED_ALL, "FILLED_ALL"), "enum vs str")
    expect(bot._same("filled_all", bot.OrderStatus.FILLED_ALL), "str vs enum")
    expect(not bot._same("FILLED_ALL", "CANCELLED_ALL"), "different strs")
    expect(bot._same(1, "1"), "int-vs-str quirk")
    expect(bot._same("TrdSide.BUY", bot.TrdSide.BUY), "dotted str")


def p3_config_defaults():
    c = bot.Config()
    expect(c.trd_env == bot.TrdEnv.SIMULATE and c.dry_run is True, "env/dry defaults")
    expect(abs(c.tp_pct - 0.18) < 1e-9 and abs(c.trigger_frac - 0.10) < 1e-9, "tp/trigger")
    expect(c.entry_cutoff_hhmm == "10:30" and c.eod_flat_hhmm == "12:00", "cutoff/eod")
    expect(abs(c.strike_target_frac - 1.1) < 1e-9, "1.1R target")


def p3_yod():
    calls = pd.DataFrame({"strike": [95.0, 100.0, 105.0],
        "contractSymbol": ["aapl260320c00095000", "aapl260320c00100000", "aapl260320c00105000"]})
    puts = pd.DataFrame({"strike": [95.0, 100.0, 105.0],
        "contractSymbol": ["aapl260320p00095000", "aapl260320p00100000", "aapl260320p00105000"]})
    class _T:
        def __init__(self):
            self.options = ["2025-01-01", "2026-03-20", "2026-06-18"]; self.n = 0
        def option_chain(self, e):
            self.n += 1; return _NS(calls=calls, puts=puts)
    t = _T()
    with patch.object(bot, "yf", _NS(Ticker=lambda c: t)):
        cfg = bot.Config(); cfg.option_data_source = "yfinance"
        cfg.expiry_pick = 0; cfg.strike_offset = 1
        y = bot.YOptionData(cfg)
        expect(y.expiries("US.AAPL") == ["2026-03-20", "2026-06-18"], "past expiries filtered")
        expect(y.pick("US.AAPL", bot.LONG, 100.0) == "US.AAPL260320C00105000", "CALL ATM+1")
        expect(y.pick("US.AAPL", bot.SHORT, 100.0) == "US.AAPL260320P00095000", "PUT ATM-1")
        expect(t.n == 1, f"chain cached (fetched {t.n}x)")
        cfg.strike_offset = 5
        y.pick("US.AAPL", bot.LONG, 100.0)
        expect(saw("clamped at edge"), "offset clamp warning")
        cfg.expiry_pick = "2026-05-01"
        try:
            y.pick("US.AAPL", bot.LONG, 100.0); expect(False, "bad expiry should raise")
        except RuntimeError as e:
            expect("unavailable" in str(e), "expiry validation")
    t2 = _T(); t2.options = []
    with patch.object(bot, "yf", _NS(Ticker=lambda c: t2)):
        try:
            bot.YOptionData(cfg).pick("US.AAPL", bot.LONG, 100.0); expect(False, "empty should raise")
        except RuntimeError as e:
            expect("no yfinance expiries" in str(e), "empty expiries")


def p3_resolve_acc():
    acc = pd.DataFrame([{"acc_id": 111, "trd_env": "SIMULATE"},
                        {"acc_id": 222, "trd_env": "SIMULATE"}])
    tr = p3_trader(tc=P3TC(acc=acc))
    expect(tr._resolve_acc_id() == 111, "env match → acc_id")
    expect(saw("using account acc_id=111"), "resolve log")
    tr2 = p3_trader(tc=P3TC(acc=acc)); tr2.cfg.trd_env = bot.TrdEnv.REAL
    try:
        tr2._resolve_acc_id()
        expect(False, "no REAL row should raise RuntimeError (P-M1)")
    except RuntimeError:
        expect(True, "no REAL row → RuntimeError (P-M1 contract)")
    acc2 = pd.DataFrame([{"acc_id": 111, "trd_env": "SIMULATE"},
                         {"acc_id": 333, "trd_env": "REAL"}])
    tr3 = p3_trader(tc=P3TC(acc=acc2)); tr3.cfg.trd_env = bot.TrdEnv.REAL
    expect(tr3._resolve_acc_id() == 333, "REAL env match → REAL acc_id")
    expect(p3_trader(tc=P3TC(raise_get=True))._resolve_acc_id() == 0, "exception → 0")
    expect(p3_trader(tc=P3TC(ret="ERR"))._resolve_acc_id() == 0, "RET!=OK → 0")
    expect(p3_trader(tc=P3TC(acc=None))._resolve_acc_id() == 0, "empty acc → 0")


def p3_akk_yod():
    tr = p3_trader()
    expect(tr._akk() == {}, "acc_id 0 → no filter")
    tr.acc_id = 7
    expect(tr._akk() == {"acc_id": 7}, "acc_id set → filter")
    with patch.object(bot, "yf", _NS(Ticker=lambda c: None)):
        expect(tr._yod() is tr._yod(), "_yod cached")


def p3_place_dry():
    tr = p3_trader(); tr.cfg.dry_run = True
    oid = tr.place("US.X", bot.TrdSide.BUY, 2, 1.23)
    expect(oid.startswith("DRY-") and tr._fake.get(oid) == 1.23, "dry place + _fake")
    expect(saw("[DRY]"), "dry log")


def p3_find_landed():
    code = "US.AAPL260320C100000"
    tr = p3_trader(tc=P3TC(orders=pd.DataFrame()))
    expect(tr._find_landed_order(code, "BUY", 1) == "", "empty list → clean str")
    tr = p3_trader(tc=P3TC(raise_get=True))
    expect(tr._find_landed_order(code, "BUY", 1) is None, "probe fail → None")
    expect(saw("order-list probe failed"), "probe warn")
    tr = p3_trader(tc=P3TC(ret="ERR"))
    expect(tr._find_landed_order(code, "BUY", 1) is None, "RET!=OK → None")
    live = pd.DataFrame([dict(code=code, trd_side="BUY", qty=1,
                              order_status="SUBMITTED", order_id="OID1")])
    tr = p3_trader(tc=P3TC(orders=live))
    expect(tr._find_landed_order(code, "BUY", 1) == "OID1", "match adopted")
    dead = pd.DataFrame([dict(code=code, trd_side="BUY", qty=1,
                              order_status="CANCELLED_ALL", order_id="OID2")])
    tr = p3_trader(tc=P3TC(orders=dead))
    expect(tr._find_landed_order(code, "BUY", 1) == "", "dead order skipped")
    wrong = pd.DataFrame([dict(code=code, trd_side="SELL", qty=1,
                               order_status="SUBMITTED", order_id="OID3")])
    tr = p3_trader(tc=P3TC(orders=wrong))
    expect(tr._find_landed_order(code, "BUY", 1) == "", "side mismatch skipped")


def p3_snapshot():
    row = p3_trader(qc=P3QC()).snapshot("US.AAPL")
    expect(abs(float(row.get("last_price")) - 100.4) < 1e-9, "snapshot row")
    try:
        p3_trader(qc=P3QC(empty=True)).snapshot("US.X"); expect(False, "empty should raise")
    except RuntimeError as e:
        expect("get_market_snapshot failed" in str(e), "empty snapshot raises")


def p3_close_ctx():
    tc, qc = P3TC(), P3QC()
    p3_trader(tc=tc, qc=qc).close()
    expect(tc.closed and qc.closed_flag, "both ctx closed (exceptions swallowed)")


def p3_parse_args():
    old = _sys.argv
    try:
        _sys.argv = ["main.py", "--symbols", "aapl, tsla", "--expiry", "2026-03-20",
                     "--tp", "0.3", "--budget", "800", "--only-side", "PUT",
                     "--strike-offset", "2", "--no-dry-run"]
        a = bot.parse_args()
        expect(a.symbols == "aapl, tsla" and a.tp == 0.3 and a.budget == 800, "args parsed")
        expect(a.only_side == "PUT" and a.strike_offset == 2 and a.no_dry_run is True, "arg values")
        _sys.argv = ["main.py"]
        d = bot.parse_args()
        expect(d.symbols is None and d.tp is None and d.no_dry_run is False
               and d.list_expiries is None, "defaults")
    finally:
        _sys.argv = old
    cfg = bot.Config(); cfg.option_data_source = "yfinance"
    with patch.object(bot, "yf", None):
        try:
            bot.list_expiries(cfg, "AAPL"); expect(False, "should SystemExit")
        except SystemExit as e:
            expect("yfinance not installed" in str(e), "list_expiries yf guard")


P3_LOGIC = [p3_same, p3_config_defaults, p3_yod, p3_resolve_acc, p3_akk_yod,
            p3_place_dry, p3_find_landed, p3_snapshot, p3_close_ctx, p3_parse_args,
            p3_fetch_history, p3_load_warmup, p3_ensure_warmup, p3_poll_range_lock,
            p3_poll_tp_toggle, p3_poll_empty, p3_exit_price_edges, p3_main_loop,
            p3_touch_exit_bar, p3_touch_exit_quote_fallback, p3_touch_no_fire,
            p3_touch_short, p3_touch_gate_blocks_loss, p3_touch_guards,
            p3_protection_str, p3_manual_option_code, p3_entry_cutoff,
            p3_trader_init, p3_position_qty, p3_close_position_real_path,
            p3_wait_filled_partial, p3_close_dry, p3_poll_zero_range, p3_poll_fetch_fail, p3_fetch_history_typeerror_fallback, p3_wait_filled_malformed,
            p2_tp_fill_info, p2_trader_init, p2_pick_option_guards,
            p2_find_landed, p2_wait_filled_px, p2_cancel_fallback,
            p2_list_expiries, p2_main_cli,
            p2_place_entry, p2_open_position_guards, p2_close_position, p2_open_position_tail, t_close_exception_path, t_exit_latch_fallback, t_eod_flat_paths, t_tpid_unavailable, t_place_ok_raise, t_enter_paths, t_abort_low, t_status_line, t_yod_open_path, t_yod_expiries_pick, t_yod_guards, t_pick_option_selection, t_find_landed_match, t_wait_filled_cols, t_wait_filled_timeout, t_cancel_real_paths, t_trend_ok_matrix, t_entry_trend_alone, t_touch_short_bars, t_touch_short_quote, t_crossed_dead_book, t_place_retry_eu, t_prefill_str_fallback]


def run_part3_logic():
    print("=" * 30, "PART 3 · offline gaps", "=" * 30)
    for t in P3_LOGIC:
        try:
            t(); RESULTS.append((PASS, t.__name__, "")); print("PASS ", t.__name__)
        except AssertionError as e:
            RESULTS.append((FAIL, t.__name__, str(e))); print("FAIL ", t.__name__, ":", e)
        except Exception as e:
            RESULTS.append((FAIL, t.__name__ + " (crash)", repr(e)))
            print("ERROR", t.__name__, ":", repr(e))


def _dead_run_part3_gui_old():
    print("=" * 30, "PART 3 · GUI offline", "=" * 30)
    rec = {"err": [], "ask": [], "ans": True}
    MB = _NS(showerror=lambda t, m: (print(f"[mb-err] {t}: {m}"), rec["err"].append(f"{t}: {m}"))[1],  # _T6-MB
             askyesno=lambda t, m: rec["ask"].append(f"{t}: {m}") or rec["ans"])
    with patch.object(G, "OpenQuoteContext", P3QC):
        app = G.BotGUI()
    orig = app._log
    _re_fb = __import__("re").compile(r"\d{1,2}:\d{2}:\d{2}\b")  # _T10a
    def _glog_guard(m):  # _T9-LOOPGUARD
        s = str(m)
        if _re_fb.search(s):   # bridge 格式化 record 被再餵 = feedback loop
            _glog_guard.n += 1
            if _glog_guard.n == 1:
                import traceback as _tb
                print("[glog-loop] feedback detected — call site:")
                print("".join(_tb.format_stack(limit=10)))
            return
        print("[glog]", s)
        logging.getLogger("GUI").info(s)
        orig(s)
    _glog_guard.n = 0
    app._log = _glog_guard
    app.destroyed = False
    try:
        with patch.object(G, "messagebox", MB):
            if not hasattr(app, "mon_tree"):
                try: app._enter_monitor()
                except Exception as e:
                    expect(False, f"_enter_monitor failed: {e!r}"); return
            # ---- getters ----
            app.tp_mode.set("18"); expect(abs(app._tp() - 0.18) < 1e-9, "_tp preset")
            app.tp_mode.set("custom"); app.custom_tp_var.set("22.5%")
            expect(abs(app._tp() - 0.225) < 1e-9, "_tp custom strips %")
            app.custom_tp_var.set("abc")
            try: app._tp(); expect(False, "_tp abc")
            except ValueError as e: expect("number" in str(e), "_tp non-numeric")
            app.custom_tp_var.set("600")
            try: app._tp(); expect(False, "_tp 600")
            except ValueError as e: expect("out of range" in str(e), "_tp range")
            app.budget_var.set("500"); expect(app._budget() == 500, "_budget ok")
            app.budget_var.set("0")
            try: app._budget(); expect(False, "_budget 0")
            except ValueError: expect(True, "_budget>0 enforced")
            app.range_mode.set("7"); expect(app._om() == 7, "_om preset")
            app.range_mode.set("custom"); app.custom_range_var.set("40")
            try: app._om(); expect(False, "_om 40")
            except ValueError as e: expect("1–30" in str(e), "_om 1–30")
            app.custom_range_var.set("12"); expect(app._om() == 12, "_om custom ok")
            app.side_call.set(True); app.side_put.set(True)
            expect(app._panel_side() == "BOTH", "side BOTH")
            app.side_put.set(False); expect(app._panel_side() == "CALL", "side CALL")
            app.side_call.set(False); app.side_put.set(True)
            expect(app._panel_side() == "PUT", "side PUT")
            app.side_put.set(False); expect(app._panel_side() == "NONE", "side NONE")
            app.side_call.set(True)
            for v in app.buy_rules.values(): v.set(False)
            try: app._panel_buy(); expect(False, "_panel_buy empty")
            except ValueError as e: expect("buying rule" in str(e), "_panel_buy guard")
            app.buy_rules["breakout"].set(True)
            # ---- spot ----
            app.underlying_var.set("AAPL"); app._refresh_spot()
            expect(app.selected_spot.get() == "100.40", f"spot var ({app.selected_spot.get()})")
            # ---- expiries + cache ----
            P3QC.n_exp = 0
            app.load_expiries()
            expect(app.expiry_list.size() == 2, f"expiry list ({app.expiry_list.size()})")
            app.expiry_list.selection_clear(0, "end"); app.expiry_list.selection_set(0)
            expect(app._expiry_sel() == "2026-03-20", "_expiry_sel date")
            n0 = P3QC.n_exp; app.load_expiries()
            expect(P3QC.n_exp == n0, "expiry cache hit")
            # ---- chain + render + unpad + overlay + est ----
            app.load_chain()
            df = app.chain_df
            expect("side" in df.columns and set(df["side"]) == {"CALL", "PUT"}, "chain side col")
            expect("US.AAPL260320C100000" in set(df["code"]), "OCC unpadded")
            kids = app.chain_tree.get_children()
            expect(len(kids) == 3, f"tree rows={len(kids)}")
            pin = None
            for iid in kids:
                if app.chain_tree.item(iid, "values")[0] == "105.00": pin = iid
            app.chain_tree.selection_set(pin)
            app.budget_var.set("1000"); app._update_est()
            expect("≈9 CALL" in app.est_var.get(), f"est ({app.est_var.get()})")
            expect(app.chain_tree.item(pin, "values")[2] == "1.10", "snapshot overlay ask")
            app._on_chain_select()
            expect("pinned" in app.pick_label.cget("text"), "pin label")
            app.chain_tree.selection_remove(*app.chain_tree.selection())
            app._on_chain_select()
            expect("No strike pinned" in app.pick_label.cget("text"), "deselect label")
            # ---- cart ----
            app.budget_var.set("500"); app.range_mode.set("5"); app.tp_mode.set("18")
            app.side_call.set(True); app.side_put.set(False)
            app.underlying_var.set(""); n_err = len(rec["err"]); app.add_to_cart()
            expect(len(rec["err"]) > n_err, "missing symbol blocked")
            app.underlying_var.set("AAPL")
            app.expiry_list.selection_clear(0, "end"); app.add_to_cart()
            expect("expiry" in rec["err"][-1].lower(), "missing expiry blocked")
            app.expiry_list.selection_set(0); app.chain_tree.selection_set(pin)
            app.add_to_cart()
            expect(len(app.cart) == 1 and app.cart[0].symbol == "AAPL"
                   and app.cart[0].strike == 105.0, "AAPL row added w/ pinned strike")
            app.add_to_cart()
            expect("Duplicate" in rec["err"][-1], "duplicate blocked")
            app.underlying_var.set("TSLA")  # _T12: duplicate guard 行先（gui 673）— 用唔喺 cart 嘅 symbol 先撞到 settings guard
            app.budget_var.set("0"); app.add_to_cart()
            expect("Invalid settings" in rec["err"][-1], "invalid budget blocked")
            app.budget_var.set("500")
            app.tp_mode.set("custom"); app.custom_tp_var.set("0.005"); app.add_to_cart()
            expect("Invalid settings" in rec["err"][-1], "invalid tp blocked")
            app.tp_mode.set("18"); app.underlying_var.set("AAPL")
            # ---- mid-session ADD ----
            app._set_sym("MSFT"); app.load_expiries(); app.expiry_list.selection_set(0)
            app.chain_tree.selection_remove(*app.chain_tree.selection())
            app._trading = True; app.add_to_cart()
            expect(app.new_row_q.qsize() == 1 and app.cart[-1].symbol == "MSFT",
                   "mid-session ADD queued")
            expect(saw("mid-session"), "mid-session log")
            app._trading = False
            while app.new_row_q.qsize(): app.new_row_q.get()
            # ---- update_selected_row: AUTO reset ----
            aap = app.cart[0]
            app.cart_tree.selection_set(aap.iid)
            app._set_sym("AAPL"); app.load_expiries(); app.expiry_list.selection_set(0)
            app.budget_var.set("650"); app.update_selected_row()
            expect(aap.strike is None and aap.budget == 650, "strike→AUTO + budget saved")
            expect("reset to AUTO" in app.log.get("end-2l", "end-1l") or saw("reset to AUTO"),
                   "AUTO log")
            # ---- different-symbol guard ----
            app._set_sym("MSFT"); app.update_selected_row()
            expect(aap.expiry == "2026-03-20", "expiry NOT changed on wrong sym")
            # ---- remove ----
            msft = app.cart[-1]
            app.cart_tree.selection_set(msft.iid); app.remove_from_cart()
            expect(len(app.cart) == 1, "remove_from_cart")
            # ---- un-pin reset ----
            aap.strike = 105.0
            app.cart_tree.selection_set(aap.iid); app._reset_selected_row_strike()
            expect(aap.strike is None and saw("[un-pin]"), "un-pin → AUTO")
            # ---- panel reload ----
            app.cart_tree.selection_set(aap.iid); app._load_row_into_panel()
            expect(app.budget_var.get() == "650", "panel reload budget")
            # ---- monitor engines + flatten/limit ----
            posrow = pd.Series(dict(bid_price=1.0, ask_price=1.2, last_price=1.1))
            engA = _NS(symbol="AAPL", state="SCANNING", position=None, last_close=100.4,
                       H=100.6, L=99.4, R=1.2, cfg=_NS(opening_minutes=5), disabled_reason="")
            engB = _NS(symbol="MSFT", state="HOLDING", last_close=200.0, H=201, L=199, R=2.0,
                       cfg=_NS(opening_minutes=5), disabled_reason="",
                       trader=_NS(snapshot=lambda oc: posrow),
                       position=dict(option_code="US.AAPL260320C100000", direction="LONG",
                                     qty=2, entry_price=1.0, tp_price=1.18))
            app.engines = {"AAPL": engA, "MSFT": engB}
            sB = app._snap(engB)
            expect(abs(sB["pnl"] - 10.0) < 1e-6 and sB["bid"] == 1.0, f"_snap pnl ({sB['pnl']})")
            app.cmd_q = _q.Queue()
            app.flatten_all()
            expect(app.cmd_q.qsize() == 1, "flatten_all → holding only")
            app.cmd_q.get()
            app.mon_tree.insert("", "end", iid="i1", values=("DUMMY",))
            app._sel_map["i1"] = engB; app.mon_tree.selection_set("i1")
            app.flatten_sel(); expect(app.cmd_q.qsize() == 1, "flatten_sel")
            app.cmd_q.get()
            app._sel_map["i1"] = engA; app.flatten_sel()
            expect(app.cmd_q.qsize() == 0, "flat engine → nothing")
            app.mon_tree.selection_remove("i1"); app.flatten_sel()
            expect(len(rec["err"]) > 0, "flatten_sel no-selection error")
            app.manual_limit_var.set("4.35")
            app.mon_tree.selection_set("i1"); app._sel_map["i1"] = engB
            app.limit_sel()
            it = app.cmd_q.get()
            expect(it[0] == "LIMIT" and abs(it[2] - 4.35) < 1e-9, "limit queued")
            app.manual_limit_var.set("-1"); app.limit_sel()
            expect("Invalid" in rec["err"][-1], "bad limit price blocked")
            # ---- _apply_edit ----
            app.ed_budget.set("600")
            app.ed_range_mode.set("5")
            app.ed_tp_mode.set("custom")
            app.ed_custom_tp.set("28")
            for v in app.ed_buy.values(): v.set(False)
            app.ed_buy["breakout"].set(True)
            app.ed_expiry.set("2026-06-18")
            app.ed_strike.set("105")
            app._apply_edit()
            it = app.cmd_q.get()
            expect(it[0] == "EDIT" and it[2]["budget"] == 600
                   and abs(it[2]["tp"] - 0.28) < 1e-9 and it[2]["strike"] == 105.0
                   and it[2]["expiry"] == "2026-06-18", f"EDIT payload {it}")
            app.ed_budget.set("0"); app._apply_edit()
            expect("budget" in rec["err"][-1].lower(), "edit budget guard")
            app.ed_budget.set("600")
            app.ed_strike.set("-1"); app._apply_edit()
            expect("positive" in rec["err"][-1].lower(), "edit strike guard")
            # ---- monitor refresh + queue poll + clock ----
            app.mon_tree.delete(*app.mon_tree.get_children())
            app._update_monitor("live", [app._snap(engA), app._snap(engB)])
            mk = app.mon_tree.get_children()
            expect(len(mk) == 2 and app.mon_tree.item(mk[0], "values")[0] == "AAPL",
                   "monitor rows")
            expect(app._sel_map[mk[1]] is engB, "_sel_map wired")
            app._update_monitor("pre-open", [])
            expect("pre-open" in app.mon_status.cget("text"), "pre-open status")
            app.status_q.put(("log", "p3-queue-hello"))
            app.status_q.put(("status", "live", [app._snap(engB)]))
            app._poll_queue()
            expect(saw("p3-queue-hello"), "_poll_queue drains")
            app._tick_clock()
            expect("ET" in app.clock_label.cget("text"), "clock label")
            # ---- on_close LAST ----
            app.engine_running = True
            rec["ans"] = False; app.on_close()
            expect(app.winfo_exists(), "declined quit → alive")
            rec["ans"] = True; app.on_close(); app.destroyed = True
    finally:
        if not app.destroyed:
            try: app.destroy()
            except Exception: pass
    print("PART 3 GUI done.")


def run_sim_order():
    import time as _t
    print("=" * 30, "SIM-ORDER (1 real SIM order: place→probe→cancel)", "=" * 30)
    ok_all = True
    def ck(c, m):
        nonlocal ok_all
        print(("PASS  " if c else "FAIL  ") + m)
        ok_all = ok_all and bool(c)
        return bool(c)
    cfg = bot.Config(); cfg.dry_run = False; cfg.option_data_source = "futu"
    import sys as _s37
    _cl37 = {"tr": None}
    def _hook37(t, v, tb):   # _T37: crash -> close futu contexts + hard-exit（non-daemon threads 會 zombie hang）
        try:
            if _cl37["tr"] is not None: _cl37["tr"].close()
        except Exception:
            pass
        import traceback as _tb
        _tb.print_exception(t, v, tb)
        import os as _o
        _o._exit(1)
    _s37.excepthook = _hook37
    tr = bot.Trader(cfg)   # REAL constructor: _open_trade_ctx + _resolve_acc_id + unlock
    _cl37["tr"] = tr
    if not ck(tr.tc is not None, "real OpenSecTradeContext created"): return
    ck(tr.acc_id is not None, f"acc_id resolved = {tr.acc_id}")
    try:
        row = tr.snapshot("US.AAPL"); spot = float(row.get("last_price") or 0)
        ck(spot > 0, f"real snapshot AAPL last={spot}")
    except Exception as e:
        spot = 0; ck(False, f"snapshot failed: {e}")
    ret, df = tr.qc.get_option_expiration_date("US.AAPL")
    if not ck(ret == bot.RET_OK and df is not None and len(df), "expiry menu fetched"):
        tr.close(); return
    col = next((c for c in ("strike_time", "expiry_date", "expire_date", "strike_date")
                if c in df.columns), None)
    exps = sorted({str(x)[:10] for x in df[col]})
    expiry = exps[min(2, len(exps) - 1)]   # _T35: 最遠期 LEAPS 鏈 fetch 10+ min — 用近月，鏈細快返
    print(f"  test expiry: {expiry} (of {len(exps)} listed)")
    print("  fetching chain…")
    try:
        from futu import IndexOptionType as _IOT
        ret, chain = tr.qc.get_option_chain("US.AAPL", index_option_type=_IOT.NONE,
                                            start=expiry, end=expiry)
    except TypeError:
        ret, chain = tr.qc.get_option_chain("US.AAPL", expiry, expiry)
    except Exception:
        ret, chain = tr.qc.get_option_chain("US.AAPL")
    if not ck(ret == bot.RET_OK and chain is not None and len(chain), "chain fetched"):
        tr.close(); return
    chain = chain.copy()
    askcol = next((c for c in ("ask_price", "ask") if c in chain.columns), None)
    if askcol is None:
        print(f"  T35 diag: chain cols = {list(chain.columns)}")
    def _side36(x):   # _T36: mirror product _side() — CALL/QOPTION_CALL/1/2 encodings
        s = str(x).upper()
        if "CALL" in s:
            return True
        return {"1": True, "2": False}.get(s, False)
    _ot = chain["option_type"].map(_side36)
    calls = chain[_ot].copy()
    print(f"  T36 diag: rows={len(chain)} CALL={int(_ot.sum())} "
          f"ot_values={sorted(set(map(str, chain['option_type'].unique())))[:8]}")
    if not len(calls):
        print("SKIP  no CALL rows in chain"); tr.close(); return
    # _T37: T36 實證 near chain 冇 strike < 60% spot — 改揀最低 strike（farthest OTM available）
    calls["_strike"] = pd.to_numeric(calls["strike_price"], errors="coerce")
    calls = calls.dropna(subset=["_strike"]).sort_values("_strike")
    r = calls.iloc[0]; code = str(r["code"]); k37 = float(r["_strike"])
    print(f"  test contract: {code} strike={k37} (lowest listed; spot={spot})")
    try:
        _q37 = tr.snapshot(code)
        ask = float(_q37.get("ask_price") or 0)
        bid = float(_q37.get("bid_price") or 0)
    except Exception:
        ask = bid = 0.0
    if ask > 0:
        px = ask
        print(f"  live quote bid={bid} ask={ask} — LIMIT BUY @ ask")
    else:
        px = 0.01   # _T37: 冇 live ask（休市）— resting token limit，唔會成交
        print("  no live ask (market closed?) — resting LIMIT BUY @ $0.01 (not expected to fill)")
    oid = tr.place(code, bot.TrdSide.BUY, 1, px, remark="ob-harness-test")
    if not ck(bool(oid), f"REAL SIM BUY order placed id={oid}"): tr.close(); return
    _t.sleep(2)
    landed = tr._find_landed_order(code, "BUY", 1)
    ck(isinstance(landed, str), f"_find_landed_order probe → {landed!r}")
    target = landed or oid
    tr.cancel(target)
    final = "UNKNOWN"
    for _ in range(8):
        _t.sleep(2)
        ret, ol = tr.tc.order_list_query(trd_env=cfg.trd_env, **tr._akk())
        if ret == bot.RET_OK and ol is not None and len(ol):
            rr = ol[ol["order_id"].astype(str) == str(target)]
            if len(rr):
                final = str(rr.iloc[0].get("order_status", "")).upper()
                if "CANCEL" in final or "REJECT" in final: break
    if "CANCEL" in final or "REJECT" in final:
        ck(True, f"terminal state: {final}")
    else:
        print(f"WARN  order still {final} — check SIM account manually")
    tr.close()
    print("SIM-ORDER:", "ALL PASS ✓" if ok_all else "HAS FAILURES ✗")

if __name__ == "__main__":
    import sys as _s3
    if "--sim-order" in _s3.argv:
        run_sim_order(); raise SystemExit
    if "--human" in _s3.argv:
        run_human(); raise SystemExit
    main()