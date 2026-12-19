#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GUI for the Futu ORB options bot — multi-symbol, PER-SYMBOL strategies.
Run AFTER FutuOpenD:  uv run gui.py
Flow: set panel → ADD rows (each row snapshots its own budget/range/TP/buy+exit
rules) → START. CALL/PUT decided by the MARKET, never the user.
Live: monitor, FLATTEN (all/selected), manual limit sell, per-symbol exit toggles,
and ADD new symbols mid-session (each catches up its range from history).
"""
from __future__ import annotations

import logging
import queue
import os
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox

import pandas as pd

from futu import OpenQuoteContext, RET_OK, TrdEnv

try:
    from zoneinfo import ZoneInfo
    TZ_NY = ZoneInfo("America/New_York")
except Exception:
    from pytz import timezone as _tz
    TZ_NY = _tz("America/New_York")

import main as bot

UNDERLYINGS = [
    "AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "META", "GOOGL", "AMD", "NFLX",
    "INTC", "MU", "QQQ", "SPY", "IWM", "DIA", "BABA", "JD", "PDD", "NIO",
    "XPEV", "LI", "RIVN", "LCID", "F", "GM", "COIN", "MSTR", "PLTR", "SOFI",
    "UBER", "ABNB", "SNAP", "PINS", "SHOP", "CRM", "ORCL", "ADBE", "CSCO",
    "IBM", "PYPL", "WMT", "COST", "HD", "MCD", "NKE", "DIS", "BA", "CAT",
    "GE", "JPM", "BAC", "XOM", "CVX", "PFE", "GME", "AMC", "FDX", "UPS",
]
TP_CHOICES = ["18", "28", "38", "48", "58", "68", "78", "88", "98"]
RANGE_CHOICES = ["5", "7", "10"]
EXIT_ROWS = [
    ("tp",    "Take profit at chosen %"),
    ("ema9",  "2 consecutive closes vs 9EMA"),
    ("ema21", "1 close vs 21EMA"),
    ("ma50",  "1 close vs 50MA"),
    ("ma100", "1 close vs 100MA"),
    ("ma30",  "1 close vs 30MA"),
    ("range", "2 closes beyond opening range"),
    ("r04",   "Stock touches ±0.4R vs trigger close"),
]
EXIT_SHORT = {"tp": "TP %", "ema9": "9EMA ×2", "ema21": "21EMA ×1",
              "ma50": "50MA ×1", "ma100": "100MA ×1", "ma30": "30MA ×1",
              "range": "Range ×2", "r04": "±0.4R touch"}
BUY_ROWS = [
    ("breakout", "Breakout: close beyond range, then trigger candle H+0.1R"),
    ("ma",       "Trend: close above/below all of 9EMA 21EMA 50MA 100MA 200EMA 250MA"),
]


def now_et():
    return datetime.now(TZ_NY)


_LOGS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")


def _file_log(msg):
    """GUI-side actions (clicks, popups, worker status lines) -> today's file."""
    try:
        os.makedirs(_LOGS_DIR, exist_ok=True)
        with open(os.path.join(_LOGS_DIR, "bot_%s.log" % now_et().strftime("%Y-%m-%d")),
                  "a", encoding="utf-8") as f:
            f.write("%s [GUI] %s\n" % (now_et().strftime("%H:%M:%S"), msg))
    except Exception:
        pass


def _prune_old_logs(keep_days=10):
    """Storage ruling (user): keep only the last 10 days of bot_*.log."""
    import glob, re
    from datetime import timedelta
    try:
        cutoff = (now_et() - timedelta(days=keep_days)).strftime("%Y-%m-%d")
        for p in glob.glob(os.path.join(_LOGS_DIR, "bot_????-??-??.log")):
            m = re.search(r"bot_(\d{4}-\d{2}-\d{2})\.log$", p)
            if m and m.group(1) < cutoff:
                os.remove(p)
    except Exception:
        pass


def _f(x, d=0.0):
    try:
        if x is None or (isinstance(x, float) and pd.isna(x)):
            return d
        return float(x)
    except Exception:
        return d


class _GuiLogBridge(logging.Handler):
    def __init__(self, q):
        super().__init__()
        self.q = q
        self.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)-8s %(message)s", datefmt="%H:%M:%S"))

    def emit(self, record):
        try:
            self.q.put_nowait(("log", self.format(record)))
        except Exception:
            pass


class TradeRow:
    def __init__(self, symbol, expiry, strike, budget, om, tp, buy, exits, side="BOTH", exit_r=0.4):
        self.side = side
        self.symbol, self.expiry, self.strike = symbol, expiry, strike
        self.budget, self.om, self.tp = budget, om, tp
        self.exit_r = float(exit_r)
        self.buy, self.exits = dict(buy), dict(exits)
        self.iid = ""

    @property
    def strike_txt(self):
        return f"{self.strike:.3f}" if self.strike else "AUTO"

    @property
    def buy_txt(self):
        return "+".join(k for k, v in self.buy.items() if v) or "none"


class BotGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Futu ORB Options Bot — per-symbol strategies")
        self.geometry("1400x880")
        self.minsize(1200, 740)

        logging.basicConfig(level=logging.INFO,
                            format="%(asctime)s %(levelname)-7s %(name)-8s %(message)s",
                            datefmt="%H:%M:%S")
        os.makedirs(_LOGS_DIR, exist_ok=True)
        _fh = logging.FileHandler(
            os.path.join(_LOGS_DIR, "bot_%s.log" % now_et().strftime("%Y-%m-%d")),
            encoding="utf-8")
        _fh.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)-8s %(message)s", datefmt="%H:%M:%S"))
        logging.getLogger().addHandler(_fh)
        _prune_old_logs(10)
        sys.excepthook = lambda t, v, tb: logging.getLogger().critical(
            "UNCAUGHT EXCEPTION", exc_info=(t, v, tb))

        def _th_hook(a):
            logging.getLogger().critical(
                "THREAD CRASH (%s): %s" % (
                    a.thread.name if getattr(a, "thread", None) else "?",
                    a.exc_value),
                exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
        threading.excepthook = _th_hook
        c0 = bot.Config()
        self.qc = OpenQuoteContext(c0.host, c0.port)

        self.chain_df = pd.DataFrame()
        self._chain_sym = ""
        self._chain_exp = ""
        self.selected_spot = tk.StringVar(value="-")
        self.budget_var = tk.StringVar(value="500")
        self.range_mode = tk.StringVar(value="5")
        self.custom_range_var = tk.StringVar(value="5")
        self.tp_mode = tk.StringVar(value="18")
        self.custom_tp_var = tk.StringVar(value="28")
        self.exit_r_var = tk.StringVar(value="0.4")
        self.est_var = tk.StringVar(value="")
        self.exits = {k: tk.BooleanVar(value=True) for k, _ in EXIT_ROWS}
        self.buy_rules = {k: tk.BooleanVar(value=True) for k, _ in BUY_ROWS}
        self.manual_limit_var = tk.StringVar(value="")
        # per-symbol strategy editor (monitor right panel)
        self.ed_budget = tk.StringVar(value="500")
        self.ed_range_mode = tk.StringVar(value="5")
        self.ed_custom_range = tk.StringVar(value="5")
        self.ed_tp_mode = tk.StringVar(value="18")
        self.ed_custom_tp = tk.StringVar(value="28")
        self.ed_exit_r = tk.StringVar(value="0.4")
        self.ed_expiry = tk.StringVar(value="")
        self.ed_strike = tk.StringVar(value="")
        self.ed_buy = {k: tk.BooleanVar(value=True) for k, _ in BUY_ROWS}
        self.ed_side = {"CALL": tk.BooleanVar(value=True),
                        "PUT": tk.BooleanVar(value=True)}  # both ON = BOTH
        self.cart: list[TradeRow] = []
        self._cart_seq = 0

        self.status_q = queue.Queue()
        self.cmd_q = queue.Queue()
        self.new_row_q = queue.Queue()   # rows added after START
        self._trading = False
        logging.getLogger().addHandler(_GuiLogBridge(self.status_q))
        self.engines = {}                # symbol → SymbolEngine (set by _worker)
        self._sel_map = {}               # monitor row iid → engine
        self.engine_thread = None
        self.engine_running = False
        self.monitoring = False
        self._cart_sig = None  # last sampled trade-list signature
        self._cart_changed_at = None  # ET time of last observed list change
        self._session_live = False  # True between START and the post-12:05 reset
        self._auto_date = ""  # one auto-start attempt per ET day
        self._env_mode = "SIM"  # SIM | REAL — captured at each START
        self._unlock_pw = None  # REAL unlock pw — memory only, never saved

        self._build_ui()
        self.budget_var.trace_add("write", lambda *_: self._update_est())
        self.after(350, self._poll_queue)
        self.after(1200, self._tick_clock)
        self.after(30000, self._auto_tick)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        top = ttk.Frame(self, padding=10)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="Underlying").grid(row=0, column=0)
        self.underlying_var = tk.StringVar(value="AAPL")
        cb = ttk.Combobox(top, textvariable=self.underlying_var,
                          values=UNDERLYINGS, width=12, state="normal")
        cb.grid(row=0, column=1, padx=(6, 12))
        cb.bind("<Return>", lambda _e: self.load_expiries())
        ttk.Button(top, text="Load expiries", command=self.load_expiries).grid(row=0, column=2, padx=(0, 14))
        ttk.Label(top, text="Spot").grid(row=0, column=3)
        self.spot_label = ttk.Label(top, text="-", font=("Helvetica", 13, "bold"))
        self.spot_label.grid(row=0, column=4, padx=(6, 16))
        self.clock_label = ttk.Label(top, text="-")
        self.clock_label.grid(row=0, column=5)
        _st = ttk.Style()
        _st.configure("Env.Sim.TButton", foreground="#b85c00")
        _st.configure("Env.Real.TButton", foreground="#c0392b")
        self._env_btn = ttk.Button(top, text="ENV: SIM (paper)", width=16,
                                   command=self._on_env_toggle,
                                   style="Env.Sim.TButton")
        self._env_btn.grid(row=0, column=6, padx=(6, 0))
        self._auto_enabled = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="AUTO-START", variable=self._auto_enabled,
                        command=self._on_auto_toggle).grid(row=0, column=9, padx=(12, 0))
        self.start_btn = ttk.Button(top, text="▶ START TRADING",
                                    command=self.start_trading, state="normal")
        self.start_btn.grid(row=0, column=7, padx=(16, 0), ipady=4)
        self._auto_status = tk.StringVar(value="")
        ttk.Label(top, textvariable=self._auto_status).grid(
            row=0, column=8, padx=(12, 0))

        self.main = ttk.Frame(self, padding=(10, 0, 10, 10))
        self.main.grid(row=1, column=0, sticky="nsew")
        self._build_setup_frame(self.main)

        self.log = tk.Text(self, height=4, wrap="word")
        self.log.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self._log("GUI ready. Set panel → ADD rows (each keeps its own strategy) → START.")

    def _build_setup_frame(self, parent, with_underlying=False):
        for w in parent.winfo_children():
            w.destroy()
        parent.columnconfigure(0, weight=2)
        parent.columnconfigure(1, weight=4)
        parent.columnconfigure(2, weight=3)
        base = 0
        if with_underlying:  # dialog mode: main top bar isn't visible
            strip = ttk.Frame(parent, padding=(0, 0, 0, 8))
            strip.grid(row=0, column=0, columnspan=3, sticky="ew")
            ttk.Label(strip, text="Underlying").grid(row=0, column=0)
            cb = ttk.Combobox(strip, textvariable=self.underlying_var,
                              values=UNDERLYINGS, width=12, state="normal")
            cb.grid(row=0, column=1, padx=(6, 12))
            cb.bind("<Return>", lambda _e: self.load_expiries())
            ttk.Button(strip, text="Load expiries",
                       command=self.load_expiries).grid(row=0, column=2, padx=(0, 14))
            ttk.Label(strip, text="Spot").grid(row=0, column=3)
            self.spot_label = ttk.Label(strip, text="-", font=("Helvetica", 13, "bold"))
            self.spot_label.grid(row=0, column=4, padx=(6, 0))
            base = 1
        parent.rowconfigure(base, weight=1)

        f1 = ttk.LabelFrame(parent, text="1) Expiry dates", padding=8)
        f1.grid(row=base, column=0, sticky="nsew", padx=(0, 8))
        f1.rowconfigure(1, weight=1)
        f1.columnconfigure(0, weight=1)
        self.expiry_list = tk.Listbox(f1, exportselection=False, font=("Menlo", 11))
        self.expiry_list.grid(row=1, column=0, sticky="nsew")
        self.expiry_list.bind("<<ListboxSelect>>", lambda _e: self.load_chain())
        ttk.Button(f1, text="Refresh spot", command=self._refresh_spot).grid(row=2, column=0, sticky="ew", pady=(8, 0))

        f2 = ttk.LabelFrame(parent,
                            text="2) Chain — click a strike to pin it (click again to un-pin). Prices shown live.",
                            padding=8)
        f2.grid(row=base, column=1, sticky="nsew", padx=(0, 8))
        f2.rowconfigure(1, weight=1)
        f2.columnconfigure(0, weight=1)
        cols = ("strike", "call_bid", "call_ask", "put_bid", "put_ask")
        self.chain_tree = ttk.Treeview(f2, columns=cols, show="headings", selectmode="browse")
        self.chain_tree.bind("<Button-1>", self._on_chain_click, add="+")
        for col, txt in zip(cols, ("Strike", "Call Bid", "Call Ask", "Put Bid", "Put Ask")):
            self.chain_tree.heading(col, text=txt)
            self.chain_tree.column(col, width=90, anchor="center")
        self.chain_tree.grid(row=1, column=0, sticky="nsew")
        ysb = ttk.Scrollbar(f2, orient="vertical", command=self.chain_tree.yview)
        ysb.grid(row=1, column=1, sticky="ns")
        self.chain_tree.configure(yscrollcommand=ysb.set)
        self.chain_tree.bind("<<TreeviewSelect>>", self._on_chain_select)
        self.pick_label = ttk.Label(f2,
                                    text="No strike pinned — engine auto-picks the strike NEAREST to the trigger price (H+0.1R / L−0.1R) once the range locks.",
                                    font=("Helvetica", 11, "bold"), wraplength=420, justify="left")
        self.pick_label.grid(row=2, column=0, sticky="w", pady=(8, 0))

        f3 = ttk.LabelFrame(parent, text="3) Strategy for the NEXT row you ADD", padding=8)
        f3.grid(row=base, column=2, sticky="nsew")
        f3.columnconfigure(1, weight=1)
        r = 0
        ttk.Label(f3, text="Budget per symbol ($)").grid(row=r, column=0, sticky="w")
        ttk.Entry(f3, textvariable=self.budget_var, width=14).grid(row=r, column=0, sticky="e")
        r += 1
        est_lbl = ttk.Label(f3, textvariable=self.est_var, foreground="#0a5ba0",
                            justify="left", wraplength=300)
        est_lbl.grid(row=r, column=0, columnspan=2, sticky="ew")
        est_lbl.bind("<Configure>",
                     lambda e: e.widget.configure(wraplength=max(240, e.width - 4)))
        r += 1
        box = ttk.Frame(f3)
        box.grid(row=r, column=0, sticky="w", pady=4)
        for v in RANGE_CHOICES:
            ttk.Radiobutton(box, text=f"{v}m", variable=self.range_mode, value=v).pack(side="left")
        ttk.Radiobutton(box, text="Custom", variable=self.range_mode, value="custom").pack(side="left", padx=(6, 2))
        ttk.Entry(box, textvariable=self.custom_range_var, width=4).pack(side="left")
        ttk.Label(box, text="min").pack(side="left")
        r += 1
        ttk.Label(f3, text="Take Profit %").grid(row=r, column=0, sticky="w")
        r += 1
        tpbox1 = ttk.Frame(f3)
        tpbox1.grid(row=r, column=0, sticky="w")
        for v in TP_CHOICES[:5]:
            ttk.Radiobutton(tpbox1, text=f"{v}%", variable=self.tp_mode, value=v).pack(side="left")
        r += 1
        tpbox2 = ttk.Frame(f3)
        tpbox2.grid(row=r, column=0, sticky="w", pady=(0, 4))
        for v in TP_CHOICES[5:]:
            ttk.Radiobutton(tpbox2, text=f"{v}%", variable=self.tp_mode, value=v).pack(side="left")
        ttk.Radiobutton(tpbox2, text="Custom", variable=self.tp_mode, value="custom").pack(side="left", padx=(6, 2))
        ttk.Entry(tpbox2, textvariable=self.custom_tp_var, width=5).pack(side="left")
        ttk.Label(tpbox2, text="%").pack(side="left")
        r += 1
        ttk.Label(f3, text="Direction (CALL = up-breakout, PUT = down-breakout; tick at least one)",
                  font=("Helvetica", 11, "bold")).grid(row=r, column=0, sticky="w", pady=(8, 0))
        r += 1
        sbox = ttk.Frame(f3)
        sbox.grid(row=r, column=0, sticky="w", pady=1)
        self.side_call = tk.BooleanVar(value=True)
        self.side_put = tk.BooleanVar(value=True)
        ttk.Checkbutton(sbox, text="CALL — up only", variable=self.side_call).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(sbox, text="PUT — down only", variable=self.side_put).pack(side="left")
        r += 1
        ttk.Label(f3, text="Buying rules (tick one or both)", font=("Helvetica", 11, "bold")).grid(
            row=r, column=0, sticky="w", pady=(8, 0))
        r += 1
        for key, text in BUY_ROWS:
            ttk.Checkbutton(f3, text=text, variable=self.buy_rules[key]).grid(
                row=r, column=0, sticky="w", pady=1)
            r += 1
        ttk.Label(f3, text="Selling rules (OR — tick any)", font=("Helvetica", 11, "bold")).grid(
            row=r, column=0, sticky="w", pady=(8, 0))
        r += 1
        for i, (key, text) in enumerate(EXIT_ROWS):
            if key == "r04":
                rf = ttk.Frame(f3)
                rf.grid(row=r + i // 2, column=i % 2, sticky="w", pady=1, padx=(0, 10))
                ttk.Checkbutton(rf, text="Stock touches ±",
                                variable=self.exits[key]).pack(side="left")
                ttk.Entry(rf, textvariable=self.exit_r_var, width=4).pack(side="left")
                ttk.Label(rf, text="R vs trig close").pack(side="left")
            else:
                ttk.Checkbutton(f3, text=text, variable=self.exits[key]).grid(
                    row=r + i // 2, column=i % 2, sticky="w", pady=1, padx=(0, 10))
        r += (len(EXIT_ROWS) + 1) // 2
        ttk.Button(f3, text="＋ ADD TO TRADE LIST", command=self.add_to_cart).grid(
            row=r, column=0, sticky="ew", pady=(10, 3), ipady=4)
        ttk.Button(f3, text="↺ UPDATE SELECTED", command=self.update_selected_row).grid(
            row=r, column=1, sticky="ew", pady=(10, 3), ipady=4, padx=(6, 0))
        r += 1

        # Full-width trade list band (main panel only). The ADD dialog does NOT
        # build its own list — it reuses this one, so rows added mid-session
        # appear here when the popup closes.
        if not with_underlying:
            band = ttk.LabelFrame(parent, text="Trade list — click a row to edit it", padding=8)
            band.grid(row=base + 1, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
            band.columnconfigure(0, weight=1)
            band.rowconfigure(0, weight=1)
            cols2 = ("symbol", "expiry", "strike", "rng", "tp", "budget", "side")
            self.cart_tree = ttk.Treeview(band, columns=cols2, show="headings", height=7)
            for col, txt, w in (("symbol", "Sym", 70), ("expiry", "Expiry", 90),
                                ("strike", "Strike", 60), ("rng", "Rng", 45),
                                ("tp", "TP", 45), ("budget", "Budget", 60), ("side", "Side", 60)):
                self.cart_tree.heading(col, text=txt)
                self.cart_tree.column(col, width=w, anchor="center")
            self.cart_tree.grid(row=0, column=0, sticky="nsew")
            cart_sb = ttk.Scrollbar(band, orient="vertical", command=self.cart_tree.yview)
            cart_sb.grid(row=0, column=1, sticky="ns")
            self.cart_tree.configure(yscrollcommand=cart_sb.set)
            self.cart_tree.bind("<<TreeviewSelect>>", self._load_row_into_panel)
            btnrow = ttk.Frame(band)
            btnrow.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
            ttk.Button(btnrow, text="✕ Remove selected",
                       command=self.remove_from_cart).pack(
                side="left", expand=True, fill="x", padx=(0, 4))
            ttk.Button(btnrow, text="💾 SAVE ROWS",
                       command=self.save_rows).pack(side="left", padx=4)
            ttk.Button(btnrow, text="📂 LOAD ROWS",
                       command=self.load_rows).pack(side="left")
            ttk.Button(btnrow, text="📜 10-DAY LOG",
                       command=self._open_history).pack(side="left", padx=(4, 0))
            ttk.Button(btnrow, text="📁 LOG FOLDER",
                       command=self._open_log_folder).pack(side="left", padx=(4, 0))
    # ------------------------------------------------------------ parsers
    def _tp(self):
        if self.tp_mode.get() == "custom":
            txt = self.custom_tp_var.get().strip().rstrip("%").strip()
        else:
            txt = self.tp_mode.get()
        try:
            v = float(txt) / 100.0
        except ValueError:
            raise ValueError("TP must be a number in percent, e.g. 18 or 22.5")
        if not (0.01 <= v <= 5.0):
            raise ValueError("TP out of range (1%–500%)")
        return v

    def _exit_r(self, raw=None):
        txt = (self.exit_r_var.get() if raw is None else raw).strip().rstrip("rR").strip()
        try:
            v = float(txt)
        except ValueError:
            raise ValueError("Rule 6 R-multiple must be a number > 0, e.g. 0.4 or 0.8")
        if not (0 < v <= 20.0):
            raise ValueError("Rule 6 R-multiple out of range (must be > 0 and ≤ 20)")
        return v

    # ------------------------------------------------------------- helpers
    def _log(self, m):
        self.log.insert("end", f"[{now_et():%H:%M:%S}] {m}\n")
        self.log.see("end")
        _file_log(m)

    def _tick_clock(self):
        self.clock_label.configure(text=now_et().strftime("%Y-%m-%d %H:%M:%S ET"))
        self.after(1000, self._tick_clock)

    def _sym(self):
        return self.underlying_var.get().strip().upper()

    def _refresh_spot(self):
        s = self._sym()
        if not s:
            return
        try:
            ret, df = self.qc.get_market_snapshot([f"US.{s}"])
            if ret == RET_OK and len(df):
                spot = _f(df.iloc[0].get("last_price"))
                self.selected_spot.set(f"{spot:.2f}")
                self.spot_label.configure(text=f"{s}  {spot:.2f}")
        except Exception as e:
            self._log(f"Spot fetch failed: {e}")

    def _expiry_sel(self):
        try:
            if not self.expiry_list.winfo_exists():
                return None
        except Exception:
            return None
        idx = self.expiry_list.curselection()
        return self.expiry_list.get(idx[0]).split()[0] if idx else ""

    def _strike_sel(self):
        sel = self.chain_tree.selection()
        if not sel:
            return None
        vals = self.chain_tree.item(sel[0], "values")
        return float(vals[0]) if vals else None

    def _budget(self):
        v = float(self.budget_var.get().strip())
        if v <= 0:
            raise ValueError("budget must be > 0")
        return v

    def _om(self):
        if self.range_mode.get() == "custom":
            v = int(self.custom_range_var.get().strip())
            if not 1 <= v <= 30:
                raise ValueError("custom range 1–30 min")
            return v
        return int(self.range_mode.get())

    def _panel_side(self):
        """CALL/PUT checkboxes -> "CALL" / "PUT" / "BOTH" / "NONE"."""
        c, p = self.side_call.get(), self.side_put.get()
        if c and p:
            return "BOTH"
        if c:
            return "CALL"
        if p:
            return "PUT"
        return "NONE"

    def _panel_buy(self):
        buy = {k: bool(v.get()) for k, v in self.buy_rules.items()}
        if not any(buy.values()):
            raise ValueError("tick at least one buying rule")
        return buy

    def _update_est(self):
        try:
            budget = self._budget()
        except Exception:
            self.est_var.set("")
            return
        strike = self._strike_sel()
        if strike is None or self.chain_df.empty or "side" not in self.chain_df.columns:
            self.est_var.set("no strike pinned — engine auto-picks the strike NEAREST to "
                             "the trigger price (H+0.1R / L−0.1R) once the range locks; "
                             "click a strike to override")
            return
        parts = []
        for side in ("CALL", "PUT"):
            sub = self.chain_df[(self.chain_df["strike_price"] == strike)
                                & (self.chain_df["side"] == side)]
            if not len(sub):
                continue
            row = sub.iloc[0]
            ask, last = _f(row.get("ask_price")), _f(row.get("last_price"))
            px = ask if ask > 0 else last
            if px > 0:
                parts.append(f"≈{int(budget // (px * 100))} {side} @ {px:.2f}"
                             + ("" if ask > 0 else " (last, no live ask)"))
        self.est_var.set("  |  ".join(parts) if parts
                         else "no live quote for this strike now — engine re-quotes at entry")

    def load_expiries(self, force=False):
        s = self._sym()
        if not s:
            return
        cache = getattr(self, "_expiry_cache", None)
        if cache is None:
            cache = self._expiry_cache = {}
        if not force and s in cache:
            self._fill_expiry_list(s, cache[s])
            return
        self._refresh_spot()
        self.expiry_list.delete(0, "end")
        for i in self.chain_tree.get_children():
            self.chain_tree.delete(i)
        try:
            ret, df = self.qc.get_option_expiration_date(f"US.{s}")
            if ret != RET_OK:
                raise RuntimeError(str(df))
            if df is None or not len(df):
                raise RuntimeError(f"empty expiry table for {s}")
            col = next((c for c in ("strike_time", "expiry_date", "expire_date")
                        if c in df.columns), None)
            if col is None:
                raise RuntimeError(f"unexpected expiry columns: {list(df.columns)}")
            today = now_et().strftime("%Y-%m-%d")
            exps = sorted({str(x)[:10] for x in df[col] if str(x)[:10] >= today})
            if not exps:
                raise RuntimeError(f"no expiries >= today for {s}")
            cache[s] = exps
            self._fill_expiry_list(s, exps)
        except Exception as e:
            self._log(f"EXPIRY LOAD FAILED — {e}")
            messagebox.showerror("Expiry load failed", str(e))

    def _fill_expiry_list(self, s, exps):
        today = now_et().strftime("%Y-%m-%d")
        self.expiry_list.delete(0, "end")
        for e in exps:
            self.expiry_list.insert("end", f"{e}{'  <- 0DTE' if e == today else ''}")
        self._log(f"{s}: {len(exps)} expiries loaded (cached).")

    def load_chain(self, force=False):
        s, expiry = self._sym(), self._expiry_sel()
        if not expiry:
            return
        prev_strike = self._strike_sel()
        cache = getattr(self, "_chain_cache", None)
        if cache is None:
            cache = self._chain_cache = {}
        ttl = getattr(self, "_chain_ttl", 60)
        key = (s, expiry)
        if not force and key in cache:
            df, ts = cache[key]
            if time.time() - ts <= ttl:
                self._render_chain(df, s, expiry, prev_strike)
                return
        try:
            try:
                from futu import IndexOptionType as _IOT
            except Exception:
                from futu.common.constant import IndexOptionType as _IOT
            try:
                ret, chain = self.qc.get_option_chain(
                    f"US.{s}", index_option_type=_IOT.NONE, start=expiry, end=expiry)
            except TypeError:
                ret, chain = self.qc.get_option_chain(f"US.{s}", expiry, expiry)
            except Exception:
                ret, chain = self.qc.get_option_chain(f"US.{s}")
            if ret != RET_OK:
                raise RuntimeError(str(chain))
            df = chain.copy()

            def side(x):
                t = str(x).upper()
                return "CALL" if "CALL" in t else "PUT" if "PUT" in t else t

            df["side"] = df["option_type"].map(side)
            df["strike_price"] = pd.to_numeric(df["strike_price"], errors="coerce")
            df["code"] = df["code"].astype(str).str.upper()
            m = df["code"].str.match(r"^US\.([A-Z]+)(\d{6})([CP])(\d{8})$")
            df.loc[m, "code"] = df.loc[m, "code"].str.replace(
                r"^US\.([A-Z]+)(\d{6})([CP])(\d{8})$",
                lambda x: f"US.{x.group(1)}{x.group(2)}{x.group(3)}{int(x.group(4))}",
                regex=True)
            for c in ("bid_price", "ask_price", "last_price"):
                if c not in df.columns:
                    df[c] = 0.0
                df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)

            # snapshot overlay: real quotes without per-contract subscriptions
            codes = [c for c in df["code"].tolist() if c]
            for i in range(0, len(codes), 200):
                try:
                    ret2, snap = self.qc.get_market_snapshot(codes[i:i + 200])
                except Exception:
                    continue
                if ret2 != RET_OK or snap is None or not len(snap):
                    continue
                smap = {str(r["code"]): (_f(r.get("bid_price")), _f(r.get("ask_price")),
                                         _f(r.get("last_price")))
                        for _, r in snap.iterrows()}
                for c3, (b, a, l) in smap.items():
                    mrow = df["code"] == c3
                    if b > 0:
                        df.loc[mrow, "bid_price"] = b
                    if a > 0:
                        df.loc[mrow, "ask_price"] = a
                    if l > 0:
                        df.loc[mrow, "last_price"] = l

            cache[key] = (df, time.time())
            self._render_chain(df, s, expiry, prev_strike)
        except Exception as e:
            if key in cache:
                df, ts = cache[key]
                self._log(f"Chain fetch failed ({e}) — showing cached quotes from "
                          f"{time.time() - ts:.0f}s ago.")
                self._render_chain(df, s, expiry, prev_strike)
            else:
                self._log(f"CHAIN LOAD FAILED — {e}")
                messagebox.showerror("Chain load failed", str(e))

    def _render_chain(self, df, s, expiry, prev_strike=None):
        self.chain_df = df.reset_index(drop=True)
        calls = {float(r["strike_price"]): r for _, r in df[df.side == "CALL"].iterrows()}
        puts = {float(r["strike_price"]): r for _, r in df[df.side == "PUT"].iterrows()}
        spot = _f(self.selected_spot.get(), 0.0)
        for i in self.chain_tree.get_children():
            self.chain_tree.delete(i)
        for k in sorted(set(calls) | set(puts)):
            c_, p_ = calls.get(k), puts.get(k)
            tags = ("atm",) if spot and abs(k - spot) < 1e-9 else ()
            self.chain_tree.insert("", "end", values=(
                f"{k:.2f}",
                f"{_f(c_.get('bid_price')):.2f}" if c_ is not None else "-",
                f"{_f(c_.get('ask_price')):.2f}" if c_ is not None else "-",
                f"{_f(p_.get('bid_price')):.2f}" if p_ is not None else "-",
                f"{_f(p_.get('ask_price')):.2f}" if p_ is not None else "-"),
                                   tags=tags)
        self.chain_tree.tag_configure("atm", background="#fff2b2")
        if prev_strike is not None:
            for iid in self.chain_tree.get_children():
                vals = self.chain_tree.item(iid, "values")
                if vals and abs(float(vals[0]) - prev_strike) < 1e-9:
                    self.chain_tree.selection_set(iid)
                    self.chain_tree.see(iid)
                    break
        self._chain_sym, self._chain_exp = s, expiry
        self._update_est()
        self._log(f"Chain {s} {expiry}: {len(calls)} calls / {len(puts)} puts.")
        prev_id = getattr(self, "_chain_refresh_after", None)
        if prev_id is not None:
            try:
                self.after_cancel(prev_id)
            except Exception:
                pass
        self._chain_refresh_after = self.after(30000, self._maybe_refresh_chain)

    def _maybe_refresh_chain(self):
        self._chain_refresh_after = None
        if self.monitoring:
            return
        try:
            if self._sym() != self._chain_sym or self._expiry_sel() != self._chain_exp:
                return
            if not self.chain_tree.get_children():
                return
        except Exception:
            return
        self.load_chain()

    def _on_chain_select(self, event=None):
        sel = self.chain_tree.selection()
        if not sel:
            # strike deselected (clicked again) — restore the default hint
            self._update_est()
            self.pick_label.configure(
                text="No strike pinned — engine auto-picks the strike NEAREST to "
                     "the trigger price (H+0.1R / L−0.1R) once the range locks; "
                     "click a strike to override.")
            return
        vals = self.chain_tree.item(sel[0], "values")
        if not vals:
            return
        strike = float(vals[0])
        self._update_est()
        self.pick_label.configure(
            text=f"Strike {strike:.3f} pinned — side decided by the signal "
                 f"(LONG→CALL / SHORT→PUT). {self.est_var.get()}")

    def _on_chain_click(self, event):
        # runs BEFORE Treeview's own click-handler (bindtag order):
        # pressing an already-selected row schedules a deselect (toggle off)
        if getattr(self, "_chain_deselect_scheduled", False):
            return
        try:
            iid = self.chain_tree.identify_row(event.y)
        except Exception:
            return
        if not iid or iid not in self.chain_tree.selection():
            return
        self._chain_deselect_scheduled = True

        def _deselect():
            self._chain_deselect_scheduled = False
            try:
                self.chain_tree.selection_remove(self.chain_tree.selection())
                self._update_est()
                self.pick_label.configure(
                    text="No strike pinned — engine auto-picks the strike NEAREST to "
                         "the trigger price (H+0.1R / L−0.1R) once the range locks; "
                         "click a strike to override.")
            except Exception:
                pass

        self.after_idle(_deselect)
        self._reset_selected_row_strike()  # un-pin also resets selected row to AUTO

    def add_to_cart(self):
        s, expiry = self._sym(), self._expiry_sel()
        if not s:
            messagebox.showerror("Missing", "Type/pick an underlying.")
            return
        if not expiry:
            messagebox.showerror("Missing", "Select an expiry (click a date on the left).")
            return
        if any(r.symbol == s for r in self.cart) or s in self.engines:
            messagebox.showerror("Duplicate",
                                 f"{s} is already in the list or has a running engine — one row per symbol.")
            return
        try:
            budget, om, tp, buy = self._budget(), self._om(), self._tp(), self._panel_buy()
            exit_r = self._exit_r()
        except Exception as e:
            messagebox.showerror("Invalid settings", str(e))
            return
        side = self._panel_side()
        if self._trading and side == "NONE":
            messagebox.showerror(
                "Direction",
                "CALL and PUT are both unticked. A direction-less row must not start "
                "mid-session — the engine would silently run PUT-only. Tick at least one.")
            return
        row = TradeRow(s, expiry, self._strike_sel(), budget, om, tp, buy,
                       {k: bool(v.get()) for k, v in self.exits.items()},
                       side=side, exit_r=exit_r)
        row.iid = f"trade{self._cart_seq}"
        self._cart_seq += 1
        self.cart.append(row)
        self.cart_tree.insert("", "end", iid=row.iid, values=(
            row.symbol, row.expiry, row.strike_txt, f"{row.om}m",
            f"{row.tp * 100:g}%", f"${row.budget:.0f}", row.side))
        if self._trading:
            self.new_row_q.put(row)
            self._log(f"{row.symbol} added mid-session — engine starting (will catch up range from history)")
        self._log(f"Added {row.symbol} {row.expiry} K={row.strike_txt} | {row.om}m | "
                  f"TP {row.tp * 100:g}% | ±{row.exit_r:g}R | ${row.budget:.0f} | side={row.side} | "
                  f"buy={row.buy_txt} | exits={sum(row.exits.values())}/8")

    def _set_sym(self, s):
        """Set the symbol selector programmatically. Combobox .set() does NOT
        fire <<ComboboxSelected>>, so the caller must call load_expiries()
        itself afterwards."""
        s = (s or "").strip().upper()
        if not s:
            return False
        for name in ("sym_var", "symbol_var", "sym_sv", "symbol_sv",
                     "underlying_var", "underlying_sv"):
            v = getattr(self, name, None)
            if isinstance(v, tk.StringVar):
                v.set(s)
                return True
        old = (self._sym() or "").strip().upper()
        if old:
            for v in vars(self).values():
                if isinstance(v, tk.StringVar) and v.get().strip().upper() == old:
                    v.set(s)
                    return True
            for v in vars(self).values():
                if isinstance(v, ttk.Combobox) and v.get().strip().upper() == old:
                    v.set(s)
                    return True
        return False

    def _load_row_into_panel(self, _e=None):
        sel = self.cart_tree.selection()
        if not sel:
            return
        row = next((r for r in self.cart if r.iid == sel[0]), None)
        if not row:
            return
        self.budget_var.set(f"{row.budget:g}")
        self.range_mode.set(str(row.om) if row.om in (5, 7, 10) else "custom")
        self.custom_range_var.set(str(row.om))
        tp_pct = row.tp * 100
        if tp_pct == int(tp_pct) and str(int(tp_pct)) in TP_CHOICES:
            self.tp_mode.set(str(int(tp_pct)))
        else:
            self.tp_mode.set("custom")
            self.custom_tp_var.set(f"{tp_pct:g}")
        self.exit_r_var.set(f"{getattr(row, 'exit_r', 0.4):g}")
        for k, v in row.buy.items():
            self.buy_rules[k].set(v)
        for k, v in row.exits.items():
            self.exits[k].set(v)
            self.side_call.set(row.side in ("CALL", "BOTH"))
            self.side_put.set(row.side in ("PUT", "BOTH"))

        # --- bring the option view back to this row's symbol/expiry/strike ---
        try:
            if self._sym() != row.symbol:
                if not self._set_sym(row.symbol):
                    self._log(f"Could not switch the symbol selector to {row.symbol} "
                              "— pick it manually, then click the row again.")
                    return
            if row.expiry:
                self.load_expiries()  # cached per symbol — no quota cost
                exps = [self.expiry_list.get(i)[:10]
                        for i in range(self.expiry_list.size())]
                if row.expiry in exps:
                    idx = exps.index(row.expiry)
                    self.expiry_list.selection_clear(0, "end")
                    self.expiry_list.selection_set(idx)
                    self.expiry_list.see(idx)
                    self.load_chain()  # cached 60s — no quota cost
                    want = f"{row.strike:.2f}" if row.strike else None
                    hit = False
                    for iid in self.chain_tree.get_children():
                        vals = self.chain_tree.item(iid, "values")
                        if want and vals and vals[0] == want:
                            self.chain_tree.selection_set(iid)
                            self.chain_tree.see(iid)
                            hit = True
                            break
                    if not hit:
                        cur = self.chain_tree.selection()
                        if cur:
                            self.chain_tree.selection_remove(*cur)
                    self._update_est()
                else:
                    cur = self.chain_tree.selection()
                    if cur:
                        self.chain_tree.selection_remove(*cur)
                    self._log(f"{row.symbol}: saved expiry {row.expiry} is not in "
                              "today's expiry list — pick one, then UPDATE SELECTED ROW.")
            else:
                cur = self.chain_tree.selection()
                if cur:
                    self.chain_tree.selection_remove(*cur)
        except Exception as e:
            self._log(f"row restore: option view not refreshed — {e}")
        self._log(f"Panel loaded {row.symbol}'s settings — edit, then UPDATE SELECTED ROW.")

    def update_selected_row(self):
        sel = self.cart_tree.selection()
        if not sel:
            messagebox.showerror("No selection", "Click a trade row first.")
            return
        row = next((r for r in self.cart if r.iid == sel[0]), None)
        if not row:
            self._log(f"SAVE FAILED: selected item {sel[0]!r} has no cart row — re-add it.")
            return
        try:
            tp, budget, om, buy = self._tp(), self._budget(), self._om(), self._panel_buy()
            exit_r = self._exit_r()
        except Exception as e:
            messagebox.showerror("Invalid settings", str(e))
            return
        row.budget, row.om, row.tp, row.buy = budget, om, tp, buy
        row.exit_r = exit_r
        row.exits = {k: bool(v.get()) for k, v in self.exits.items()}
        row.side = self._panel_side()

        # expiry/strike — guarded: a failure here must NOT block the repaint
        try:
            if self._sym() == row.symbol:
                old_expiry = row.expiry
                exp = self._expiry_sel()
                if exp:
                    row.expiry = str(exp)[:10]
                strike = self._strike_sel()
                if strike is not None and str(strike).strip():
                    row.strike = float(str(strike).strip().replace("$", ""))
                elif exp and str(exp)[:10] == old_expiry:
                    # nothing pinned while the panel is showing this row's own
                    # expiry → the un-pin was deliberate: the row goes back to
                    # AUTO (engine picks the strike nearest to the trigger).
                    row.strike = None
                    self._log(f"{row.symbol}: nothing pinned — strike reset to AUTO "
                              "(engine picks the strike nearest to the trigger price)")
                else:
                    keep = f"{row.strike:g}" if getattr(row, "strike", None) else "AUTO"
                    self._log(f"{row.symbol}: nothing pinned, panel not on this row's "
                              f"expiry — keeping strike {keep}")
            else:
                self._log(f"{row.symbol}: symbol selector is on {self._sym()} — "
                          "expiry/strike NOT changed (switch back first).")
        except Exception as e:
            self._log(f"{row.symbol}: expiry/strike not saved — {e!r} "
                      "(budget/TP/range still saved)")

        # repaint — guarded + verified by reading back
        try:
            if not self.cart_tree.exists(row.iid):
                self._log(f"{row.symbol}: list row {row.iid!r} no longer exists — "
                          "cannot repaint (settings ARE saved).")
                return
            vals = (row.symbol, row.expiry, row.strike_txt, f"{row.om}m",
                    f"{row.tp * 100:g}%", f"${row.budget:.0f}", row.side)
            self.cart_tree.item(row.iid, values=vals)
            shown = tuple(self.cart_tree.item(row.iid, "values"))
            self._log(f"Updated {row.symbol}: {row.expiry} {row.strike_txt} | "
                      f"{row.om}m | TP {row.tp * 100:g}% | ±{row.exit_r:g}R | ${row.budget:.0f} | "
                      f"side={row.side} | buy={row.buy_txt} | "
                      f"exits={sum(row.exits.values())}/8")
            self._log(f"row now shows: {shown}")
            if shown != vals:
                self._log("WARNING: tree values differ from what was written — "
                          "column mismatch, paste add_to_cart to me.")
        except Exception as e:
            self._log(f"REPAINT FAILED for {row.symbol}: {e!r} — settings ARE "
                      "saved in the row; only the list text is stale.")

    def remove_from_cart(self):
        sel = self.cart_tree.selection()
        if not sel:
            return
        idx = next((i for i, r in enumerate(self.cart) if r.iid == sel[0]), None)
        if idx is not None:
            row = self.cart.pop(idx)
            self._log(f"Removed trade: {row.symbol} {row.expiry}.")
        self.cart_tree.delete(sel[0])

    def save_rows(self):
        """Manual snapshot (user ruling): SAVE writes the whole list to
        trade_rows.json; nothing auto-saves. Edit rows then SAVE again."""
        import json
        import os
        from datetime import datetime
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "trade_rows.json")
        data = {"saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "rows": [{"symbol": r.symbol, "expiry": r.expiry,
                          "strike": r.strike, "budget": r.budget, "om": r.om,
                          "tp": r.tp, "exit_r": getattr(r, "exit_r", 0.4),
                          "buy": dict(r.buy), "exits": dict(r.exits),
                          "side": r.side} for r in self.cart]}
        try:
            with open(path, "w") as f:
                json.dump(data, f, indent=1)
            self._log(f"rows saved → trade_rows.json ({len(self.cart)} rows, "
                      f"saved {data['saved_at']})")
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

    def load_rows(self):
        """Manual restore (user ruling): REPLACE the trade list with the saved
        file after confirmation. Blocked while trading."""
        import json
        import os
        if self._trading:
            messagebox.showerror(
                "Load blocked",
                "Trading is running — a mid-session LOAD would desync the list "
                "from the running engines. Add rows manually instead.")
            return
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "trade_rows.json")
        try:
            with open(path) as f:
                data = json.load(f)
        except FileNotFoundError:
            messagebox.showerror("No save file",
                                 "trade_rows.json not found — SAVE ROWS first.")
            return
        except Exception as e:
            messagebox.showerror("Load failed", str(e))
            return
        rows = data.get("rows") or []
        if not rows:
            messagebox.showerror("Empty save", "The file contains no rows.")
            return
        if self.cart and not messagebox.askyesno(
                "Replace list?",
                f"LOAD will REPLACE the current {len(self.cart)} row(s) with the "
                f"{len(rows)} row(s) saved {data.get('saved_at', '?')}.\n\nContinue?"):
            return
        for iid in list(self.cart_tree.get_children()):
            self.cart_tree.delete(iid)
        self.cart = []
        added, skipped = 0, []
        for d in rows:
            sym = str(d.get("symbol") or "").strip().upper()
            if not sym or any(r.symbol == sym for r in self.cart):
                skipped.append(sym or "?")
                continue
            try:
                st = d.get("strike")
                st = float(st) if st not in (None, "") else None
            except (TypeError, ValueError):
                st = None
            buy_in = d.get("buy") or {}
            try:
                er = float(d["exit_r"]) if d.get("exit_r") not in (None, "") else 0.4
                if er <= 0:
                    er = 0.4
            except (TypeError, ValueError):
                er = 0.4
            row = TradeRow(
                sym, str(d.get("expiry") or ""), st,
                float(d.get("budget") or 500), int(d.get("om") or 5),
                float(d.get("tp") or 0.18),
                {"breakout": bool(buy_in.get("breakout", True)),
                 "ma": bool(buy_in.get("ma", True))},
                {k: bool((d.get("exits") or {}).get(k, True)) for k, _t in EXIT_ROWS},
                side=str(d.get("side") or "BOTH"), exit_r=er)
            row.iid = f"trade{self._cart_seq}"
            self._cart_seq += 1
            self.cart.append(row)
            self.cart_tree.insert("", "end", iid=row.iid, values=(
                row.symbol, row.expiry, row.strike_txt, f"{row.om}m",
                f"{row.tp * 100:g}%", f"${row.budget:.0f}", row.side))
            added += 1
        # ── EXPIRY NOTICE (owner-approved product fix): saved rows whose
        #    expiry < today (or missing) would silently fail every entry.
        #    Warn at load time; start_trading blocks on the same condition.
        _today = now_et().strftime("%Y-%m-%d")
        _stale = [(r.symbol, str(r.expiry)[:10] or "(none)") for r in self.cart
                  if not str(r.expiry)[:10] or str(r.expiry)[:10] < _today]
        if _stale:
            self._log(
                "WARNING — rows with EXPIRED/missing expiry: "
                + ", ".join(f"{s} {x}" for s, x in _stale)
                + " — UPDATE each row (click row → pick new date → UPDATE "
                  "SELECTED ROW) before START; START blocks on stale rows.")
        self._log(f"loaded {added} row(s) from trade_rows.json "
                  f"(saved {data.get('saved_at', '?')})"
                  + (f" — skipped: {', '.join(skipped)}" if skipped else ""))

    def _reset_selected_row_strike(self):
        """Second click on a pinned strike (un-pin): any selected trade-list
        row goes back to strike=AUTO — the engine re-picks the nearest strike
        to the trigger price at entry. Expiry and all other settings stay."""
        # skip while the ADD popup is open — that panel is for a NEW row and
        # must never silently edit a saved row behind it
        if any(isinstance(w, tk.Toplevel) for w in self.winfo_children()):
            return
        if not hasattr(self, "cart_tree"):
            return
        for iid in self.cart_tree.selection():
            row = next((r for r in self.cart if getattr(r, "iid", None) == iid), None)
            if row is None or row.strike is None:
                continue  # unknown row, or already AUTO
            row.strike = None
            if self.cart_tree.exists(iid):
                vals = list(self.cart_tree.item(iid, "values"))
                if len(vals) > 2:
                    vals[2] = "AUTO"
                    self.cart_tree.item(iid, values=vals)
            self._log(f"[un-pin] {row.symbol} row strike → AUTO "
                      "(engine picks nearest to trigger at entry)")
    # ------------------------------------------------------------- trading
    def _block(self, auto, title, msg):
        """START refused. auto=True (unattended): log only — a modal
        messagebox would freeze the unattended mainloop forever."""
        if auto:
            self._log("AUTO-START BLOCKED — " + title + ": " + msg)
        else:
            messagebox.showerror(title, msg)

    def _auto_tick(self):
        """30s heartbeat. Samples the trade list: ANY change (add, remove,
        or any field edit) observed since 09:20 ET cancels today's
        unattended start — the user is present and presses START themselves.
        Otherwise 09:30–09:45 ET weekday: one unattended start. After the
        session thread dies (12:05): back to the setup panel."""
        self.after(30000, self._auto_tick)
        sig = tuple(
            (getattr(r, "iid", ""), r.symbol, str(getattr(r, "expiry", ""))[:10],
             getattr(r, "strike", None), getattr(r, "budget", None),
             getattr(r, "om", None), getattr(r, "tp", None),
             getattr(r, "exit_r", 0.4),
             tuple(sorted((k, bool(v)) for k, v in getattr(r, "buy", {}).items())),
             tuple(sorted((k, bool(v)) for k, v in getattr(r, "exits", {}).items())),
             getattr(r, "side", "BOTH"))
            for r in self.cart)
        now = now_et()
        if hasattr(self, "_auto_status"):
            self._auto_status.set(self._auto_text(now))
        if self._cart_sig is None:
            self._cart_sig = sig  # first sample = baseline, not a change
        elif sig != self._cart_sig:
            self._cart_sig = sig
            self._cart_changed_at = now  # literally any list change counts
        if self._session_live and not self.engine_running:
            self._reset_to_setup()
            return
        if self.engine_running or self._session_live:
            return
        if not self._auto_enabled.get():
            return  # AUTO-START toggle is off
        if now.weekday() >= 5:
            return
        today = now.strftime("%Y-%m-%d")
        if self._auto_date == today:
            return
        m = now.hour * 60 + now.minute
        if m > 585:  # past 09:45 ET
            self._auto_date = today
            self._log("auto-start window (09:30–09:45 ET) missed — press START manually")
            return
        if m >= 570:  # 09:30 ET
            self._auto_date = today
            ch = self._cart_changed_at
            if ch is not None and ch.date() == now.date() \
                    and ch.hour * 60 + ch.minute >= 560:
                self._log("AUTO-START CANCELLED — trade list changed since 09:20 ET "
                          "(user present). Press ▶ START TRADING when ready.")
                return
            self._log("auto-start: starting today's session unattended "
                      "(rows in the trade list go live)")
            self.start_trading(auto=True)

    def _auto_text(self, now):
        """One-line top-bar indicator: will 09:30 ET fire unattended?
        Every branch states ON or OFF first — no ambiguity."""
        if self._session_live:
            return "AUTO-START — session live"
        if not self._auto_enabled.get():
            return "AUTO-START OFF — tick the box to arm"
        if now.weekday() >= 5:
            return "AUTO-START ON — weekend, no firing"
        m = now.hour * 60 + now.minute
        if m > 585:
            return "AUTO-START ON — outside today's 09:30–09:45 ET window"
        ch = self._cart_changed_at
        if (m >= 560 and ch is not None and ch.date() == now.date()
                and ch.hour * 60 + ch.minute >= 560):
            return "AUTO-START ON — CANCELLED (list changed after 09:20 ET)"
        today = now.strftime("%Y-%m-%d")
        if self._auto_date == today:
            return "AUTO-START ON — already fired or blocked today"
        if m >= 570:
            return "AUTO-START ON — firing…"
        if m >= 560:
            return f"AUTO-START ON — fires 09:30 ET (in {570 - m} min)"
        return "AUTO-START ON — armed, fires 09:30 ET"

    def _reset_to_setup(self):
        """Session over: rebuild the first-tab setup panel. Committed rows are
        kept (refilled into the fresh trade list) so tomorrow's auto-start
        trades them; uncommitted panel drafts are cleared."""
        self._session_live = False
        self.monitoring = False
        self.engines = {}
        self._sel_map = {}
        for q in (self.cmd_q, self.new_row_q, self.status_q):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
        self._build_setup_frame(self.main)
        self.start_btn.configure(state="normal")
        self._env_btn.configure(state="normal")
        self.log.configure(height=4)
        for row in self.cart:
            if not self.cart_tree.exists(row.iid):
                self.cart_tree.insert("", "end", iid=row.iid, values=(
                    row.symbol, row.expiry, row.strike_txt, f"{row.om}m",
                    f"{row.tp * 100:g}%", f"${row.budget:.0f}", row.side))
        self._cart_sig = None  # re-baseline after the rebuild
        self._cart_changed_at = None
        self._log("Session over — back to setup. Trade list kept for the next "
                  "session (refresh expiries if the guard flags them).")

    def _on_env_toggle(self):
        """ENV button: SIM (paper) <-> REAL (live). Locked while a session is
        running so the user is never misled about the active mode. REAL
        demands typing REAL plus the optional unlock password (memory only,
        never written to disk)."""
        if self.engine_running:
            self._log(f"ENV is locked ({self._env_mode}) while a session is running — "
                      "cannot switch mid-session.")
            return
        from tkinter import simpledialog
        if self._env_mode == "REAL":
            self._env_mode = "SIM"
            self._unlock_pw = None
            self._env_btn.configure(text="ENV: SIM (paper)", style="Env.Sim.TButton")
            self._log("ENV = SIM — no real orders.")
            return
        ans = simpledialog.askstring(
            "REAL MONEY",
            "Switch to REAL? Live orders will be placed with real money.\n"
            "Type REAL to confirm:", parent=self)
        if ans != "REAL":
            self._log("ENV change cancelled — staying SIM.")
            return
        pw = simpledialog.askstring(
            "Unlock password",
            "REAL unlock password (OpenD trade password; leave empty if "
            "your account does not need one):", show="*", parent=self)
        self._env_mode = "REAL"
        self._unlock_pw = pw or None
        self._env_btn.configure(text="ENV: REAL (LIVE)", style="Env.Real.TButton")
        if self.engine_running:
            self._log("ENV switched to REAL — running engines keep their env; "
                      "applies from the next START.")
        else:
            self._log("ENV = REAL — next START places LIVE orders. "
                      "Triple-check rows, budgets and the OpenD account.")

    def _ask_trade_mode(self):
        """Modal chooser shown on START. Returns "REAL", "SIM" or None
        (cancelled / window closed)."""
        choice = {"v": None}
        win = tk.Toplevel(self)
        win.title("Choose trading mode")
        win.transient(self)
        win.resizable(False, False)
        body = ttk.Frame(win, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="How do you want to trade this session?",
                  font=("Helvetica", 13, "bold")).pack(anchor="w")
        ttk.Label(body, text=f"{len(self.cart)} row(s) in the trade list.\n"
                             "PAPER = simulated account, no real money.\n"
                             "LIVE = real orders with REAL MONEY.",
                  justify="left").pack(anchor="w", pady=(6, 12))
        btns = ttk.Frame(body)
        btns.pack(fill="x")

        def _pick(v):
            choice["v"] = v
            win.destroy()

        paper_btn = ttk.Button(btns, text="📄 PAPER TRADE", style="Env.Sim.TButton",
                               command=lambda: _pick("SIM"))
        paper_btn.pack(side="left", expand=True, fill="x", ipady=4, padx=(0, 4))
        ttk.Button(btns, text="💰 LIVE (REAL MONEY)", style="Env.Real.TButton",
                   command=lambda: _pick("REAL")).pack(
            side="left", expand=True, fill="x", ipady=4, padx=4)
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(
            side="left", ipady=4, padx=(4, 0))
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.bind("<Escape>", lambda _e: win.destroy())
        paper_btn.focus_set()
        try:
            win.grab_set()
        except Exception:
            pass
        self.wait_window(win)
        return choice["v"]

    def _confirm_real_mode(self):
        """LIVE chosen at START: same safety confirmation as the ENV button
        (type REAL + optional unlock password, memory only). Returns True
        and switches ENV to REAL, or False if the user backs out."""
        from tkinter import simpledialog
        ans = simpledialog.askstring(
            "REAL MONEY",
            "Start LIVE trading? Orders will be placed with real money.\n"
            "Type REAL to confirm:", parent=self)
        if ans != "REAL":
            self._log("LIVE start cancelled — not confirmed. Nothing started.")
            return False
        pw = simpledialog.askstring(
            "Unlock password",
            "REAL unlock password (OpenD trade password; leave empty if "
            "your account does not need one):", show="*", parent=self)
        if pw is None:
            self._log("LIVE start cancelled at password prompt. Nothing started.")
            return False
        self._env_mode = "REAL"
        self._unlock_pw = pw or None
        self._env_btn.configure(text="ENV: REAL (LIVE)", style="Env.Real.TButton")
        self._log("Trading mode = LIVE (REAL MONEY) — this session places LIVE orders.")
        return True

    def _on_auto_toggle(self):
        """AUTO-START checkbox. Enabled = fires unattended 09:30–09:45 ET on
        trading days in the CURRENT env (SIM or REAL). In REAL mode enabling
        demands one explicit confirmation. Guards (empty / expired / changed
        list) still cancel the fire."""
        if self._auto_enabled.get():
            if getattr(self, "_env_mode", "SIM") == "REAL":
                ok = messagebox.askyesno(
                    "REAL auto-start",
                    "Enable UNATTENDED auto-start in REAL-MONEY mode?\n"
                    "Live orders will be placed at 09:30 ET with nobody watching.")
                if not ok:
                    self._auto_enabled.set(False)
                    self._log("auto-start enable cancelled — staying off.")
                    return
            self._log("auto-start ENABLED — fires 09:30–09:45 ET on trading days "
                      "(guards still apply: empty / expired / mid-edit lists cancel it).")
        else:
            self._log("auto-start disabled.")

    def start_trading(self, auto=False):
        if self.engine_running:
            return
        if not self.cart:
            self._block(auto, "Empty", "Add at least one trade first.")
            return
        bad = [r.symbol for r in self.cart if getattr(r, "side", "BOTH") == "NONE"]
        if bad:
            self._block(
                auto, "Direction",
                "These rows have CALL and PUT both unticked:\n  "
                + "\n  ".join(bad)
                + "\n\nA direction-less row must not start — tick CALL, PUT or both, "
                  "then UPDATE SELECTED ROW (or re-add).")
            return
        # ── EXPIRY GUARD: a saved row whose expiry < today would silently
        #    fail every entry (pick_option queries a chain that no longer
        #    exists). Block START and name the stale rows.
        today = now_et().strftime("%Y-%m-%d")
        stale = [(r.symbol, r.expiry) for r in self.cart
                 if str(r.expiry)[:10] < today]
        if stale:
            self._block(
                auto, "Expired rows",
                "These rows have an expiry BEFORE today (" + today + "):\n  "
                + "\n  ".join(f"{s}: {x}" for s, x in stale)
                + "\n\nEntries would silently fail — UPDATE each row's expiry "
                  "(click row → pick date → UPDATE SELECTED ROW) or re-add, "
                  "then START again.")
            return
        # ── TRADING MODE: a manual START always asks LIVE (real money) or
        #    PAPER and trades in the chosen mode. Unattended auto-start
        #    cannot ask — it keeps using the current ENV button setting.
        if not auto:
            mode = self._ask_trade_mode()
            if mode is None:
                self._log("START cancelled — no trading mode chosen.")
                return
            if mode == "REAL":
                if not self._confirm_real_mode():
                    return
            else:
                self._env_mode = "SIM"
                self._unlock_pw = None
                self._env_btn.configure(text="ENV: SIM (paper)", style="Env.Sim.TButton")
                self._log("Trading mode = PAPER (simulated) — no real orders.")
        self.engine_running = True
        self._trading = True
        self._snapshot_rows_dated()
        self._session_live = True
        self.start_btn.configure(state="disabled")
        self._env_btn.configure(state="disabled")
        self._log(f"Starting {len(self.cart)} engine(s) — each with its own strategy.")
        self.engine_thread = threading.Thread(target=self._worker, daemon=True)
        self.engine_thread.start()
        self.after(1000, self._enter_monitor)
        self._trading_layout()

    def _worker(self):
        trader = None
        engines = {}
        try:
            cfg0 = bot.Config()
            cfg0.dry_run = False
            cfg0.trd_env = (TrdEnv.REAL if getattr(self, "_env_mode", "SIM") == "REAL"
                            else TrdEnv.SIMULATE)
            if cfg0.trd_env == TrdEnv.REAL:
                cfg0.unlock_password = getattr(self, "_unlock_pw", None)
                self.status_q.put(("log",
                                   "*** REAL-MONEY MODE — this session places LIVE orders ***"))
            else:
                self.status_q.put(("log", "SIM mode — no real orders."))
            cfg0.option_data_source = "futu"
            cfg0.option_code = None
            cfg0.only_side = "BOTH"
            cfg0.allow_reentry = False
            trader = bot.Trader(cfg0)

            def _spawn(row, note=""):
                if row.symbol in engines:
                    self.status_q.put(("log",
                                       f"[skip] {row.symbol} — one engine per symbol, already running"))
                    return
                exit_r = float(getattr(row, "exit_r", 0.4) or 0.4)
                cfg = replace(cfg0,
                              symbols=(row.symbol,),
                              expiry_pick=row.expiry,
                              strike_target=row.strike,
                              budget_per_symbol=row.budget,
                              opening_minutes=row.om,
                              tp_pct=row.tp,
                              underlying_exit_r=exit_r,
                              buy_rule_breakout=row.buy["breakout"],
                              buy_rule_ma=row.buy["ma"],
                              only_side=row.side)
                eng = bot.SymbolEngine(cfg, trader, row.symbol)
                eng.gui_rules = dict(row.exits)  # per-symbol exits (Patch M1)
                engines[row.symbol] = eng
                self.status_q.put(("log",
                                   f"engine {row.symbol}: {row.om}m | TP {row.tp * 100:g}% | "
                                   f"±{exit_r:g}R | ${row.budget:.0f}/sym | side={row.side} | "
                                   f"buy={row.buy_txt} | "
                                   f"exits={sum(row.exits.values())}/8 ON"
                                   + (f"  {note}" if note else "")))

            for row in self.cart:
                try:
                    _spawn(row)
                except Exception as e:
                    self.status_q.put(("log", f"{row.symbol} failed to start: {e}"))
            self.engines = engines
            self.status_q.put(("log", f"{len(engines)} engines created — waiting for 09:30 ET…"))
            h, m = map(int, cfg0.eod_flat_hhmm.split(":"))
            eh, em = map(int, cfg0.session_end.split(":"))
            eod_logged = False
            while True:
                now = now_et()
                if now.weekday() >= 5:
                    time.sleep(10)
                    continue
                open_dt = now.replace(hour=9, minute=30, second=0, microsecond=0)
                eod_dt = now.replace(hour=h, minute=m, second=0, microsecond=0)
                end_dt = now.replace(hour=eh, minute=em, second=0, microsecond=0)
                if now >= end_dt:
                    break
                if now < open_dt:
                    try:
                        while True:
                            self._do_cmd(self.cmd_q.get_nowait())
                    except queue.Empty:
                        pass
                    try:
                        while True:
                            row = self.new_row_q.get_nowait()
                            try:
                                _spawn(row, "(added pre-open)")
                            except Exception as e:
                                self.status_q.put(("log", f"{row.symbol} failed to start: {e}"))
                    except queue.Empty:
                        pass
                    self.status_q.put(("status", "pre-open",
                                       [self._snap(e) for e in engines.values()]))
                    time.sleep(2)
                    continue
                try:
                    while True:
                        self._do_cmd(self.cmd_q.get_nowait())
                except queue.Empty:
                    pass
                try:
                    while True:
                        row = self.new_row_q.get_nowait()
                        try:
                            _spawn(row, "(added mid-session — catches up range from history)")
                        except Exception as e:
                            self.status_q.put(("log", f"{row.symbol} failed to start: {e}"))
                except queue.Empty:
                    pass
                for eng in engines.values():
                    try:
                        eng.poll(now)
                    except Exception as e:
                        self.status_q.put(("log", f"{eng.symbol} poll error: {e}"))
                self.status_q.put(("status", "running",
                                   [self._snap(eng) for eng in engines.values()]))
                if now >= eod_dt and not eod_logged:
                    eod_logged = True
                    for eng in engines.values():
                        if eng.position is not None:
                            eng.eod_flat()
                    self.status_q.put(("log", "12:00 ET — hard flatten executed."))
                # minute-aligned cadence (mirrors main.py CLI loop), but wake
                # every 0.5s to process manual GUI commands (FLATTEN / LIMIT /
                # REMOVE / EDIT) immediately without extra OpenD kline queries
                _sl = cfg0.poll_sec
                _sl = ((1 - int(time.time())) % _sl) or _sl
                _wake = time.time() + _sl
                while time.time() < _wake:
                    _did = False
                    try:
                        while True:
                            self._do_cmd(self.cmd_q.get_nowait())
                            _did = True
                    except queue.Empty:
                        pass
                    try:
                        while True:
                            row = self.new_row_q.get_nowait()
                            try:
                                _spawn(row, "(added mid-session — catches up range from history)")
                                _did = True
                            except Exception as e:
                                self.status_q.put(("log", f"{row.symbol} failed to start: {e}"))
                    except queue.Empty:
                        pass
                    if _did:
                        self.status_q.put(("status", "running",
                                           [self._snap(eng) for eng in engines.values()]))
                    _rem = _wake - time.time()
                    if _rem > 0:
                        time.sleep(min(0.5, _rem))
        except Exception as e:
            logging.getLogger().critical("ENGINE CRASHED", exc_info=True)
            self.status_q.put(("log", f"ENGINE CRASHED: {e}"))
        finally:
            self._trading = False
            if trader is not None:
                try:
                    trader.close()
                except Exception:
                    pass
            self.engine_running = False
            self.status_q.put(("log", "Engine stopped."))

    def _do_cmd(self, cmd):
        try:
            if cmd[0] == "FLATTEN":
                eng = cmd[1]
                if eng.position is not None:
                    eng._close("manual flatten (GUI)")
                    self.status_q.put(("log", f"{eng.symbol}: manual MARKET flatten sent."))
            elif cmd[0] == "LIMIT":
                eng, px = cmd[1], cmd[2]
                if eng.position is not None:
                    try:
                        pos = eng.position
                        pos["tp_price"] = px  # never snap back to the old price on next poll
                        if pos.get("tp_order_id"):
                            old_oid = pos.pop("tp_order_id")
                            _cancel = getattr(eng.trader, "cancel_and_wait", eng.trader.cancel)
                            _cancel(old_oid)
                        held = eng.trader.position_qty(pos["option_code"])
                        if held is not None and held <= 0:
                            self.status_q.put(("log",
                                               f"{eng.symbol}: already flat (previous order filled) — LIMIT not placed."))
                        else:
                            qty = int(held) if held else int(pos["qty"])
                            try:
                                oid = eng.trader.place(pos["option_code"], bot.TrdSide.SELL,
                                                       qty, px, remark="ob-manual")
                            except Exception as e1:
                                if "insufficient" in str(e1).lower():
                                    time.sleep(1.5)
                                    oid = eng.trader.place(pos["option_code"], bot.TrdSide.SELL,
                                                           qty, px, remark="ob-manual")
                                else:
                                    raise
                            pos["tp_order_id"] = oid
                            pos["tp_price"] = px
                            self.status_q.put(("log", f"{eng.symbol}: manual limit sell {px:.2f} (id {oid})."))
                    except Exception as e:
                        self.status_q.put(("log", f"{eng.symbol}: LIMIT sell FAILED: {e}"))
                else:
                    self.status_q.put(("log", f"{eng.symbol}: no open position — LIMIT ignored."))
            elif cmd[0] == "REMOVE":
                eng = cmd[1]
                if eng.position is not None:
                    eng._close("removed by user (GUI)")
                    self.status_q.put(("log", f"{eng.symbol}: MARKET flatten sent before removal."))
                if eng.position is not None:
                    self.status_q.put(("log", f"{eng.symbol}: still holds a position — NOT "
                                              "removed. Check the account, then retry."))
                else:
                    if self.engines.get(eng.symbol) is eng:
                        self.engines.pop(eng.symbol, None)
                    self.status_q.put(("removed", eng.symbol))
            elif cmd[0] == "EDIT":
                eng, ch = cmd[1], cmd[2]
                msgs = []
                if eng.state == "DONE":
                    msgs.append("engine DONE — no more entries today")
                if eng.position is not None:
                    msgs.append("position open — entry-side edits won't apply today")
                eng.cfg.budget_per_symbol = ch["budget"]
                old_tp = eng.cfg.tp_pct
                eng.cfg.tp_pct = ch["tp"]
                if ch.get("side") and eng.cfg.only_side != ch["side"]:
                    eng.cfg.only_side = ch["side"]
                    msgs.append(f"direction → {ch['side']} (next entry honours it; "
                                "an open position is untouched)")
                if ch.get("exit_r") is not None:
                    eng.cfg.underlying_exit_r = float(ch["exit_r"])
                    msgs.append(f"±{eng.cfg.underlying_exit_r:g}R")
                msgs.append(f"TP {ch['tp'] * 100:g}% | ${ch['budget']:g}/sym")
                # rule-1 immediate re-arm: live position + % changed → cancel
                # the resting TP and place the new price right now (no poll wait)
                if eng.position is not None and ch["tp"] != old_tp:
                    pos = eng.position
                    px = bot._tick_round(float(pos["entry_price"]) * (1 + ch["tp"]))
                    pos["tp_price"] = px  # never snap back to old TP on next poll
                    if pos.get("tp_order_id"):
                        try:
                            _cancel = getattr(eng.trader, "cancel_and_wait", eng.trader.cancel)
                            _cancel(pos["tp_order_id"])
                        except Exception:
                            pass
                        pos["tp_order_id"] = None
                    held = eng.trader.position_qty(pos["option_code"])
                    if held is not None and held <= 0:
                        msgs.append("TP filled during re-arm — nothing re-placed")
                    elif eng._rule("tp"):
                        try:
                            try:
                                oid = eng.trader.place(pos["option_code"], bot.TrdSide.SELL,
                                                       int(pos["qty"]), px, remark="ob-takeprofit")
                            except Exception as e1:
                                if "insufficient" in str(e1).lower():
                                    time.sleep(1.5)
                                    oid = eng.trader.place(pos["option_code"], bot.TrdSide.SELL,
                                                           int(pos["qty"]), px, remark="ob-takeprofit")
                                else:
                                    raise
                            pos["tp_order_id"] = oid
                            pos["tp_price"] = px
                            msgs.append(f"TP re-armed @ {px:.2f} immediately")
                        except Exception as e2:
                            msgs.append(f"TP re-place failed ({e2}) — poll re-arms ≤10s")
                    else:
                        msgs.append(f"TP rule off — will arm @ {px:.2f} when ticked")
                if eng.H is None:
                    eng.cfg.opening_minutes = ch["om"]
                    msgs.append(f"range {ch['om']}m")
                else:
                    msgs.append(f"range kept {eng.cfg.opening_minutes}m (already locked)")
                eng.cfg.buy_rule_breakout = ch["buy"]["breakout"]
                eng.cfg.buy_rule_ma = ch["buy"]["ma"]
                msgs.append("buy=" + ("+".join(k for k, v in ch["buy"].items() if v) or "none"))
                if ch.get("expiry"):
                    eng.cfg.expiry_pick = ch["expiry"]
                    msgs.append(f"expiry → {ch['expiry']}")
                if ch.get("strike") is not None:
                    eng.cfg.strike_target = ch["strike"]
                    msgs.append(f"strike → {ch['strike']:g}")
                self.status_q.put(("log", f"{eng.symbol} EDITED: " + " | ".join(msgs)))
        except Exception as e:
            self.status_q.put(("log", f"Manual command failed: {e}"))

    def _snap(self, eng):
        pos = eng.position or {}
        bid = ask = last = 0.0
        oc = pos.get("option_code")
        if oc:
            try:
                s = eng.trader.snapshot(oc)
                bid, ask, last = _f(s.get("bid_price")), _f(s.get("ask_price")), _f(s.get("last_price"))
            except Exception:
                pass
        entry, qty = _f(pos.get("entry_price")), int(pos.get("qty") or 0)
        mid = (bid + ask) / 2 if (bid > 0 and ask > 0) else last
        if entry > 0 and mid > 0 and qty:
            pnl = (mid - entry) / entry * 100
        else:
            pnl = getattr(eng, "last_exit_pct", None)
        return {"symbol": eng.symbol, "state": eng.state, "pos": eng.position is not None,
                "dir": pos.get("direction", ""), "oc": oc or "—", "qty": qty,
                "entry": entry, "tp": _f(pos.get("tp_price")), "bid": bid, "ask": ask,
                "pnl": pnl, "stock": eng.last_close or 0.0,
                "H": eng.H, "L": eng.L, "R": eng.R, "om": eng.cfg.opening_minutes,
                "reason": eng.disabled_reason or ""}

    # ------------------------------------------------------------- monitor
    def _enter_monitor(self):
        if self.monitoring:
            return
        self.monitoring = True
        prev_id = getattr(self, "_chain_refresh_after", None)
        if prev_id is not None:
            try:
                self.after_cancel(prev_id)
            except Exception:
                pass
            self._chain_refresh_after = None
        for ch in self.main.winfo_children():
            ch.destroy()
        self.main.columnconfigure(0, weight=5)
        self.main.columnconfigure(1, weight=2)
        left = ttk.LabelFrame(self.main, text="Live monitor (all engines)", padding=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        cols = ("symbol", "state", "dir", "option", "qty", "entry", "tp", "bid", "ask", "pnl", "stock")
        self.mon_tree = ttk.Treeview(left, columns=cols, show="headings")
        for col, txt, w in (("symbol", "Sym", 70), ("state", "State", 90), ("dir", "Dir", 60),
                            ("option", "Option", 210), ("qty", "Qty", 45), ("entry", "Entry", 60),
                            ("tp", "TP", 60), ("bid", "Bid", 60), ("ask", "Ask", 60),
                            ("pnl", "P/L %", 70), ("stock", "Stock", 70)):
            self.mon_tree.heading(col, text=txt)
            self.mon_tree.column(col, width=w, anchor="center")
        self.mon_tree.grid(row=0, column=0, sticky="nsew")
        self.mon_tree.bind("<<TreeviewSelect>>", self._on_mon_select)
        self.mon_status = ttk.Label(left, text="waiting…")
        self.mon_status.grid(row=1, column=0, sticky="w", pady=(6, 0))

        # ── BUG#1 FIX (option 2): _enter_monitor destroys the setup panel,
        #    which took cart_tree with it — add_to_cart's cart_tree.insert then
        #    crashed (TclError) on every mid-session ADD. Re-host a compact
        #    trade list here, pre-filled with the existing cart rows, so
        #    add_to_cart (L695) and the dialog reuse (L317 guard) both work.
        cband = ttk.LabelFrame(self.main, text="Trade list (mid-session adds appear here)",
                               padding=4)
        cband.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        cband.columnconfigure(0, weight=1)
        cols2 = ("symbol", "expiry", "strike", "rng", "tp", "budget", "side")
        self.cart_tree = ttk.Treeview(cband, columns=cols2, show="headings", height=3)
        for col, txt, w in (("symbol", "Sym", 70), ("expiry", "Expiry", 90),
                            ("strike", "Strike", 60), ("rng", "Rng", 45),
                            ("tp", "TP", 45), ("budget", "Budget", 60), ("side", "Side", 60)):
            self.cart_tree.heading(col, text=txt)
            self.cart_tree.column(col, width=w, anchor="center")
        self.cart_tree.grid(row=0, column=0, sticky="ew")
        for row in self.cart:
            self.cart_tree.insert("", "end", iid=row.iid, values=(
                row.symbol, row.expiry, row.strike_txt, f"{row.om}m",
                f"{row.tp * 100:g}%", f"${row.budget:.0f}", row.side))

        right = ttk.LabelFrame(self.main, text="Selected symbol — controls & live strategy", padding=10)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        rb = ttk.Frame(right);
        rb.grid(row=0, column=0, sticky="ew")
        rb.columnconfigure(0, weight=1);
        rb.columnconfigure(1, weight=1)
        ttk.Button(rb, text="FLATTEN ALL (MARKET)", command=self.flatten_all).grid(
            row=0, column=0, sticky="ew", ipady=5, padx=(0, 4))
        ttk.Button(rb, text="FLATTEN SELECTED", command=self.flatten_sel).grid(
            row=0, column=1, sticky="ew", ipady=5)
        lr = ttk.Frame(right);
        lr.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        ttk.Label(lr, text="Limit sell selected @ $").pack(side="left")
        ttk.Entry(lr, textvariable=self.manual_limit_var, width=8).pack(side="left", padx=4)
        ttk.Button(lr, text="PLACE / REPLACE", command=self.limit_sel).pack(side="left")
        ttk.Button(lr, text="📜 10-DAY LOG", command=self._open_history).pack(
            side="left", padx=(10, 0))
        addrm = ttk.Frame(right)
        addrm.grid(row=2, column=0, sticky="ew", pady=(6, 8))
        addrm.columnconfigure(0, weight=1)
        addrm.columnconfigure(1, weight=1)
        ttk.Button(addrm, text="＋ ADD SYMBOL (mid-session)", command=self._open_add_dialog).grid(
            row=0, column=0, sticky="ew", ipady=4, padx=(0, 4))
        ttk.Button(addrm, text="✕ REMOVE SELECTED", command=self.remove_sel).grid(
            row=0, column=1, sticky="ew", ipady=4)

        ttk.Label(right, text="— Strategy of SELECTED symbol —",
                  font=("Helvetica", 11, "bold")).grid(row=3, column=0, sticky="w")
        b1 = ttk.Frame(right);
        b1.grid(row=4, column=0, sticky="w", pady=(4, 0))
        ttk.Label(b1, text="Budget $").pack(side="left")
        ttk.Entry(b1, textvariable=self.ed_budget, width=8).pack(side="left", padx=4)
        ttk.Label(b1, text="Expiry (blank=keep)").pack(side="left", padx=(8, 0))
        ttk.Entry(b1, textvariable=self.ed_expiry, width=11).pack(side="left", padx=4)
        b2 = ttk.Frame(right);
        b2.grid(row=5, column=0, sticky="w")
        ttk.Label(b2, text="Strike (blank=keep/ATM)").pack(side="left")
        ttk.Entry(b2, textvariable=self.ed_strike, width=8).pack(side="left", padx=4)
        rg = ttk.Frame(right);
        rg.grid(row=6, column=0, sticky="w", pady=(2, 0))
        ttk.Label(rg, text="Range:").pack(side="left")
        for v in RANGE_CHOICES:
            ttk.Radiobutton(rg, text=f"{v}m", variable=self.ed_range_mode, value=v).pack(side="left")
        ttk.Radiobutton(rg, text="Custom", variable=self.ed_range_mode, value="custom").pack(side="left")
        ttk.Entry(rg, textvariable=self.ed_custom_range, width=3).pack(side="left")
        tp1 = ttk.Frame(right);
        tp1.grid(row=7, column=0, sticky="w")
        for v in TP_CHOICES[:5]:
            ttk.Radiobutton(tp1, text=f"{v}%", variable=self.ed_tp_mode, value=v).pack(side="left")
        tp2 = ttk.Frame(right);
        tp2.grid(row=8, column=0, sticky="w")
        for v in TP_CHOICES[5:]:
            ttk.Radiobutton(tp2, text=f"{v}%", variable=self.ed_tp_mode, value=v).pack(side="left")
        ttk.Radiobutton(tp2, text="Custom", variable=self.ed_tp_mode, value="custom").pack(side="left")
        ttk.Entry(tp2, textvariable=self.ed_custom_tp, width=4).pack(side="left")
        ttk.Label(tp2, text="%").pack(side="left")
        bg = ttk.Frame(right);
        bg.grid(row=9, column=0, sticky="w", pady=(4, 0))
        ttk.Label(bg, text="Buy rules:", font=("Helvetica", 11, "bold")).pack(side="left")
        ttk.Checkbutton(bg, text="Breakout", variable=self.ed_buy["breakout"]).pack(side="left")
        ttk.Checkbutton(bg, text="All-MAs", variable=self.ed_buy["ma"]).pack(side="left")
        sg = ttk.Frame(right);
        sg.grid(row=10, column=0, sticky="w", pady=(4, 0))
        ttk.Label(sg, text="Direction:", font=("Helvetica", 11, "bold")).pack(side="left")
        ttk.Checkbutton(sg, text="CALL", variable=self.ed_side["CALL"]).pack(side="left")
        ttk.Checkbutton(sg, text="PUT", variable=self.ed_side["PUT"]).pack(side="left")

        ttk.Label(right, text="Selling rules (apply instantly):",
                  font=("Helvetica", 11, "bold")).grid(row=11, column=0, sticky="w", pady=(6, 0))
        self.live_checks = {}
        eg = ttk.Frame(right);
        eg.grid(row=12, column=0, sticky="w")
        for i, (key, _text) in enumerate(EXIT_ROWS):
            v = tk.BooleanVar(value=True)
            self.live_checks[key] = v
            if key == "r04":
                rf = ttk.Frame(eg)
                rf.grid(row=i // 2, column=i % 2, sticky="w")
                ttk.Checkbutton(rf, text="±", variable=v, command=self._live_toggle).pack(side="left")
                er_ent = ttk.Entry(rf, textvariable=self.ed_exit_r, width=4)
                er_ent.pack(side="left")
                er_ent.bind("<Return>", lambda _e: self._apply_edit())
                ttk.Label(rf, text="R touch").pack(side="left")
            else:
                ttk.Checkbutton(eg, text=EXIT_SHORT[key], variable=v, command=self._live_toggle).grid(
                    row=i // 2, column=i % 2, sticky="w")

        ttk.Button(right, text="✓ APPLY STRATEGY CHANGES", command=self._apply_edit).grid(
            row=13, column=0, sticky="ew", ipady=5, pady=(8, 2))
        ttk.Label(right, text="Click a monitor row to load its settings. Expiry/Strike apply "
                              "before the first entry; range can't change once locked; to move "
                              "an existing TP order use the limit-sell box above.",
                  foreground="#555", wraplength=330, justify="left").grid(
            row=14, column=0, sticky="w", pady=(6, 0))

    def _on_mon_select(self, _e=None):
        eng = self._sel_engine()
        if eng is None:
            return
        cfg = eng.cfg
        self.ed_budget.set(f"{cfg.budget_per_symbol:g}" if cfg.budget_per_symbol else "500")
        om = cfg.opening_minutes
        self.ed_range_mode.set(str(om) if om in (5, 7, 10) else "custom")
        self.ed_custom_range.set(str(om))
        tp_pct = cfg.tp_pct * 100
        if tp_pct == int(tp_pct) and str(int(tp_pct)) in TP_CHOICES:
            self.ed_tp_mode.set(str(int(tp_pct)))
        else:
            self.ed_tp_mode.set("custom")
            self.ed_custom_tp.set(f"{tp_pct:g}")
        self.ed_exit_r.set(f"{cfg.underlying_exit_r:g}" if cfg.underlying_exit_r > 0 else "0.4")
        self.ed_buy["breakout"].set(bool(cfg.buy_rule_breakout))
        self.ed_buy["ma"].set(bool(cfg.buy_rule_ma))
        _side = getattr(cfg, "only_side", "BOTH")
        self.ed_side["CALL"].set(_side in ("CALL", "BOTH"))
        self.ed_side["PUT"].set(_side in ("PUT", "BOTH"))
        self.ed_expiry.set("")
        self.ed_strike.set("")
        for key, var in self.live_checks.items():
            var.set(bool(eng.gui_rules.get(key, True)))
        self.mon_status.configure(
            text=f"{eng.symbol}: {cfg.opening_minutes}m | TP {cfg.tp_pct * 100:g}% "
                 f"| dir {getattr(cfg, 'only_side', 'BOTH')} | editing live")

    def _live_toggle(self):
        eng = self._sel_engine()
        if eng is None:
            messagebox.showerror("No selection", "Click a row in the monitor first.")
            return
        for key, var in self.live_checks.items():
            eng.gui_rules[key] = bool(var.get())
        self._log(f"{eng.symbol}: exits={sum(eng.gui_rules.values())}/8 ON "
                  f"(applies next poll — needs Patch M1 in main.py)")

    def _sel_engine(self):
        sel = self.mon_tree.selection()
        return self._sel_map.get(sel[0]) if sel else None

    def flatten_all(self):
        for eng in list(self.engines.values()):  # list(): REMOVE may pop concurrently
            if eng.position is not None:
                self.cmd_q.put(("FLATTEN", eng))

    def flatten_sel(self):
        eng = self._sel_engine()
        if eng is None:
            messagebox.showerror("No selection", "Click a row in the monitor first.")
        elif eng.position is not None:
            self.cmd_q.put(("FLATTEN", eng))

    def remove_sel(self):
        """Monitor: drop the selected symbol from this session AND the trade
        list (user changed their mind). An open position is flattened at
        MARKET first; the engine is only removed once flat."""
        eng = self._sel_engine()
        if eng is None:
            messagebox.showerror("No selection", "Click a row in the monitor first.")
            return
        if eng.position is not None:
            msg = (f"{eng.symbol} has an OPEN position.\n\n"
                   "It will be FLATTENED at MARKET, then the symbol is removed "
                   "from monitoring and from the trade list.\n\nContinue?")
        else:
            msg = (f"Stop monitoring {eng.symbol} and remove it from the trade "
                   "list? It will not trade this session.")
        if not messagebox.askyesno("Remove symbol", msg):
            return
        self.cmd_q.put(("REMOVE", eng))
        self._log(f"{eng.symbol}: REMOVE queued — engine drops it on its next sweep.")

    def _drop_symbol_rows(self, symbol):
        """GUI side of REMOVE: delete the symbol's rows from the trade list
        and its row from the monitor table."""
        for r in [r for r in self.cart if r.symbol == symbol]:
            self.cart.remove(r)
            try:
                if self.cart_tree.exists(r.iid):
                    self.cart_tree.delete(r.iid)
            except Exception:
                pass
        try:
            for i in self.mon_tree.get_children():
                if self.mon_tree.item(i, "values")[0] == symbol:
                    self.mon_tree.delete(i)
                    self._sel_map.pop(i, None)
        except Exception:
            pass
        self._log(f"{symbol}: removed from monitoring and the trade list.")

    def limit_sel(self):
        eng = self._sel_engine()
        if eng is None:
            messagebox.showerror("No selection", "Click a row in the monitor first.")
            return
        try:
            px = float(self.manual_limit_var.get().strip())
            if px <= 0:
                raise ValueError
        except Exception:
            messagebox.showerror("Invalid", "Enter a valid price, e.g. 4.35")
            return
        self.cmd_q.put(("LIMIT", eng, px))
        self._log("LIMIT sell %s @ %.2f queued — engine places it on its next sweep"
                  % (eng.symbol, px))

    def _snapshot_rows_dated(self):
        """Request A: on START snapshot rows to trade_rows_YYYY-MM-DD.json and
        prune dated snapshots older than 10 days. trade_rows.json untouched."""
        import json, os, glob, re
        from datetime import timedelta
        base = os.path.dirname(os.path.abspath(__file__))
        data = {"saved_at": now_et().strftime("%Y-%m-%d %H:%M:%S"),
                "rows": [{"symbol": r.symbol, "expiry": r.expiry,
                          "strike": r.strike, "budget": r.budget, "om": r.om,
                          "tp": r.tp, "exit_r": getattr(r, "exit_r", 0.4),
                          "buy": dict(r.buy), "exits": dict(r.exits),
                          "side": r.side} for r in self.cart]}
        path = os.path.join(base, "trade_rows_%s.json"
                            % now_et().strftime("%Y-%m-%d"))
        try:
            with open(path, "w") as f:
                json.dump(data, f, indent=1)
            self._log("day snapshot → %s (%d rows)"
                      % (os.path.basename(path), len(self.cart)))
        except Exception as e:
            self._log("day snapshot failed: %s" % e)
        cutoff = (now_et() - timedelta(days=10)).strftime("%Y-%m-%d")
        for p in glob.glob(os.path.join(base, "trade_rows_????-??-??.json")):
            m = re.search(r"trade_rows_(\d{4}-\d{2}-\d{2})\.json$", p)
            if m and m.group(1) < cutoff:
                try:
                    os.remove(p)
                    self._log("pruned old snapshot %s" % os.path.basename(p))
                except Exception:
                    pass
        try:
            self._rows_sig = self._cart_sig()
        except Exception:
            pass  # fingerprint is bookkeeping - must never block START

    def _open_log_folder(self):
        """Open the logs folder (Explorer/Finder) — one click for the user to
        find bot_YYYY-MM-DD.log and send it over."""
        import subprocess
        os.makedirs(_LOGS_DIR, exist_ok=True)
        try:
            if sys.platform.startswith("win"):
                os.startfile(_LOGS_DIR)  # Windows Explorer
            elif sys.platform == "darwin":
                subprocess.Popen(["open", _LOGS_DIR])
            else:
                subprocess.Popen(["xdg-open", _LOGS_DIR])
        except Exception as e:
            messagebox.showerror("Log folder", str(e))

    def _cart_sig(self):
        """Fingerprint of the trade list — any change (add / remove / UPDATE
        SELECTED ROW / un-pin / LOAD / mid-session ADD) alters it, and the
        GUI tick auto-saves a fresh dated snapshot (user request)."""
        rows = getattr(self, "cart", []) or []
        if not rows:
            return ""
        return repr([(r.symbol, r.expiry, r.strike, r.budget, r.om, r.tp,
                      getattr(r, "exit_r", 0.4),
                      sorted(r.buy.items()), sorted(r.exits.items()), r.side)
                     for r in rows])

    def _open_history(self):
        """Request B: last-10-days closed trades from trade_history.jsonl
        (engine appends one line per close) + dated snapshot list."""
        import json, os
        from datetime import timedelta
        base = os.path.dirname(os.path.abspath(__file__))
        top = tk.Toplevel(self)
        top.title("Trade history — last 10 days")
        top.geometry("980x430")
        cols = ("date", "time_et", "symbol", "option", "qty", "entry",
                "exit", "pnl_pct", "reason", "mode")
        widths = (80, 70, 70, 170, 50, 60, 60, 70, 240, 55)
        tree = ttk.Treeview(top, columns=cols, show="headings")
        for c, w in zip(cols, widths):
            tree.heading(c, text=c)
            tree.column(c, width=w, anchor="w")
        tree.pack(fill="both", expand=True)
        cutoff = (now_et() - timedelta(days=10)).strftime("%Y-%m-%d")
        path = os.path.join(base, "trade_history.jsonl")
        n = 0
        if os.path.exists(path):
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    if r.get("mode") == "dry":
                        continue  # harness test junk - never show
                    if str(r.get("date") or "") < cutoff:
                        continue
                    tree.insert("", "end", values=(
                        r.get("date"), r.get("time_et"), r.get("symbol"),
                        r.get("option"), r.get("qty"), r.get("entry"),
                        r.get("exit"), r.get("pnl_pct"), r.get("reason"),
                        r.get("mode")))
                    n += 1
        snaps = sorted(x for x in os.listdir(base)
                       if x.startswith("trade_rows_") and x.endswith(".json"))
        ttk.Label(top, text="%d closed trade(s) in the last 10 days · row snapshots: %s"
                  % (n, ", ".join(snaps[-10:]) or "none")).pack(fill="x")

    def _apply_edit(self):
        eng = self._sel_engine()
        if eng is None:
            messagebox.showerror("No selection", "Click a row in the monitor first.")
            return
        try:
            budget = float(self.ed_budget.get().strip())
            if budget <= 0:
                raise ValueError("budget must be > 0")
            if self.ed_range_mode.get() == "custom":
                om = int(self.ed_custom_range.get().strip())
                if not 1 <= om <= 30:
                    raise ValueError("custom range 1–30 min")
            else:
                om = int(self.ed_range_mode.get())
            txt = (self.ed_custom_tp.get().strip().rstrip("%").strip()
                   if self.ed_tp_mode.get() == "custom" else self.ed_tp_mode.get())
            tp = float(txt) / 100.0
            if not (0.01 <= tp <= 5.0):
                raise ValueError("TP out of range (1%–500%)")
            exit_r = self._exit_r(self.ed_exit_r.get())
            buy = {k: bool(v.get()) for k, v in self.ed_buy.items()}
            if not any(buy.values()):
                raise ValueError("tick at least one buying rule")
            if self.ed_side["CALL"].get() and self.ed_side["PUT"].get():
                side = "BOTH"
            elif self.ed_side["CALL"].get():
                side = "CALL"
            elif self.ed_side["PUT"].get():
                side = "PUT"
            else:
                raise ValueError("tick CALL, PUT or both — a direction-less "
                                 "row must not run")
            expiry = self.ed_expiry.get().strip()[:10]
            strike = (float(self.ed_strike.get().strip())
                      if self.ed_strike.get().strip() else None)
            if strike is not None and strike <= 0:
                raise ValueError("strike must be a positive price")
        except ValueError as e:
            messagebox.showerror("Invalid settings", str(e))
            return
        except Exception:
            messagebox.showerror("Invalid settings", "check budget/strike/OM/TP numbers")
            return
        self.cmd_q.put(("EDIT", eng, {"budget": budget, "om": om, "tp": tp,
                                      "exit_r": exit_r,
                                      "buy": buy, "expiry": expiry, "strike": strike,
                                      "side": side}))
        self._log(f"{eng.symbol}: strategy change queued — applied on the engine's next poll.")
        # SYNC-BACK: the trade-list row is tomorrow's launch manifest — write
        # the edit into it (main thread: rows are read only by main-thread
        # code) so the next session's auto-start inherits today's changes.
        row = next((r for r in self.cart if r.symbol == eng.symbol), None)
        if row is not None:
            row.budget, row.tp, row.om, row.side = budget, tp, om, side
            row.exit_r = exit_r
            row.buy = dict(buy)
            if expiry:
                row.expiry = expiry
            if strike is not None:
                row.strike = strike
            if self.cart_tree.exists(row.iid):
                self.cart_tree.item(row.iid, values=(
                    row.symbol, row.expiry, row.strike_txt, f"{row.om}m",
                    f"{row.tp * 100:g}%", f"${row.budget:.0f}", row.side))
            self._log(f"{eng.symbol}: trade list updated — next session inherits it.")

    def _trading_layout(self):
        """START pressed: grow the log for session-watching, paid for by the
        trade-list tree (3 visible rows + scrollbar) so the strategy panel
        keeps its full height and nothing clips."""
        self.log.configure(height=10)
        if hasattr(self, "cart_tree"):
            self.cart_tree.configure(height=3)
        self._log("log expanded for the session — trade list shows 3 rows (scrolls; click a row to load it)")

    def _open_add_dialog(self):
        if not self.engine_running:
            messagebox.showerror("Not trading", "Press ▶ START TRADING first, then add symbols here.")
            return
        # ── FIX 3 · PART 1: snapshot main-panel widget/var refs BEFORE the popup
        #    rebuilds them, so we can restore afterwards
        import tkinter as _tk
        from tkinter import ttk as _ttk
        self._pre_dialog_widgets = {
            k: v for k, v in vars(self).items()
            if isinstance(v, (_tk.Widget, _ttk.Widget, _tk.Variable))}
        win = tk.Toplevel(self)
        win.title("Add symbol mid-session — same panel as before START")
        win.geometry("1250x660")
        win.transient(self)
        frm = ttk.Frame(win, padding=10)
        frm.grid(row=0, column=0, sticky="nsew")
        win.rowconfigure(0, weight=1)
        win.columnconfigure(0, weight=1)
        self._build_setup_frame(frm, with_underlying=True)
        self._log("Setup panel opened — pick expiry/strike, set strategy, ADD TO TRADE LIST "
                  "(while trading, ADD starts the engine immediately).")
        # ── FIX 3 · PART 2: restore main-panel refs when the popup closes
        self._restore_widgets_after_dialog(win)

    def _restore_widgets_after_dialog(self, dlg):
        import tkinter as _tk
        from tkinter import ttk as _ttk
        before = getattr(self, "_pre_dialog_widgets", None)
        if not before:
            return
        stolen = {k: v for k, v in vars(self).items()
                  if isinstance(v, (_tk.Widget, _ttk.Widget, _tk.Variable))
                  and before.get(k) is not v}

        def _restore():
            for k in stolen:
                old = before.get(k)
                if old is None:
                    continue
                try:
                    # widgets may have been destroyed; Variables have no
                    # winfo_exists and are always safe to restore
                    alive = old.winfo_exists() if hasattr(old, "winfo_exists") else True
                except Exception:
                    alive = False
                if alive:
                    setattr(self, k, old)
            self._pre_dialog_widgets = None

        dlg.bind("<Destroy>",
                 lambda e: _restore() if str(e.widget) == str(dlg) else None)

    def _poll_queue(self):
        try:
            while True:
                item = self.status_q.get_nowait()
                if item[0] == "log":
                    self._log(item[1])
                elif item[0] == "removed":
                    self._drop_symbol_rows(item[1])
                elif item[0] == "status":
                    try:
                        self._update_monitor(item[1], item[2])
                    except Exception as e:
                        self._log(f"monitor update error: {e}")
        except queue.Empty:
            pass
        try:
            sig = self._cart_sig()
            if sig != getattr(self, "_rows_sig", ""):
                self._rows_sig = sig
                self._snapshot_rows_dated()
        except Exception:
            pass
        self.after(500, self._poll_queue)

    def _update_monitor(self, phase, rows):
        if not self.monitoring:
            return
        if not rows:
            self.mon_status.configure(text="pre-open — waiting for 09:30 ET")
            return
        if phase == "pre-open":
            self.mon_status.configure(
                text="pre-open — engines armed; click a row, edit strategy, APPLY")
        else:
            self.mon_status.configure(text="live — click a row to edit its strategy")
        self._sel_map.clear()
        open_items = {self.mon_tree.item(i, "values")[0]: i for i in self.mon_tree.get_children()}
        for snap in rows:
            vals = (snap["symbol"], snap["state"], snap["dir"] or "—",
                    snap["oc"], snap["qty"],
                    f"{snap['entry']:.2f}" if snap["entry"] else "—",
                    f"{snap['tp']:.2f}" if snap["tp"] else "—",
                    f"{snap['bid']:.2f}" if snap["bid"] else "—",
                    f"{snap['ask']:.2f}" if snap["ask"] else "—",
                    f"{snap['pnl']:+.1f}%" if snap["pnl"] is not None else "—",
                    f"{snap['stock']:.2f}" if snap["stock"] else "—")
            sym = snap["symbol"]
            if sym in open_items:
                self.mon_tree.item(open_items[sym], values=vals)
                item = open_items[sym]
            else:
                item = self.mon_tree.insert("", "end", values=vals)
            self._sel_map[item] = next((e for e in self.engines.values() if e.symbol == sym), None)

    def on_close(self):
        if self.engine_running:
            if not messagebox.askyesno("Quit", "Engines still running. Quit anyway?"):
                return
        try:
            self.qc.close()
        except Exception:
            pass
        self.destroy()


def main():
    app = BotGUI()
    app.mainloop()


if __name__ == "__main__":
    main()