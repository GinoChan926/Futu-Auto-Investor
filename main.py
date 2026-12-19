#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Futu auto options day-trading bot — opening-range breakout on 1-min candles.

Data design:
  * All SIGNALS + most EXIT rules run on the underlying STOCK 1-min bars
    (Futu — free).
  * Option codes + real-time bid/ask come from Futu's own chain
    (option_data_source="futu"; OPRA LV1 pack). Codes are emitted in Futu's
    dialect (US.NVDA261111P170000); padded OCC input is converted
    automatically. yfinance remains an offline fallback for menus.
  * ENTRIES: priced LIMIT (mid +3%, capped at the ask, tick-rounded) with
    MARKET fallback when there are no quotes or the limit doesn't fill.
    投入金額 (--budget, USD per symbol) converts to a contract count at the
    entry ask; 0 = fixed cfg.contracts.
  * TAKE-PROFIT: resting SELL limit at fill × (1 + tp_pct). Choose the
    percentage at launch with --tp (0.18 / 0.28 / ... / 0.98); changing it
    mid-trade arrives with the GUI phase.
  * EXITS (any one): TP limit · 2 bearish closes < 9EMA · 1 < 21EMA ·
    1 < 50MA · 1 < 100MA · 2 closes beyond the opening range · stock
    TOUCHING ±0.4R from its price at the option buy (touch-based, polled)
    · hard flat ALL at 12:00 ET at market.
  * Entries only 09:30–10:30 ET; exits + EOD flat always manage open positions.

pip install futu-api pandas yfinance
Requires: FutuOpenD running & logged in (default 127.0.0.1:11111).
!!! Start with trd_env=TrdEnv.SIMULATE and dry_run=True. Educational example,
NOT financial advice. Options day trading can lose money extremely fast. !!!
"""
import logging
import time
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Optional

import pandas as pd

from futu import (
    OpenQuoteContext, OpenSecTradeContext, RET_OK,
    KLType, AuType, TrdEnv, TrdSide, OrderType, OrderStatus,
    ModifyOrderOp, TrdMarket,
)

try:
    from zoneinfo import ZoneInfo
    TZ_NY = ZoneInfo("America/New_York")
except ImportError:
    from pytz import timezone as _tz
    TZ_NY = _tz("America/New_York")

try:
    import yfinance as yf
except ImportError:
    yf = None

COLS = ["time_key", "open", "high", "low", "close", "volume"]
LONG, SHORT = "LONG", "SHORT"


def _same(a, b) -> bool:
    """Compare enum-or-string values leniently (futu versions differ)."""
    return a == b or str(a).split(".")[-1].upper() == str(b).split(".")[-1].upper()


def _tick_round(px: float) -> float:
    """US option price tick: $0.01 below $3, $0.05 at/above $3."""
    tick = 0.05 if px >= 3.0 else 0.01
    return round(round(px / tick) * tick, 2)


@dataclass
class Config:
    # --- connection / account ---
    host: str = "127.0.0.1"
    port: int = 11111
    trd_env: object = TrdEnv.SIMULATE          # TrdEnv.REAL for live money (careful!)
    acc_id: Optional[int] = None               # None = auto-pick first matching account
    unlock_password: Optional[str] = None      # only needed for some real accounts
    dry_run: bool = True                       # True = log signals only, NO orders

    # --- universe ---
    symbols: tuple = ("AAPL", "TSLA", "NVDA")

    # --- strategy ---
    opening_minutes: int = 5                   # 5 / 7 / 10
    trigger_frac: float = 0.10                 # trigger at H + 0.1R
    strike_target_frac: float = 0.1            # strike target = range edge ± this × R (0.1 = trigger threshold, near-ATM)
    abort_frac: float = 0.50                   # abandon if beyond H + 0.5R
    tp_pct: float = 0.18                       # TP on fill price; --tp overrides (0.18/0.28/.../0.98)
    underlying_exit_r: float = 0.4             # exit when stock TOUCHES ±0.4R vs price at option buy (0 = off)
    buy_rule_breakout: bool = True             # entry rule 1: breakout confirm + trigger candle
    buy_rule_ma: bool = True                   # entry rule 2: close above/below all of 9EMA 21EMA 50MA 100MA 200EMA 250MA
    ema_fast: int = 9
    ema_mid: int = 21
    ema_slow: int = 200
    ma1: int = 50
    ma2: int = 100
    ma3: int = 250

    # --- option leg ---
    contracts: int = 1                         # used when budget_per_symbol == 0
    budget_per_symbol: float = 0.0             # 投入金額 per symbol (USD); 0 = fixed contracts
    option_data_source: str = "futu"           # "futu" (owned LV1) or "yfinance" (offline fallback)
    expiry_pick: object = 0                    # 0 = nearest listed (0DTE), 1 = next, ... or "YYYY-MM-DD"
    strike_offset: int = 0                     # 0 = ATM, +N = Nth OTM, -N = Nth ITM (mirrored per side)
    option_code: Optional[str] = None          # manual override: trade EXACTLY this contract
    only_side: str = "BOTH"                    # "CALL" / "PUT" / "BOTH"
    max_order_wait_sec: int = 90
    dry_run_fill_price: float = 1.0            # notional premium for dry-run accounting only
    max_premium: float = 0.0                   # 0 = off; e.g. 3.0 = reverse instantly if filled above $3.00
    strike_target: Optional[float] = None      # exact strike; side still auto (signal-decided). None = ATM+offset

    # --- runtime ---
    poll_sec: int = 10
    live_window_min: int = 5                   # entries only on fresh candles
    allow_reentry: bool = False                # re-trade same symbol after an exit
    entry_cutoff_hhmm: str = "10:30"           # no NEW entries after this (first hour only)
    eod_flat_hhmm: str = "12:00"               # hard flat at market, conditions or not
    session_end: str = "12:05"                 # nothing left to do after the flat
    heartbeat_min: int = 5                     # status line every N min (0 = off)


# --------------------------------------------------------------------------- #
#  Data helpers (stock bars — all signals live here)                           #
# --------------------------------------------------------------------------- #
def fetch_history(qc, code, start, end, ktype=KLType.K_1M) -> pd.DataFrame:
    kwargs = dict(code=code, start=start, end=end, ktype=ktype,
                  autype=AuType.QFQ, max_count=1000)
    try:
        res = qc.request_history_kline(extended_time=False, **kwargs)
    except TypeError:                                   # older futu-api
        res = qc.request_history_kline(**kwargs)
    ret, data = (res[0], res[1]) if len(res) >= 2 else (res[0], None)
    if ret != RET_OK:
        raise RuntimeError(f"request_history_kline failed: {data}")
    if data is None or not len(data):
        return pd.DataFrame(columns=COLS)
    df = data.copy()
    df["time_key"] = pd.to_datetime(df["time_key"])
    # Futu stamps 1-min bars with their CLOSE time (09:31..16:00) — kept
    # raw to match the app chart exactly (user spec: om=5 → stamps 09:31..09:35).
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # the live (forming) minute row shares its raw stamp with the just-closed
    # bar — OpenD emits the forming row FIRST, so keep="last" evicts it and
    # keeps the completed bar (zero delay; ORCL/SOFI evidence 2026-11-30)
    dup = df["time_key"].duplicated(keep=False)
    _warned = getattr(fetch_history, "_dup_warned", None)
    if _warned is None:
        _warned = fetch_history._dup_warned = set()
    if len(df.loc[dup]) and code not in _warned:
        _warned.add(code)
        tk = df.loc[dup, "time_key"].iloc[0]
        pair = df[df["time_key"] == tk]
        logging.getLogger(code).warning(
            "duplicate stamp %s — kept close=%s dropped close=%s "
            "(forming-first assumption; first occurrence per symbol)",
            tk, pair["close"].iloc[-1], pair["close"].iloc[0])
    return (df.drop_duplicates("time_key", keep="last")[COLS].dropna()
            .sort_values("time_key").reset_index(drop=True))


def load_warmup(qc, code, now_et, days=3) -> pd.DataFrame:
    """Previous trading days, day by day (each request < 1000 bars)."""
    frames, d = [], now_et.date() - timedelta(days=1)
    while len(frames) < days:
        if d.weekday() < 5:
            df = fetch_history(qc, code, d.isoformat(), d.isoformat())
            if len(df):
                frames.append(df)
            time.sleep(0.3)
        d -= timedelta(days=1)
    if not frames:
        return pd.DataFrame(columns=COLS)
    warm = (pd.concat(frames).drop_duplicates("time_key")
            .sort_values("time_key").reset_index(drop=True))
    if len(warm) < 260:
        logging.getLogger(code).warning(
            "warm-up only %d bars — 250MA/200EMA may be NaN for a while", len(warm))
    return warm


def add_indicators(df: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    out = df.copy()
    c = out["close"]
    out["ema9"]   = c.ewm(span=cfg.ema_fast, adjust=False).mean()
    out["ema21"]  = c.ewm(span=cfg.ema_mid,  adjust=False).mean()
    out["ema200"] = c.ewm(span=cfg.ema_slow, adjust=False).mean()
    out["ma30"]   = c.rolling(30).mean()
    out["ma50"]   = c.rolling(cfg.ma1).mean()
    out["ma100"]  = c.rolling(cfg.ma2).mean()
    out["ma250"]  = c.rolling(cfg.ma3).mean()
    return out


# --------------------------------------------------------------------------- #
#  Offline option menu via yfinance (fallback — Futu chain is primary now)     #
# --------------------------------------------------------------------------- #
class YOptionData:
    """Expiries / strikes / contract symbols from Yahoo Finance.
    Used only when option_data_source='yfinance'. Codes are converted from
    OCC to Futu's dialect at order time by _manual_option_code."""

    def __init__(self, cfg: Config):
        if yf is None:
            raise RuntimeError("option_data_source='yfinance' requires yfinance — "
                               "run: uv add yfinance")
        self.cfg = cfg
        self.log = logging.getLogger("optdata")
        self._chain = {}

    @staticmethod
    def _t(stock_code):
        return yf.Ticker(stock_code.split(".", 1)[1])

    def expiries(self, stock_code):
        today = datetime.now(TZ_NY).strftime("%Y-%m-%d")
        return sorted(e for e in self._t(stock_code).options if e >= today)

    def _side_df(self, stock_code, expiry, direction):
        key = (stock_code, expiry)
        if key not in self._chain:
            ch = self._t(stock_code).option_chain(expiry)
            self._chain[key] = (ch.calls, ch.puts)
        return self._chain[key][0 if direction == LONG else 1]

    def pick(self, stock_code, direction, spot):
        cfg, want = self.cfg, ("CALL" if direction == LONG else "PUT")
        exps = self.expiries(stock_code)
        if not exps:
            raise RuntimeError(f"no yfinance expiries for {stock_code}")
        ep = cfg.expiry_pick
        if isinstance(ep, str) and len(ep) == 10:            # exact date
            if ep not in exps:
                raise RuntimeError(f"expiry {ep} unavailable; listed: {exps[:8]}")
            expiry = ep
        else:                                                # index into the menu
            expiry = exps[min(int(ep), len(exps) - 1)]
        df = (self._side_df(stock_code, expiry, direction)
              .dropna(subset=["strike"]).sort_values("strike").reset_index(drop=True))
        if not len(df):
            raise RuntimeError(f"no {want} strikes for {stock_code} {expiry}")
        atm = int((df["strike"] - spot).abs().argmin())
        k = int(cfg.strike_offset) * (1 if direction == LONG else -1)
        sel = min(max(atm + k, 0), len(df) - 1)
        if sel != atm + k:
            self.log.warning("strike offset clamped at edge of chain")
        row = df.iloc[sel]
        code = "US." + str(row["contractSymbol"]).upper()
        self.log.info("option pick: %s | %s %s K=%s (spot %.2f, offset %+d)",
                      code, expiry, want, row["strike"], spot, cfg.strike_offset)
        return code
class NoQuoteSkip(Exception):
    """No valid two-sided quote at entry — NEVER BLIND BUY ruling: skip this
    signal bar and stay SCANNING. NOT a day-blocking failure."""

class BudgetSkip(NoQuoteSkip):
    """Budget cannot afford even one contract at the current ask — do not
    buy (strict budget). Handled like NoQuoteSkip: skip this signal bar."""

class EntryUnverifiable(Exception):
    """Order state could not be verified after a place error — fail-safe:
    caller must block the symbol for the day (a landed order may exist)."""


# --------------------------------------------------------------------------- #
#  Trading wrapper                                                             #
# --------------------------------------------------------------------------- #
class Trader:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.log = logging.getLogger("trader")
        self.qc = OpenQuoteContext(cfg.host, cfg.port)
        self.tc = self._open_trade_ctx()
        if cfg.unlock_password:
            try:
                res = self.tc.unlock_trade(cfg.unlock_password)
                if isinstance(res, tuple) and len(res) >= 2 and res[0] != RET_OK:
                    self.log.error("unlock_trade FAILED: %s — check your trade password!", res[1])
                else:
                    self.log.info("trade unlocked")
            except Exception as e:
                self.log.warning("unlock_trade failed: %s", e)
        self.acc_id = cfg.acc_id or self._resolve_acc_id()
        self.yod = None                                     # lazy: only if used
        self._fake, self._dry_qty = {}, {}
        if cfg.trd_env == TrdEnv.REAL:
            self.log.warning("*** REAL-MONEY MODE — triple-check everything! ***")
        if cfg.dry_run:
            self.log.info("DRY-RUN: no orders will be sent")

    def _open_trade_ctx(self):
        last_err = None
        for kwargs in ({"filter_trdmarket": TrdMarket.US}, {}):
            try:
                return OpenSecTradeContext(host=self.cfg.host, port=self.cfg.port, **kwargs)
            except TypeError as e:
                last_err = e
        raise RuntimeError(f"cannot create OpenSecTradeContext: {last_err}")

    def _resolve_acc_id(self):
        try:
            ret, acc = self.tc.get_acc_list()
        except Exception:
            return 0
        if ret != RET_OK or acc is None or not len(acc):
            return 0
        for _, row in acc.iterrows():
            if _same(row["trd_env"], self.cfg.trd_env):
                self.log.info("using account acc_id=%s env=%s", row["acc_id"], row["trd_env"])
                return int(row["acc_id"])
        raise RuntimeError(
            f"no account with env={self.cfg.trd_env} in OpenD — log OpenD "
            "into the matching account (REAL money needs a REAL account)")

    def tp_fill_info(self, tp_order_id):
        """Return (dealt_avg_price, dealt_qty) for the TP order, or (None, None)."""
        try:
            ret, df = self.tc.order_list_query(trd_env=self.cfg.trd_env, **self._akk())
            if ret != RET_OK or df is None or not len(df):
                return None, None
            row = df[df["order_id"] == tp_order_id]
            if not len(row):
                return None, None
            r = row.iloc[0]
            px, dq = r.get("dealt_avg_price"), r.get("dealt_qty")
            px = float(px) if px not in (None, "") else None
            dq = float(dq) if dq not in (None, "") else None
            return px, dq
        except Exception as e:
            self.log.warning("tp_fill_info query failed (%s)", e)
            return None, None

    def _akk(self):
        return {"acc_id": self.acc_id} if self.acc_id else {}

    def _yod(self):
        if self.yod is None:
            self.yod = YOptionData(self.cfg)
        return self.yod

    def snapshot(self, code):
        """One-row real-time quote (stocks free; options need OPRA LV1)."""
        ret, df = self.qc.get_market_snapshot([code])
        if ret != RET_OK or df is None or not len(df):
            raise RuntimeError(f"get_market_snapshot failed for {code}: {df}")
        return df.iloc[0]

    # ---- contract resolution ----
    def _manual_option_code(self, direction, cfg):
        code = (cfg.option_code or "").strip().upper()
        if not code.startswith("US."):
            code = "US." + code
        m = re.match(r"^US\.([A-Z]+)(\d{6})([CP])(\d{8})$", code)  # OCC input
        if m:
            code = f"US.{m.group(1)}{m.group(2)}{m.group(3)}{int(m.group(4))}"
        m = re.search(r"(\d{6})([CP])(\d+)$", code)
        if not m:
            raise RuntimeError(f"cannot parse OCC expiry/type from {code}")
        side = "CALL" if m.group(2) == "C" else "PUT"
        want = "CALL" if direction == LONG else "PUT"
        if side != want:
            raise RuntimeError(f"{code} is a {side} but the signal is {want} — refusing")
        self.log.info("option (manual): %s", code)
        return code

    def pick_option(self, stock_code, direction, spot, cfg):
        """Futu-chain picker (OPRA LV1 → real-time codes + bid/ask)."""
        want = "CALL" if direction == LONG else "PUT"

        # 1) expiry menu
        ret, exp_df = self.qc.get_option_expiration_date(stock_code)
        if ret != RET_OK:
            raise RuntimeError(f"get_option_expiration_date failed: {exp_df}")
        col = next((c for c in ("strike_time", "expiry_date", "expire_date",
                                "strike_date") if c in exp_df.columns), None)
        if col is None:
            raise RuntimeError(f"unexpected expiry columns: {list(exp_df.columns)}")
        today = datetime.now(TZ_NY).strftime("%Y-%m-%d")
        exps = sorted({str(x)[:10] for x in exp_df[col]})
        exps = [e for e in exps if e >= today]
        if not exps:
            raise RuntimeError(f"no expiries >= {today} for {stock_code}")
        ep = cfg.expiry_pick
        if isinstance(ep, str) and len(ep) == 10:
            if ep not in exps:
                raise RuntimeError(f"expiry {ep} unavailable; listed: {exps[:8]}...")
            expiry = ep
        else:
            expiry = exps[min(int(ep), len(exps) - 1)]

        # 2) chain — build 10.12.7208 filters by start/end, never positionally
        try:
            try:
                from futu import IndexOptionType as _IOT
            except ImportError:
                from futu.common.constant import IndexOptionType as _IOT
            ret, chain = self.qc.get_option_chain(
                stock_code, index_option_type=_IOT.NONE, start=expiry, end=expiry)
        except TypeError:  # ancient builds: positional expiry
            ret, chain = self.qc.get_option_chain(stock_code, expiry, expiry)
        except Exception:  # any other failure: bare = ALL expiries
            ret, chain = self.qc.get_option_chain(stock_code)
        if ret != RET_OK or chain is None or not len(chain):
            raise RuntimeError(f"get_option_chain failed: {chain}")

        # bare call returns every expiry → keep only the chosen date
        if "expiry_date" in chain.columns:
            kept = chain[chain["expiry_date"].astype(str).str[:10] == expiry]
            if len(kept):
                chain = kept

        # 3) side filter — tolerate 'CALL'/'QOPTION_CALL'/1/2 encodings
        def _side(x):
            s = str(x).upper()
            if "CALL" in s:
                return "CALL"
            if "PUT" in s:
                return "PUT"
            return {"1": "CALL", "2": "PUT"}.get(s, s)

        df = chain[chain["option_type"].map(_side) == want] \
            .sort_values("strike_price").reset_index(drop=True)
        if not len(df):
            raise RuntimeError(f"no {want} strikes for {stock_code} {expiry}")

        # 4) strike: exact target if given, else ATM ± offset
        if cfg.strike_target is not None:
            sel = int((df["strike_price"] - float(cfg.strike_target)).abs().argmin())
        else:
            atm = int((df["strike_price"] - spot).abs().argmin())
            k = int(cfg.strike_offset) * (1 if direction == LONG else -1)
            sel = min(max(atm + k, 0), len(df) - 1)
            if sel != atm + k:
                self.log.warning("strike offset clamped at edge of chain")
        row = df.iloc[sel]

        code = str(row["code"])
        m = re.match(r"^US\.([A-Z]+)(\d{6})([CP])(\d{8})$", code)
        if m:  # padded OCC leaked in → Futu dialect
            code = f"US.{m.group(1)}{m.group(2)}{m.group(3)}{int(m.group(4))}"

        self.log.info("option pick: %s | %s %s K=%s (spot %.2f, target %s)",
                      code, expiry, want, row["strike_price"], spot,
                      f"{float(cfg.strike_target):.2f}" if cfg.strike_target is not None
                      else f"ATM offset {int(cfg.strike_offset):+d}")
        return code

    # ---- orders ----
    def place(self, code, side, qty, price, otype=OrderType.NORMAL, remark="ob-bot"):
        if self.cfg.dry_run:
            oid = f"DRY-{time.time()}"
            self._fake[oid] = price
            self.log.info("[DRY] %s %s x%s @ %s (%s)", side, code, qty, price, otype)
            return oid
        ret, data = self.tc.place_order(price=float(price), qty=int(qty), code=code,
                                        trd_side=side, order_type=otype,
                                        trd_env=self.cfg.trd_env, remark=remark,
                                        **self._akk())
        if ret != RET_OK:
            raise RuntimeError(f"place_order failed: {data}")
        oid = data.iloc[0]["order_id"]
        self.log.info("order placed: %s %s x%s @ %s id=%s", side, code, qty, price, oid)
        return oid

    def _find_landed_order(self, code, side, qty):
        """Probe today's order list for an order that landed despite a place
        error. Returns order_id (adopt it), "" (verified nothing landed —
        safe to retry), or None (probe unavailable — do NOT retry, fail-safe).
        order_list_query returns today's orders only; one-trade-per-day plus
        no manual account touching makes code+side+qty unique for entries."""
        try:
            ret, df = self.tc.order_list_query(trd_env=self.cfg.trd_env, **self._akk())
        except Exception as e:
            self.log.warning("order-list probe failed: %s", e)
            return None
        if ret != RET_OK:
            return None
        if df is None or df.empty:
            return ""                # clean — no orders today at all
        want_side = str(side).split(".")[-1].upper()
        for _, r in df.iterrows():
            try:
                if str(r.get("code")) != code:
                    continue
                if str(r.get("trd_side")).split(".")[-1].upper() != want_side:
                    continue
                if int(r.get("qty", -1)) != int(qty):
                    continue
                st = str(r.get("order_status", "")).upper()
                if "REJECT" in st or "CANCEL" in st:
                    continue        # dead order — treat as not landed
            except Exception:
                continue
            return r.get("order_id")
        return ""

    def place_entry(self, code, side, qty, price, otype=OrderType.NORMAL, remark="ob-entry"):
        """Entry-only guarded retry. Fail path: probe -> adopt landed order /
        retry once after 30s / raise EntryUnverifiable (probe dead — caller
        blocks the day) / raise RuntimeError (verified nothing landed —
        caller stays SCANNING and retries on the next signal)."""
        try:
            return self.place(code, side, qty, price, otype=otype, remark=remark)
        except Exception as e:
            self.log.warning("entry place failed (%s) — probing for a landed order", e)
        landed = self._find_landed_order(code, side, qty)
        if landed:
            self.log.warning("order landed despite place error — adopting id=%s (no re-place)", landed)
            return landed
        if landed is None:
            self.log.error("order state unverifiable — NOT retrying (fail-safe)")
            raise EntryUnverifiable("place failed and order-list probe unavailable")
        self.log.warning("verified no order landed — transient gateway error, retry once in 30s")
        time.sleep(30)
        try:
            return self.place(code, side, qty, price, otype=otype, remark=remark)
        except Exception as e2:
            self.log.warning("retry place failed (%s) — probing again", e2)
        landed = self._find_landed_order(code, side, qty)
        if landed:
            self.log.warning("retry landed despite place error — adopting id=%s", landed)
            return landed
        if landed is None:
            self.log.error("order state unverifiable after retry — fail-safe")
            raise EntryUnverifiable("retry failed and order-list probe unavailable")
        raise RuntimeError("entry place failed twice — verified no order landed")

    def wait_filled(self, oid, timeout, expect_px=None):
        if self.cfg.dry_run:
            time.sleep(0.2)
            return True, self._fake.get(oid, expect_px)
        t0 = time.time()
        while time.time() - t0 < timeout:
            ret, df = self.tc.order_list_query(trd_env=self.cfg.trd_env, **self._akk())
            if ret == RET_OK and len(df):
                row = df[df["order_id"] == oid]
                if len(row):
                    try:
                        r = row.iloc[0]
                        st = r["order_status"]
                    except Exception as e:
                        self.log.warning("order_list_query shape unexpected (%s); cols=%s",
                                         e, list(df.columns))
                        time.sleep(2)
                        continue
                    if _same(st, OrderStatus.FILLED_ALL):
                        # fill-price column name varies across builds/SIMULATE —
                        # probe known names, skip None/NaN/0, fall back to expect_px
                        px = 0.0
                        for col in ("dealt_avg_price", "filled_avg_price", "fill_avg_price",
                                    "avg_price", "filled_price", "fill_price"):
                            if col in df.columns:
                                try:
                                    v = float(r[col])
                                except (TypeError, ValueError):
                                    continue
                                if v == v and v > 0:  # not NaN, not zero
                                    px = v
                                    break
                        if px <= 0 and expect_px and float(expect_px) > 0:
                            px = float(expect_px)
                            self.log.info("order %s: no fill-price column — using expected %.2f",
                                          oid, px)
                        return True, px
                    if _same(st, OrderStatus.CANCELLED_ALL) or _same(st, OrderStatus.FAILED):
                        self.log.warning("order %s ended as %s", oid, st)
                        return False, None
            time.sleep(2)
        self.log.warning("order %s not filled within %ss", oid, timeout)
        return False, None

    def cancel(self, oid):
        if self.cfg.dry_run or not oid or str(oid).startswith("DRY"):
            return
        try:
            ret, data = self.tc.cancel_order(order_id=oid, trd_env=self.cfg.trd_env,
                                             **self._akk())
            if ret != RET_OK:
                self.log.warning("cancel_order(%s) failed: %s", oid, data)
        except AttributeError:                                # futu-api without cancel_order
            try:
                res = self.tc.modify_order(ModifyOrderOp.CANCEL, oid, 0, 0,
                                           trd_env=self.cfg.trd_env, **self._akk())
                if isinstance(res, tuple) and len(res) >= 2 and res[0] != RET_OK:
                    self.log.warning("modify-cancel(%s) failed: %s", oid, res[1])
            except Exception as e:
                self.log.warning("modify-cancel failed: %s", e)
        except Exception as e:
            self.log.warning("cancel error: %s", e)

    def cancel_and_wait(self, oid, timeout=10.0):
        """Cancel an order and wait until Futu confirms it is no longer
        working (releasing locked contracts before a close or replacement
        sell order). Returns 'CANCELLED', 'FILLED', 'TIMEOUT', or 'UNKNOWN'."""
        if not oid or str(oid).startswith("DRY"):
            return "CANCELLED"
        self.cancel(oid)
        if self.cfg.dry_run or not hasattr(self, "tc") or self.tc is None:
            return "CANCELLED" if self.cfg.dry_run else "UNKNOWN"
        done_cancel = (OrderStatus.CANCELLED_ALL, OrderStatus.CANCELLED_PART,
                       OrderStatus.DELETED, OrderStatus.DISABLED,
                       OrderStatus.FAILED, OrderStatus.SUBMIT_FAILED,
                       OrderStatus.TIMEOUT)
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                ret, df = self.tc.order_list_query(trd_env=self.cfg.trd_env, **self._akk())
            except Exception as e:
                self.log.warning("cancel_and_wait(%s) query failed: %s", oid, e)
                return "UNKNOWN"
            if ret == RET_OK:
                if df is None or not len(df) or "order_id" not in df.columns:
                    return "UNKNOWN"
                row = df[df["order_id"] == oid]
                if not len(row):
                    return "UNKNOWN"
                st = row.iloc[0]["order_status"]
                if _same(st, OrderStatus.FILLED_ALL):
                    return "FILLED"
                if any(_same(st, s) for s in done_cancel):
                    return "CANCELLED"
            time.sleep(0.3)
        self.log.warning("cancel_and_wait(%s): still active after %.1fs", oid, timeout)
        return "TIMEOUT"

    def _position_snapshot(self, code):
        """(qty, avg_cost) from the account; (None, None) if unknown."""
        if self.cfg.dry_run:
            q = self._dry_qty.get(code, 0)
            return q, (self.cfg.dry_run_fill_price if q else None)
        try:
            ret, df = self.tc.position_list_query(trd_env=self.cfg.trd_env, **self._akk())
            if ret == RET_OK and df is not None:
                row = df[df["code"] == code]
                if len(row):
                    r = row.iloc[0]
                    qty = float(r.get("qty", 0) or 0)
                    avg = float(r.get("avg_price", 0) or 0) or float(r.get("cost_price", 0) or 0)
                    return qty, (avg or None)
                return 0.0, None   # account reachable, row absent = definitively flat
        except Exception as e:
            self.log.warning("position query failed: %s", e)
        return None, None

    def position_qty(self, code):
        held, _ = self._position_snapshot(code)
        return held

    # ---- position lifecycle ----
    def open_position(self, stock_code, direction, spot, R=None, cfg=None, place_tp=True):
        cfg = cfg or self.cfg
        # 1) resolve the contract (engine cfg — per-symbol strike/expiry/budget)
        if cfg.option_code:
            opt_code = self._manual_option_code(direction, cfg)
        elif cfg.option_data_source == "yfinance":
            opt_code = self._yod().pick(stock_code, direction, spot)
        else:
            opt_code = self.pick_option(stock_code, direction, spot, cfg)

        # 2) option quotes → sizing. NEVER BLIND BUY (ruling): without a
        # valid two-sided quote we do not place the order at all — skip
        # this bar, stay SCANNING; the sticky confirm re-fires on the next
        # qualifying candle once quotes are back.
        bid = ask = 0.0
        try:
            s = self.snapshot(opt_code)
            bid, ask = float(s["bid_price"]), float(s["ask_price"])
        except Exception as e:
            self.log.warning("option snapshot failed (%s)", e)
        if bid <= 0 or ask <= 0:
            raise NoQuoteSkip(f"no valid option quote (bid {bid:.2f} / ask {ask:.2f}) "
                              f"for {opt_code}")
        # crossed quote (one side of the book is stale): wait and re-check
        # twice; if it never heals, skip this bar — never trade a book we
        # cannot read (ruling: two waits, then next signal)
        for wait_no in (1, 2):
            if bid <= ask:
                break
            self.log.warning("crossed quote for %s (bid %.2f > ask %.2f) — "
                             "wait 5s, re-check %d/2", opt_code, bid, ask, wait_no)
            time.sleep(5)
            try:
                s = self.snapshot(opt_code)
                bid, ask = float(s["bid_price"]), float(s["ask_price"])
            except Exception as e:
                self.log.warning("option snapshot failed (%s)", e)
        if bid <= 0 or ask <= 0:
            raise NoQuoteSkip(f"no valid option quote after crossed-quote re-checks "
                              f"(bid {bid:.2f} / ask {ask:.2f}) for {opt_code}")
        if bid > ask:
            raise NoQuoteSkip(f"crossed quote persisted (bid {bid:.2f} > ask {ask:.2f}) "
                              f"for {opt_code} after 2 re-checks — skipping this bar, "
                              f"staying SCANNING")
        if cfg.budget_per_symbol > 0:
            # strict budget: never exceed it — if one contract costs more
            # than the budget, do not buy at all (no minimum-1 override)
            n = int(cfg.budget_per_symbol // (ask * 100))
            self.log.info("budget %.2f / (%.2f×100) → %d contract(s)",
                          cfg.budget_per_symbol, ask, n)
            if n < 1:
                raise BudgetSkip(f"budget ${cfg.budget_per_symbol:.2f} < one contract "
                                 f"(ask {ask:.2f}×100 = ${ask * 100:.2f}) for {opt_code} "
                                 f"— NOT buying")
        else:
            n = int(cfg.contracts)

        # 3) entry: MARKET immediately (spec: 確認後立刻以市價買入)
        self.log.info("entry MARKET x%d (bid %.2f / ask %.2f)", n, bid, ask)
        entry = None
        oid = self.place_entry(opt_code, TrdSide.BUY, n, 0.0,
                         otype=OrderType.MARKET, remark="ob-entry")
        ok, avg = self.wait_filled(oid, cfg.max_order_wait_sec)
        if not ok:
            self.cancel(oid)
        if cfg.dry_run:
            # dry-run market fill = live ask (realistic paper P/L);
            # no live quote → placeholder dry_run_fill_price
            entry = round(ask, 2) if ask > 0 else round(cfg.dry_run_fill_price, 2)
        elif ok and avg and avg > 0:
            entry = round(avg, 2)
        else:
            held, avg_cost = self._position_snapshot(opt_code)
            if not held:
                self.log.warning("entry order %s did not fill — no position", oid)
                return None
            self.log.warning("entry order %s unconfirmed but position exists (qty=%s) "
                             "— managing it", oid, held)
            entry = round(avg_cost or 0.0, 2)

        if cfg.dry_run:
            self._dry_qty[opt_code] = n
        if entry <= 0:
            self.log.error("cannot determine entry price for %s — reversing", opt_code)
            if cfg.dry_run:
                self._dry_qty[opt_code] = 0
            else:
                self.place(opt_code, TrdSide.SELL, n, 0.0,
                           otype=OrderType.MARKET, remark="ob-reverse")
            return None

        # 4) premium sanity guard (market orders can fill above expectations)
        if cfg.max_premium and entry > cfg.max_premium:
            self.log.warning("premium guard: filled %.2f > max %.2f — reversing",
                             entry, cfg.max_premium)
            if cfg.dry_run:
                self._dry_qty[opt_code] = 0
            else:
                self.place(opt_code, TrdSide.SELL, n, 0.0,
                           otype=OrderType.MARKET, remark="ob-guard")
            return None

        # 5) stock price at the moment of option buy → reference for the 0.4R exit
        entry_spot = None
        try:
            entry_spot = float(self.snapshot(stock_code)["last_price"])
        except Exception:
            pass
        if not entry_spot or entry_spot <= 0:
            entry_spot = float(spot)

        # 6) resting take-profit limit at fill × (1 + tp_pct)
        tp = _tick_round(entry * (1 + cfg.tp_pct))
        tp_oid = (self.place(opt_code, TrdSide.SELL, n, tp, remark="ob-takeprofit")
                  if place_tp else None)
        self.log.info("OPENED %s %s x%d entry=%s tp=%s spot0=%.2f R=%s",
                      direction, opt_code, n, entry,
                      tp if place_tp else f"{tp} (TP rule OFF — not placed)",
                      entry_spot, f"{R:.2f}" if R else "n/a")
        return {"option_code": opt_code, "stock_code": stock_code,
                "direction": direction, "qty": n,
                "entry_price": entry, "tp_price": tp, "tp_order_id": tp_oid,
                "entry_spot": entry_spot, "R": R,
                "opened_at": datetime.now(TZ_NY)}

    def close_position(self, pos, reason=""):
        code, qty = pos["option_code"], int(pos["qty"])
        if pos.get("tp_order_id"):
            st = self.cancel_and_wait(pos["tp_order_id"])  # wait for TP cancel to free contracts
            if st in ("CANCELLED", "FILLED"):
                pos["tp_order_id"] = None
        held = self.position_qty(code)
        if held is not None and held <= 0:
            self.log.info("%s already flat (take-profit likely hit)", code)
            self._dry_qty[code] = 0
            return True
        if self.cfg.dry_run:
            self._dry_qty[code] = 0
            px = None
            try:
                s = self.snapshot(code)
                bid, last = float(s["bid_price"]), float(s["last_price"])
                px = bid if bid > 0 else (last if last > 0 else None)
            except Exception:
                pass
            entry = float(pos.get("entry_price") or 0)
            if px and entry > 0:
                pos["exit_price"] = px
                pnl = (px - entry) * 100 * qty
                self.log.info("[DRY] MARKET close %s x%s @ ~%.2f (%s) | P/L ≈ %+.0f USD "
                              "(%+.1f%% vs entry %.2f)",
                              code, qty, px, reason, pnl, (px / entry - 1) * 100, entry)
            else:
                self.log.info("[DRY] MARKET close %s x%s (%s) — no live option quote, "
                              "P/L unknown", code, qty, reason)
            return True
        qty = int(held) if held else qty
        try:
            try:
                oid = self.place(code, TrdSide.SELL, qty, 0.0,
                                 otype=OrderType.MARKET, remark="ob-exit")
            except Exception as e1:
                if "insufficient" in str(e1).lower():
                    # broker may still be releasing contracts from the cancelled TP
                    time.sleep(1.5)
                    held2 = self.position_qty(code)
                    if held2 is not None and held2 <= 0:
                        self.log.info("%s already flat on retry (take-profit likely hit)", code)
                        return True
                    qty = int(held2) if held2 else qty
                    oid = self.place(code, TrdSide.SELL, qty, 0.0,
                                     otype=OrderType.MARKET, remark="ob-exit")
                else:
                    raise
            ok, avg = self.wait_filled(oid, self.cfg.max_order_wait_sec)
            entry = float(pos.get("entry_price") or 0)
            if ok and avg and entry > 0:
                pos["exit_price"] = float(avg)
                pnl = (float(avg) - entry) * 100 * qty
                self.log.info("CLOSED %s x%s @ %.2f (%s) | P/L %+.0f USD",
                              code, qty, float(avg), reason, pnl)
            if not ok:
                self.log.critical("close order %s not confirmed for %s — "
                                  "CHECK THE ACCOUNT MANUALLY", oid, code)
                return False
            return True
        except Exception as e:
            self.log.critical("market close failed (%s) — CLOSE THE POSITION MANUALLY", e)
            return False

    def close(self):
        for ctx in (self.tc, self.qc):
            try:
                ctx.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- #
#  Per-symbol strategy engine                                                  #
# --------------------------------------------------------------------------- #
class SymbolEngine:
    def __init__(self, cfg: Config, trader: Trader, symbol: str):
        self.cfg, self.trader = cfg, trader
        self.symbol, self.code = symbol, f"US.{symbol}"
        self.log = logging.getLogger(symbol)
        self.warmup = None
        self.H = self.L = self.R = None
        self.range_end = None
        self.confirm_dir, self.confirm_time = None, None
        self.cnt_9 = self.cnt_rng = self.cnt_50 = 0
        self._rule_prev = None
        self._entry_backoff_until = None
        self.position = None
        self.state = "SCANNING"          # SCANNING / LONG / SHORT / DONE
        self.last_bar = pd.Timestamp.min
        self._empty_polls = 0
        self.last_close = None
        self.disabled_reason = None
        self._range_bars = 0
        self.gui_rules = {}
        self.traded_today = False   # one trade per symbol per day
        self.protection_until = None     # protection-window end (fill+60 min)
        self._gate_logged = set()        # rules already logged as HELD this window
        self._protection_expired = False
        self._prefill_skipped = False
        self._lock_logged = False

    def _ensure_warmup(self, now_et):
        if getattr(self, "_spawned_at", None) is None:
            self._spawned_at = datetime.now(TZ_NY)  # engine birthday — backlog boundary
        if self.warmup is None:
            self.warmup = load_warmup(self.trader.qc, self.code, now_et, days=3)
            self.log.info("warm-up loaded: %d bars", len(self.warmup))

    def poll(self, now_et):
        if self.state == "DONE" and self.position is None:
            return
        self._ensure_warmup(now_et)
        if self.position is not None:
            self._check_external_close()
        if self.position is not None:
            tp_oid = self.position.get("tp_order_id")
            if tp_oid and not self._rule("tp"):
                self.trader.cancel(tp_oid)
                self.position["tp_order_id"] = None
                self.log.info("TP rule OFF — resting TP cancelled")
            elif not tp_oid and self._rule("tp") and self.position.get("tp_price"):
                oid = self.trader.place(self.position["option_code"], TrdSide.SELL,
                                        int(self.position["qty"]),
                                        self.position["tp_price"], remark="ob-takeprofit")
                self.position["tp_order_id"] = oid
                self.log.info("TP rule ON — TP %.2f re-armed", self.position["tp_price"])
        today = now_et.strftime("%Y-%m-%d")
        try:
            df_today = fetch_history(self.trader.qc, self.code, today, today)
        except Exception as e:
            self.log.warning("kline fetch failed: %s", e)
            return
        if not len(df_today):
            self._empty_polls += 1
            if self._empty_polls == 1 or self._empty_polls % 30 == 0:
                self.log.warning("today's 1-min bars still empty (poll #%d) — "
                                 "pre-open, or OpenD not serving intraday history",
                                 self._empty_polls)
            return
        self._empty_polls = 0
        full = (pd.concat([self.warmup, df_today]).drop_duplicates("time_key")
                .sort_values("time_key").reset_index(drop=True))
        ind = add_indicators(full, self.cfg)

        open_dt = now_et.replace(hour=9, minute=30, second=0, microsecond=0).replace(tzinfo=None)
        close_dt = now_et.replace(hour=16, minute=0, second=0, microsecond=0).replace(tzinfo=None)
        self.range_end = open_dt + timedelta(minutes=self.cfg.opening_minutes + 1)
        sess = ind[(ind["time_key"] >= open_dt) & (ind["time_key"] <= close_dt)].reset_index(drop=True)
        if not len(sess):
            return
        self.last_close = round(float(sess["close"].iloc[-1]), 3)

        if self.H is None:
            rng = sess[sess["time_key"] < self.range_end]
            if len(rng) >= self.cfg.opening_minutes:
                self.H = float(rng["high"].max())
                self.L = float(rng["low"].min())
                self.R = self.H - self.L
                self._range_bars = self.cfg.opening_minutes
                if self.R <= 0:
                    return self.disable("zero opening range")
                self.log.info("opening range (%dmin): H=%.3f L=%.3f R=%.3f",
                              self.cfg.opening_minutes, self.H, self.L, self.R)
            else:
                self._range_bars = len(rng)
                return

        cutoff = now_et.replace(second=0, microsecond=0).replace(tzinfo=None)
        fresh = sess[(sess["time_key"] <= cutoff) & (sess["time_key"] > self.last_bar)]
        for bar in fresh.itertuples(index=False):
            self.last_bar = bar.time_key
            try:
                self.on_bar(bar, now_et)
            except Exception:
                self.log.exception("bar handling error at %s", bar.time_key)
        # touch-based 0.4R exit (止賺 + 止蝕) — poll level, executes immediately
        # on intrabar touch without waiting for the 1-min candle to close
        if self.position is not None:
            try:
                self._check_r04_live_touch(sess, cutoff)
            except Exception:
                self.log.exception("0.4R live-touch check error")
        # first hour only — after this, manage open positions only, never enter
        ch, cm = map(int, self.cfg.entry_cutoff_hhmm.split(":"))
        if self.state == "SCANNING" and \
           now_et >= now_et.replace(hour=ch, minute=cm, second=0, microsecond=0):
            return self.disable(f"past entry cutoff {self.cfg.entry_cutoff_hhmm}")

    # ------------------------------ state machine ------------------------------ #
    def on_bar(self, bar, now_et):
        t = bar.time_key
        if self.position is not None:
            return self.check_exit(bar)
        if self.state != "SCANNING" or self.H is None or t < self.range_end:
            return

        is_live = (now_et - t.tz_localize(TZ_NY)).total_seconds() <= self.cfg.live_window_min * 60
        # Backlog ruling (user, 2025-11-20): a mid-session spawn replays the
        # day's history to rebuild state (range / confirm / over-extension),
        # but signals that fired BEFORE this engine started are never acted
        # on — only current (post-spawn) signals are actionable.
        spawned = getattr(self, "_spawned_at", None)
        if spawned is not None:
            try:
                backlog_bar = t.tz_localize(TZ_NY) < spawned
            except Exception:
                backlog_bar = False
            if backlog_bar:
                if not getattr(self, "_backlog_logged", False):
                    self._backlog_logged = True
                    self.log.info("backlog bars before engine start (%s) replayed for "
                                  "state only — signals from before spawn are not "
                                  "actionable (ruling: current signals only)",
                                  spawned.strftime("%H:%M:%S"))
                is_live = False
        o, h, l, c = bar.open, bar.high, bar.low, bar.close
        H, L, R = self.H, self.L, self.R

        # one-time log: trigger prices for both sides (strike picked at entry)
        if not self._lock_logged:
            self._lock_logged = True
            self.log.info("range locked — CALL trigger %.3f / PUT trigger %.3f "
                          "(nearest strike auto-picked at entry%s)",
                          H + self.cfg.trigger_frac * R, L - self.cfg.trigger_frac * R,
                          "; GUI pin overrides" if self.cfg.strike_target is not None else "")

        # over-extension (0.5R band, stock 1-min candles, CLOSE basis, strict):
        # ANY candle beyond the band abandons the symbol for the day
        if c > H + self.cfg.abort_frac * R:
            return self.disable(f"over-extended: close {c} > H+0.5R")
        if c < L - self.cfg.abort_frac * R:
            return self.disable(f"over-extended: close {c} < L-0.5R")

        # A) breakout rule: confirmation (an EARLIER candle) + trigger candle.
        #    Sticky: intervening candles do NOT reset the setup. The trigger
        #    candle must be a LATER candle than the confirmation candle.
        if is_live and self.cfg.buy_rule_breakout and \
                self.confirm_dir and t > self.confirm_time:
            trig = False
            if self.confirm_dir == LONG:
                trig = c > o and c >= H + self.cfg.trigger_frac * R and c >= (h + l) / 2
                if trig and (not self.cfg.buy_rule_ma or self._trend_ok(bar, LONG)):
                    return self._enter(LONG, bar)
            else:
                trig = c < o and c <= L - self.cfg.trigger_frac * R and c <= (h + l) / 2
                if trig and (not self.cfg.buy_rule_ma or self._trend_ok(bar, SHORT)):
                    return self._enter(SHORT, bar)
            if not trig:
                lvl = (self.H + self.cfg.trigger_frac * self.R) if self.confirm_dir == LONG \
                    else (self.L - self.cfg.trigger_frac * self.R)
                self.log.info("%s armed (confirm %s) — trigger not met: close %.3f vs "
                              "level %.3f (H=%.3f L=%.3f R=%.3f mid=%.3f, %s candle)",
                              "LONG" if self.confirm_dir == LONG else "SHORT",
                              self.confirm_time.strftime("%H:%M"), c, lvl,
                              self.H, self.L, self.R, (h + l) / 2,
                              "bullish" if c > o else "bearish")

        # B) trend rule alone (only when the breakout rule is unticked)
        if is_live and not self.cfg.buy_rule_breakout and self.cfg.buy_rule_ma:
            if self._trend_ok(bar, LONG, quiet=True):
                return self._enter(LONG, bar)
            if self._trend_ok(bar, SHORT, quiet=True):
                return self._enter(SHORT, bar)

        # C) sticky confirmation maintenance (close-basis, >=/<= boundaries)
        self._update_confirmation(bar)

    def _update_confirmation(self, bar):
        """User-spec confirmation (2026-11-30): a POSITIVE close above H arms
        LONG, a NEGATIVE close below L arms SHORT, and a close back inside
        voids the armed direction — the first candle must be found again."""
        c, o, H, L = bar.close, bar.open, self.H, self.L
        if c >= H and c > o:
            _fresh = self.confirm_dir != LONG
            self.confirm_dir, self.confirm_time = LONG, bar.time_key
            if _fresh:
                self.log.info("LONG confirmed — bullish close %.3f >= H %.3f; "
                              "waiting for a later trigger candle", c, H)
        elif c <= L and c < o:
            _fresh = self.confirm_dir != SHORT
            self.confirm_dir, self.confirm_time = SHORT, bar.time_key
            if _fresh:
                self.log.info("SHORT confirmed — bearish close %.3f <= L %.3f; "
                              "waiting for a later trigger candle", c, L)
        elif self.confirm_dir == LONG and c < H:
            self.confirm_dir, self.confirm_time = None, None
            self.log.info("confirm voided — close back below H (%.3f); "
                          "re-arm needs a new positive close above H", c)
        elif self.confirm_dir == SHORT and c > L:
            self.confirm_dir, self.confirm_time = None, None
            self.log.info("confirm voided — close back above L (%.3f); "
                          "re-arm needs a new negative close below L", c)

    def _trend_ok(self, bar, direction, quiet=False):
        pairs = [("9EMA", bar.ema9), ("21EMA", bar.ema21), ("200EMA", bar.ema200),
                 ("50MA", bar.ma50), ("100MA", bar.ma100), ("250MA", bar.ma250)]
        if any(pd.isna(v) for _, v in pairs):
            if not quiet:
                self.log.info("indicators not ready (NaN) — skip")
            return False
        ok = all(bar.close > v for _, v in pairs) if direction == LONG \
            else all(bar.close < v for _, v in pairs)
        if not ok and not quiet:
            self.log.info("trend filter blocks %s: close=%.2f vs %s", direction,
                          bar.close, ", ".join(f"{n}={v:.2f}" for n, v in pairs))
        return ok

    def _enter(self, direction, bar):
        if getattr(self, "_entry_backoff_until", None) is not None:
            if datetime.now() < self._entry_backoff_until:
                return None              # recent entry failure — cooling down
            self._entry_backoff_until = None
        if self.traded_today:
            self.log.info("%s %s signal ignored — already traded today "
                          "(one trade per day)", self.code, direction)
            return
        if self.cfg.only_side != "BOTH" and \
                (self.cfg.only_side == "CALL") != (direction == LONG):
            self.log.info("signal %s ignored (only_side=%s)", direction, self.cfg.only_side)
            return
        self.log.info("*** %s ENTRY signal at %s (close %.3f) ***",
                      direction, bar.time_key, bar.close)

        # strike selection: GUI pin overrides; otherwise nearest strike to
        # H + strike_target_frac*R (CALL) / L - strike_target_frac*R (PUT)
        cfg = self.cfg
        if cfg.option_code:
            pass  # manual code — used as-is
        else:
            if cfg.strike_target is None and self.H is not None and self.R:
                tgt = (self.H + self.cfg.strike_target_frac * self.R if direction == LONG
                       else self.L - self.cfg.strike_target_frac * self.R)
                cfg = replace(cfg, strike_target=float(tgt))
                self.log.info("auto strike target %.3f (%s, %.1fR off range edge) — "
                              "nearest strike picked at entry", tgt,
                              "CALL" if direction == LONG else "PUT",
                              self.cfg.strike_target_frac)
            try:
                opt_code = self.trader.pick_option(self.code, direction,
                                                   float(bar.close), cfg)
            except Exception as e:
                self.log.warning("option resolve failed (%s) — signal SKIPPED, "
                                 "staying SCANNING for the next trigger", e)
                return  # never fall back to ATM
            cfg = replace(cfg, option_code=opt_code)

        try:
            kw = {"R": self.R, "cfg": cfg}
            if not self._rule("tp"):
                kw["place_tp"] = False
            pos = self.trader.open_position(self.code, direction, float(bar.close), **kw)
            if pos:
                self.traded_today = True
        except NoQuoteSkip as e:
            self.log.info("entry skipped: %s — staying SCANNING for the next signal bar", e)
            return None
        except EntryUnverifiable as e:
            self.log.error("entry failed: %s — symbol blocked for today (fail-safe)", e)
            return self.disable("entry unverifiable")
        except Exception as e:
            self.log.error("entry failed: %s — staying SCANNING, next signal retries", e)
            self._entry_backoff_until = datetime.now() + timedelta(seconds=90)
            return None
        if pos is None:
            return self.disable("entry order not filled in time")
        self.position, self.state = pos, direction
        self.cnt_9 = self.cnt_rng = self.cnt_50 = 0
        self.position["trig_close"] = float(bar.close)   # r6 close-basis reference
        self._rule_prev = None
        # protection window: fill → fill+60 min — rules 2–6 profit-side only (see _window_allows)
        self.protection_until = datetime.now() + timedelta(minutes=60)
        self._gate_logged = set()
        self._protection_expired = False
        self._prefill_skipped = False
        try:
            end_et = (self.position["opened_at"] + timedelta(minutes=60)).strftime("%H:%M:%S")
        except Exception:
            end_et = self.protection_until.strftime("%H:%M:%S")
        self.log.info("protection window until %s ET — first 60 min: rules "
                      "1–6 profit-side only; Range×2 fires both ways from minute 0; "
                      "manual/12:00 always OK", end_et)

    # --------------------------------- exits ----------------------------------- #
    def _rule(self, key):
        return bool(self.gui_rules.get(key, True))

    def _in_protection_window(self):
        pu = getattr(self, "protection_until", None)
        if pu is None:
            return False
        try:
            in_win = datetime.now() < pu
        except TypeError:
            try:
                in_win = not (datetime.now(TZ_NY) >= pu)
            except Exception:
                in_win = True
        except Exception:
            in_win = True
        if not in_win and not getattr(self, "_protection_expired", False):
            self._protection_expired = True
            self.log.info("protection window expired — all rules now fire "
                          "both ways (profit or loss)")
        return in_win

    def _eval_r04_touch(self, hi, lo):
        """Rule 6 — 0.4R touch-basis (止賺 + 止蝕): exit whenever the stock
        price touches ±0.4R vs trigger-candle close (or entry_spot fallback).
        Favorable side rides _window_allows (profit-only in-window, both ways
        after); adverse side is frozen in-window and fires once the window ends."""
        if self.position is None or self.state not in (LONG, SHORT):
            return
        if not self._rule("r04") or self.cfg.underlying_exit_r <= 0:
            return
        pos = self.position
        ref = pos.get("trig_close") or pos.get("entry_spot")
        r_val = pos.get("R")
        if not ref or not r_val:
            return
        ref_f = float(ref)
        thr = float(r_val) * self.cfg.underlying_exit_r
        r_tag = f"{self.cfg.underlying_exit_r:g}R"
        ref_lbl = "trig-close" if pos.get("trig_close") else "entry-spot"
        up_lvl = ref_f + thr - 1e-9
        dn_lvl = ref_f - thr + 1e-9
        if pos["direction"] == LONG:
            if hi is not None and float(hi) >= up_lvl:           # favorable (止賺) — CALL
                reason = ("stock touched %.2f vs %s %.2f +%.2f (%s)"
                          % (float(hi), ref_lbl, ref_f, thr, r_tag))
                if self._window_allows("r04", reason):
                    return self._close(reason)
            if self.position is not None and lo is not None and float(lo) <= dn_lvl:  # adverse (止蝕) — CALL
                reason = ("stock touched %.2f vs %s %.2f -%.2f (%s)"
                          % (float(lo), ref_lbl, ref_f, thr, r_tag))
                if not self._in_protection_window():
                    return self._close(reason)
                self._log_block_once(
                    "r04:adv",
                    f"{reason} — HELD ({r_tag} adverse frozen in-window)")
        else:
            if lo is not None and float(lo) <= dn_lvl:           # favorable (止賺) — PUT
                reason = ("stock touched %.2f vs %s %.2f -%.2f (%s)"
                          % (float(lo), ref_lbl, ref_f, thr, r_tag))
                if self._window_allows("r04", reason):
                    return self._close(reason)
            if self.position is not None and hi is not None and float(hi) >= up_lvl:  # adverse (止蝕) — PUT
                reason = ("stock touched %.2f vs %s %.2f +%.2f (%s)"
                          % (float(hi), ref_lbl, ref_f, thr, r_tag))
                if not self._in_protection_window():
                    return self._close(reason)
                self._log_block_once(
                    "r04:adv",
                    f"{reason} — HELD ({r_tag} adverse frozen in-window)")

    def _check_r04_live_touch(self, sess=None, cutoff=None):
        """Intrabar 0.4R touch check run on every poll (every 10s), so a touch
        executes immediately without waiting for the 1-min candle to close."""
        if self.position is None or self.state not in (LONG, SHORT):
            return
        if not self._rule("r04") or self.cfg.underlying_exit_r <= 0:
            return
        # (a) live stock quote (real-time touch right now)
        px = None
        try:
            s = self.trader.snapshot(self.code)
            v = float(s["last_price"]) if s is not None else 0.0
            if v > 0:
                px = v
        except Exception:
            px = None
        if px is not None:
            self._eval_r04_touch(px, px)
            if self.position is None:
                return
        # (b) currently forming 1-min bar in sess (if strictly post-fill), in
        # case price touched between 10s snapshots within the current minute
        if sess is not None and cutoff is not None and len(sess):
            try:
                fill_at = self.position["opened_at"].replace(tzinfo=None)
                forming = sess[(sess["time_key"] > cutoff)
                               & (sess["time_key"] - timedelta(minutes=1) >= fill_at)]
                if len(forming):
                    self._eval_r04_touch(float(forming["high"].max()),
                                         float(forming["low"].min()))
            except Exception:
                pass

    def check_exit(self, bar):
        pos = self.position
        held = self.trader.position_qty(pos["option_code"])
        if held is not None and held <= 0:
            try:
                _age = (datetime.now(TZ_NY) - pos.get("opened_at")).total_seconds()
            except TypeError:
                _age = 99999  # naive opened_at (harness fixtures) - gate off
            if _age < 60:
                return  # fresh fill - account may lag; poll-top check re-decides next poll
            self.log.info("position already closed (take-profit hit?)")
            self._log_tp_fill_close()
            return self._after_close("take-profit hit while monitoring")
        # Ruling B (user, 2025-11-20): exit rules evaluate only bars CLOSED
        # after the entry fill — pre-fill history never feeds counters or
        # MA/touch checks. Manual FLATTEN / LIMIT and 12:00 flat are command
        # paths, not bar paths — unaffected.
        try:
            fill_at = pos["opened_at"].replace(tzinfo=None)
            try:
                bar_close = pd.Timestamp(bar.time_key)
            except Exception:
                bar_close = datetime.strptime(str(bar.time_key)[:19],
                                              "%Y-%m-%d %H:%M:%S")
            prefill = bar_close <= fill_at
        except Exception:
            prefill = False
        if prefill:
            if not getattr(self, "_prefill_skipped", False):
                self._prefill_skipped = True
                self.log.info("pre-fill bar %s — closed before the entry fill; skipped "
                              "for exit rules (ruling B: counters start post-fill)",
                              bar.time_key)
            return
        o, c, d = bar.open, bar.close, pos["direction"]
        # ⑦ timely arming notice: fires on the first evaluated bar after the
        # window ends. Shared flag with _window_allows — no duplicate line,
        # rule behaviour unchanged.
        pu = getattr(self, "protection_until", None)
        if pu is not None and not getattr(self, "_protection_expired", False):
            expired = None
            try:
                expired = not (datetime.now() < pu)          # same form as _window_allows
            except TypeError:
                try:
                    expired = datetime.now(TZ_NY) >= pu      # aware fallback
                except Exception:
                    expired = None
            except Exception:
                expired = None
            if expired:
                self._protection_expired = True
                self.log.info("protection window expired — all rules now fire "
                              "both ways (profit or loss)")

        # Re-arm guard (edge fix): count-rules (9EMA x2 / 50MA x1 / Range x2)
        # only trust closes gathered while the rule stays ticked. Any tick
        # change clears that rule's counter, so un-tick + re-tick
        # mid-position starts from zero — no stale-count immediate fire.
        cur = {k: self._rule(k) for k in ("ema9", "ma50", "range")}
        prev = getattr(self, "_rule_prev", None)
        if prev is None:
            self._rule_prev = cur
        else:
            for k in ("ema9", "ma50", "range"):
                if cur[k] != prev[k]:
                    if k == "ema9":
                        self.cnt_9 = 0
                    elif k == "ma50":
                        self.cnt_50 = 0
                    else:
                        self.cnt_rng = 0
                    self.log.info(f"{k} rule re-armed — counter reset, needs 2 fresh closes")
            self._rule_prev = cur

        # Exit domains (user ruling 2025-12-08): rules 2–6 ride the unified
        # window gate (_window_allows) — profit-only in-window, fires both
        # ways after; rule 7 Range×2 is ungated — fires both ways from
        # minute 0; rule 6 (0.4R) judges the STOCK close vs the trigger
        # close; rule 8 manual/12:00 bypasses everything.
        if d == LONG:
            bear = c < o
            if self._rule("ema21") and bear and c < bar.ema21:
                if self._window_allows("ema21", "bearish close below 21EMA"):
                    return self._close("bearish close below 21EMA")
            # rule 4 — ONE bearish close below 50MA (user spec 2026-11-30);
            # profit-only in-window, fires both ways after
            if self._rule("ma50") and bear and c < bar.ma50:
                if self._window_allows("ma50", "bearish close below 50MA"):
                    return self._close("bearish close below 50MA")
            # rule 5
            if self._rule("ma100") and bear and c < bar.ma100:
                if self._window_allows("ma100", "bearish close below 100MA"):
                    return self._close("bearish close below 100MA")
            # rule 4a
            if self._rule("ma30") and bear and c < bar.ma30:
                if self._window_allows("ma30", "bearish close below 30MA"):
                    return self._close("bearish close below 30MA")
            # rule 2 — cumulative
            if self._rule("ema9") and bear and c < bar.ema9:
                self.cnt_9 += 1
            elif self._rule("ema9") and c > o and c > bar.ema9 and self.cnt_9:
                self.cnt_9 = 0
                self.log.info("9EMA counter reset — bullish close above 9EMA (%.3f); "
                              "next bearish close starts count 1", c)
            if self._rule("ema9") and self.cnt_9 >= 2:
                if self._window_allows("ema9", "2 bearish closes below 9EMA"):
                    return self._close("2 bearish closes below 9EMA")
            # item 7 — CUMULATIVE vs the FIXED 5/7/10-min opening range
            # (09:30–09:35/37/40, locked at open, never rolling). Counts
            # EXEMPT from the window (final ruling): counts + fires both ways from minute 0.
            if self._rule("range") and bear and c < self.L:
                self.cnt_rng += 1
            elif self._rule("range") and c > o and c > self.L and self.cnt_rng:
                self.cnt_rng = 0
                self.log.info("range counter reset — bullish close above opening low (%.3f); "
                              "next bearish close starts count 1", c)
            if self._rule("range") and self.cnt_rng >= 2:
                return self._close("2 bearish closes below opening low")
            # rule 6 — 0.4R touch-basis (止賺 + 止蝕): stock high/low touching
            # ±0.4R vs trigger-candle close (or entry_spot fallback)
            self._eval_r04_touch(bar.high, bar.low)
        else:
            bull = c > o
            if self._rule("ema21") and bull and c > bar.ema21:
                if self._window_allows("ema21", "bullish close above 21EMA"):
                    return self._close("bullish close above 21EMA")
            if self._rule("ma50") and bull and c > bar.ma50:
                if self._window_allows("ma50", "bullish close above 50MA"):
                    return self._close("bullish close above 50MA")
            if self._rule("ma100") and bull and c > bar.ma100:
                if self._window_allows("ma100", "bullish close above 100MA"):
                    return self._close("bullish close above 100MA")
            if self._rule("ma30") and bull and c > bar.ma30:
                if self._window_allows("ma30", "bullish close above 30MA"):
                    return self._close("bullish close above 30MA")
            if self._rule("ema9") and bull and c > bar.ema9:
                self.cnt_9 += 1
            elif self._rule("ema9") and c < o and c < bar.ema9 and self.cnt_9:
                self.cnt_9 = 0
                self.log.info("9EMA counter reset — bearish close below 9EMA (%.3f); "
                              "next bullish close starts count 1", c)
            if self._rule("ema9") and self.cnt_9 >= 2:
                if self._window_allows("ema9", "2 bullish closes above 9EMA"):
                    return self._close("2 bullish closes above 9EMA")
            if self._rule("range") and bull and c > self.H:
                self.cnt_rng += 1
            elif self._rule("range") and c < o and c < self.H and self.cnt_rng:
                self.cnt_rng = 0
                self.log.info("range counter reset — bearish close below opening high (%.3f); "
                              "next bullish close starts count 1", c)
            if self._rule("range") and self.cnt_rng >= 2:
                return self._close("2 bullish closes above opening high")
            # rule 6 — 0.4R touch-basis mirror (PUT): stock low/high touching
            # ±0.4R vs trigger-candle close (or entry_spot fallback)
            self._eval_r04_touch(bar.high, bar.low)

    def _close(self, reason):
        self.log.info("*** EXIT: %s ***", reason)
        ok = True
        try:
            res = self.trader.close_position(self.position, reason)
            if res is False:
                ok = False
        except Exception as e:
            self.log.error("closing failed (%s) — CHECK THE ACCOUNT MANUALLY", e)
        if ok:
            self._after_close(reason)
        else:
            self.log.error("%s close NOT confirmed — keeping position open in monitor "
                           "so you can retry FLATTEN", self.code)

    # ── protection window (first 60 min after fill) ──────────────────────
    def _current_exit_price(self):
        """Best realizable price now: bid, falling back to last trade."""
        try:
            s = self.trader.snapshot(self.position["option_code"])
            bid, last = float(s["bid_price"]), float(s["last_price"])
            if bid > 0:
                return bid
            if last > 0:
                return last
        except Exception:
            pass
        return None

    def _log_block_once(self, key, msg):
        if key not in self._gate_logged:
            self._gate_logged.add(key)
            self.log.info(msg)

    def _window_allows(self, key, reason):
        """Unified window gate (user ruling 2025-12-08; rules 2–6). During the
        protection window (fill → fill+60 min) a rule may only realize a
        PROFIT: exit price > entry → fire; break-even → hold & monitor;
        loss → held (logged once per rule); no live quote → held (logged).
        After the window the gate is open: the rule fires both ways (profit
        or loss). Counters keep counting while held."""
        pu = self.protection_until
        if pu is None:
            return True                     # harness idiom / no window
        in_win = True
        try:
            in_win = datetime.now() < pu
        except TypeError:
            try:
                in_win = not (datetime.now(TZ_NY) >= pu)   # aware fallback
            except Exception:
                in_win = True
        except Exception:
            in_win = True
        if not in_win:
            return True                     # after-window — fires both ways
        pos = self.position or {}
        entry = float(pos.get("entry_price") or 0)
        if entry <= 0:
            return True                     # nothing to measure against
        px = self._current_exit_price()
        if px is None:
            self._log_block_once(key, f"{reason} — HELD (no live option quote)")
            return False
        diff = px - entry
        if diff > 0.001:  # sub-tick tolerance (tick = 0.01)
            return True                     # 止賺 — allowed
        if diff >= -0.001:
            why = f"break-even {px:.2f} == entry — hold & monitor"
        else:
            why = f"loss {px:.2f} < entry {entry:.2f}"
        self._log_block_once(key, f"{reason} — HELD ({why})")
        return False

    def protection_until_str(self):
        try:
            return (self.position["opened_at"] + timedelta(minutes=60)).strftime("%H:%M:%S")
        except Exception:
            return "?"

    def _log_tp_fill_close(self):
        pos = self.position or {}
        oid = pos.get("tp_order_id")
        if not oid:
            self.log.info("TP order id unavailable — closed while monitoring; see order list")
            return
        px, dq = self.trader.tp_fill_info(oid)
        entry = float(pos.get("entry_price") or 0)
        n = int(dq or pos.get("qty") or 0)
        if px and px > 0 and entry > 0 and n > 0:
            pos["exit_price"] = px
            pl = round((px - entry) * n * 100)
            self.log.info("CLOSED %s x%d @ %.2f (take-profit filled while monitoring) "
                          "| P/L %s%d USD", pos.get("option_code"), n, px,
                          "+" if pl >= 0 else "", pl)
        else:
            self.log.info("TP order %s fill details unavailable — see order list", oid)

    def _check_external_close(self):
        """User ruling: a position closed OUTSIDE the bot (manual close in the
        Futu app) must not be re-managed — cancel the resting TP, mark DONE,
        never send another sell order. Partial manual close: resize + re-arm.
        Runs at the top of poll(), BEFORE the TP re-arm block, so a manual
        close can never trigger a fresh SELL."""
        if getattr(self.cfg, "dry_run", False):
            return  # dry mode: nothing rests in any account — nothing to detect
        pos = self.position or {}
        code = pos.get("option_code")
        if not code:
            return
        try:
            held = self.trader.position_qty(code)
        except Exception as e:
            self._log_block_once("extclose:err",
                                 "external-close check failed: %s" % e)
            return
        if held is None or held < 0:
            return
        qty = int(pos.get("qty") or 0)
        if held == 0:
            try:
                age = (datetime.now(TZ_NY) - pos.get("opened_at")).total_seconds()
            except Exception:
                age = 9999
            if age < 60:
                return  # fresh fill — account snapshot can lag; re-check next poll
            tp_oid = pos.get("tp_order_id")
            px, dq = self.trader.tp_fill_info(tp_oid) if tp_oid else (None, None)
            if px and dq and dq > 0:
                # the resting TP order itself filled — that IS the exit
                self.log.info("%s flat — TP order filled on the account (%.2f x%s)",
                              code, px, dq)
                self._log_tp_fill_close()
                return self._after_close("take-profit hit while monitoring")
            self.log.info("%s flat with no TP fill — closed OUTSIDE the bot; "
                          "cancelling TP and standing down", code)
            if tp_oid:
                try:
                    self.trader.cancel(pos.pop("tp_order_id"))
                except Exception as e:
                    self.log.warning("TP cancel after external close failed: %s", e)
            self._after_close("closed outside the bot (manual)")
        elif 0 < held < qty:
            self.log.info("account holds %d/%d of %s — partial manual close; "
                          "TP cancelled and re-armed at the new size",
                          held, qty, code)
            pos["qty"] = held
            if pos.get("tp_order_id"):
                try:
                    self.trader.cancel(pos.pop("tp_order_id"))
                except Exception as e:
                    self.log.warning("TP cancel after partial close failed: %s", e)

    def _append_history(self, pos, entry, exit_px, reason):
        """Request B: every close appends one line to trade_history.jsonl —
        the GUI 10-day log reads this file."""
        if getattr(self.cfg, "dry_run", False):
            return  # dry/harness mode - never write into the history file
        try:
            import json as _json
            import os as _os
            _now = datetime.now(TZ_NY)
            _path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                                  "trade_history.jsonl")
            _rec = {"date": _now.strftime("%Y-%m-%d"),
                    "time_et": _now.strftime("%H:%M:%S"),
                    "symbol": self.code,
                    "option": pos.get("option_code"),
                    "qty": pos.get("qty"),
                    "entry": entry or None,
                    "exit": exit_px,
                    "pnl_pct": (round((float(exit_px) / entry - 1) * 100, 2)
                                if (entry and exit_px) else None),
                    "reason": reason or "",
                    "mode": "dry" if self.cfg.dry_run else "live"}
            with open(_path, "a", encoding="utf-8") as _f:
                _f.write(_json.dumps(_rec, ensure_ascii=False) + "\n")
        except Exception as e:
            self.log.warning("history append failed: %s", e)

    def _after_close(self, reason=""):
        _pos = self.position or {}
        _entry = float(_pos.get("entry_price") or 0)
        _px = _pos.get("exit_price")
        if _entry > 0 and _px:
            self.last_exit_pct = (float(_px) / _entry - 1) * 100
        self._append_history(_pos, _entry, _px, reason)
        self.position = None  # stop touch/exit/TP monitors from re-firing
        self.state = "DONE"
        self.log.info("%s position closed (%s) — DONE, no more entries today",
                      self.code, reason)

    def eod_flat(self):
        if self.position is not None:
            self.log.info("hard flat at %s", self.cfg.eod_flat_hhmm)
            ok = True
            try:
                res = self.trader.close_position(self.position, "EOD")
                if res is False:
                    ok = False
            except Exception as e:
                self.log.error("EOD close failed: %s", e)
            if ok:
                self._after_close("EOD hard flat (%s)" % self.cfg.eod_flat_hhmm)
            else:
                self.log.error("%s EOD close NOT confirmed — keeping position visible in monitor "
                               "so you can FLATTEN manually", self.code)
        self.state = "DONE"

    def disable(self, reason):
        if self.position is None:
            self.state = "DONE"
        self.disabled_reason = reason
        self.log.warning("no more trades today: %s", reason)

    def status_line(self):
        if self.position is not None:
            p = self.position
            book = (f"pos: {p['direction']} {p['option_code']} x{p['qty']} "
                    f"entry={p['entry_price']} tp={p['tp_price']} "
                    f"spot0={p.get('entry_spot', 0):.2f}")
        else:
            book = "flat"
        if self.H is None:
            rng = f"range: {self._range_bars}/{self.cfg.opening_minutes} bars"
            trigs = ""
        else:
            rng = f"H={self.H:.3f} L={self.L:.3f} R={self.R:.3f}"
            trigs = (f" | triggers ↑{self.H + self.cfg.trigger_frac * self.R:.3f}"
                     f" ↓{self.L - self.cfg.trigger_frac * self.R:.3f}")
        armed = ""
        if self.state == "SCANNING" and self.confirm_dir:
            armed = f" | armed: {self.confirm_dir} since {self.confirm_time.strftime('%H:%M')}"
        last = (self.last_bar.strftime("%H:%M")
                if self.last_bar.year > 1900 else "—")
        stopped = f" | stopped: {self.disabled_reason}" if self.disabled_reason else ""
        return (f"[{self.symbol}] {self.state:<8} | {book} | {rng}{trigs}{armed} "
                f"| close={self.last_close if self.last_close is not None else '—'} "
                f"| last bar {last}{stopped}")


# --------------------------------------------------------------------------- #
#  CLI                                                                         #
# --------------------------------------------------------------------------- #
def parse_args():
    import argparse
    p = argparse.ArgumentParser(description="Futu ORB options bot")
    p.add_argument("--symbols", help="comma list, e.g. AAPL,TSLA")
    p.add_argument("--expiry", help="index (0=nearest, 1=next, ...) or YYYY-MM-DD")
    p.add_argument("--strike-offset", type=int, help="0=ATM, +N=OTM, -N=ITM")
    p.add_argument("--option-code", help="trade exactly this, e.g. US.AAPL261113C00235000")
    p.add_argument("--only-side", choices=("CALL", "PUT", "BOTH"))
    p.add_argument("--tp", type=float,
                   help="take-profit as a fraction of fill, e.g. 0.28 = +28 percent")
    p.add_argument("--budget", type=float,
                   help="投入金額 per symbol in USD; converted to contracts at the entry ask")
    p.add_argument("--list-expiries", metavar="SYMBOL",
                   help="print available expiries for SYMBOL and exit")
    p.add_argument("--no-dry-run", action="store_true", help="actually send orders (SIM env)")
    return p.parse_args()


def list_expiries(cfg, symbol):
    code = f"US.{symbol}"
    today = datetime.now(TZ_NY).strftime("%Y-%m-%d")
    if cfg.option_data_source == "yfinance":
        if yf is None:
            raise SystemExit("yfinance not installed — run: uv add yfinance")
        try:
            exps = YOptionData(cfg).expiries(code)
        except Exception as e:
            raise SystemExit(f"yfinance failed for {symbol}: {e}")
        if not exps:
            raise SystemExit(f"no expiries found for {symbol}")
        for i, e in enumerate(exps):
            print(f"{i}: {e}{'   <-- 0DTE' if e == today else ''}")
        return
    # futu path (OPRA LV1)
    qc = OpenQuoteContext(cfg.host, cfg.port)
    ret, df = qc.get_option_expiration_date(code)
    qc.close()
    if ret != RET_OK:
        if "權限" in str(df) or "permission" in str(df).lower():
            raise SystemExit("No US option quote permission on this OpenD account.\n"
                             "Either grant the pack, or keep option_data_source='yfinance'.\n"
                             f"Raw error: {df}")
        raise SystemExit(df)
    col = next((c for c in ("strike_time", "expiry_date", "expire_date", "strike_date")
                if c in df.columns), None)
    if col is None:
        raise SystemExit(f"unexpected expiry columns: {list(df.columns)}")
    for i, e in enumerate(sorted({str(x)[:10] for x in df[col]})):
        print(f"{i}: {e}{'   <-- 0DTE' if e == today else ''}")


# --------------------------------------------------------------------------- #
#  Main loop                                                                   #
# --------------------------------------------------------------------------- #
def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)-8s %(message)s",
                        datefmt="%H:%M:%S")
    cfg = Config()
    a = parse_args()
    if a.list_expiries:
        list_expiries(cfg, a.list_expiries)
        return
    if a.symbols:
        cfg.symbols = tuple(s.strip().upper() for s in a.symbols.split(","))
    if a.expiry:
        cfg.expiry_pick = a.expiry if len(a.expiry) == 10 else int(a.expiry)
    if a.strike_offset is not None:
        cfg.strike_offset = a.strike_offset
    if a.option_code:
        cfg.option_code = a.option_code
    if a.only_side:
        cfg.only_side = a.only_side
    if a.tp is not None:
        cfg.tp_pct = a.tp
    if a.budget is not None:
        cfg.budget_per_symbol = a.budget
    if a.no_dry_run:
        cfg.dry_run = False
    trader = Trader(cfg)
    engines = [SymbolEngine(cfg, trader, s) for s in cfg.symbols]
    log = logging.getLogger("main")
    log.info("started | symbols=%s opening=%dmin tp=%.0f%% budget=%s exitR=%.1f "
             "cutoff=%s flat=%s env=%s dry_run=%s optsrc=%s",
             cfg.symbols, cfg.opening_minutes, cfg.tp_pct * 100,
             (f"${cfg.budget_per_symbol:.0f}/sym" if cfg.budget_per_symbol > 0
              else "off (fixed contracts)"),
             cfg.underlying_exit_r, cfg.entry_cutoff_hhmm,
             cfg.eod_flat_hhmm, cfg.trd_env, cfg.dry_run, cfg.option_data_source)
    h, m = map(int, cfg.eod_flat_hhmm.split(":"))
    eh, em = map(int, cfg.session_end.split(":"))
    last_beat = time.monotonic()
    weekend_logged_for = None
    try:
        while True:
            now = datetime.now(TZ_NY)
            if now.weekday() >= 5:
                if weekend_logged_for != now.date():
                    log.info("weekend — idling (US market closed)")
                    weekend_logged_for = now.date()
                time.sleep(300)
                continue
            open_dt = now.replace(hour=9, minute=30, second=0, microsecond=0)
            eod_dt = now.replace(hour=h, minute=m, second=0, microsecond=0)
            end_dt = now.replace(hour=eh, minute=em, second=0, microsecond=0)
            if now < open_dt:
                remain = int((open_dt - now).total_seconds())
                if remain > 90:
                    log.info("pre-open: US session starts 09:30 ET (in ~%d min) — waiting",
                             remain // 60)
                time.sleep(max(1, remain - 5))
                continue
            if now >= end_dt:
                break
            for eng in engines:
                try:
                    eng.poll(now)
                except Exception:
                    eng.log.exception("poll error")
            if cfg.heartbeat_min and time.monotonic() - last_beat >= cfg.heartbeat_min * 60:
                log.info("-- heartbeat | %s ET --", now.strftime("%H:%M:%S"))
                for eng in engines:
                    log.info(eng.status_line())
                last_beat = time.monotonic()
            if now >= eod_dt:
                for eng in engines:
                    eng.eod_flat()
            # minute-aligned cadence: wake on the :01/:11/:21… grid so a bar
            # closing at :00 is evaluated ~1s later, not drifted 10-60s
            _sl = cfg.poll_sec
            _sl = ((1 - int(time.time())) % _sl) or _sl
            time.sleep(_sl)
    except KeyboardInterrupt:
        log.warning("interrupted by user")
    finally:
        for eng in engines:
            eng.eod_flat()
        trader.close()
        log.info("done")


if __name__ == "__main__":
    main()