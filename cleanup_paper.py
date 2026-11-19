#!/usr/bin/env python3
"""cleanup_googl.py — GOOGL cover + restore (v2's one rejected leg).

Futu rejects an order that would flip a position across zero (持倉不足):
BUY 100 while short 79 is read as buy-to-cover, capped at 79.
So: leg 1 BUY 79 (cover -> net 0), verify, leg 2 BUY 21 (restore -> +21).
Run during US REGULAR session:  uv run python cleanup_googl.py
"""
import math
import sys
import time
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

from futu import (OpenQuoteContext, OpenSecTradeContext, TrdEnv, TrdMarket,
                  TrdSide, OrderType, RET_OK)

HOST, PORT = "127.0.0.1", 11111
ACC_ID, ENV = 20574532, TrdEnv.SIMULATE
CODE = "US.GOOGL"
BUFFER = 0.015


def buy_cap(ask):
    """Marketable buy limit: ask x 1.015, ceiled to the 0.01 tick."""
    return round(math.ceil((float(ask) * (1 + BUFFER)) / 0.01) * 0.01, 2)


def main():
    et = datetime.now(ZoneInfo("America/New_York"))
    if not (et.weekday() < 5 and dtime(9, 30) <= et.time() <= dtime(16, 0)):
        print(f"!! OUTSIDE REGULAR SESSION (now ET {et:%H:%M:%S %a}) — expect rejections")

    qc = OpenQuoteContext(host=HOST, port=PORT)
    tc = OpenSecTradeContext(filter_trdmarket=TrdMarket.US, host=HOST, port=PORT)

    def net():
        ret, df = tc.position_list_query(trd_env=ENV, acc_id=ACC_ID)
        if ret != RET_OK:
            sys.exit(f"position_list_query failed: {df}")
        row = df[df["code"] == CODE]
        return int(row.iloc[0]["qty"]) if not row.empty else 0

    def quote():
        ret, snap = qc.get_market_snapshot([CODE])
        if ret != RET_OK:
            sys.exit(f"snapshot failed: {snap}")
        r = snap.iloc[0]
        bid, ask = float(r["bid_price"]), float(r["ask_price"])
        if bid <= 0 or ask <= 0:
            sys.exit(f"no valid two-sided quote (bid {bid} / ask {ask}) — NEVER BLIND BUY")
        return bid, ask

    n0 = net()
    print(f"GOOGL net now = {n0}  (expected -79)")
    if n0 != -79:
        sys.exit("unexpected net — nothing sent; inspect manually")

    bid, ask = quote()
    lim1 = buy_cap(ask)
    print(f"quote: bid {bid} / ask {ask}")
    print(f"plan: BUY 79 limit {lim1} (cover -> net 0)  ->  verify  ->  "
          f"BUY 21 fresh limit (restore -> +21)")
    if input("type CLOSE to execute, anything else aborts: ").strip() != "CLOSE":
        sys.exit("aborted — nothing sent")

    ret, data = tc.place_order(price=lim1, qty=79, code=CODE, trd_side=TrdSide.BUY,
                               order_type=OrderType.NORMAL, trd_env=ENV,
                               acc_id=ACC_ID, remark="cleanup")
    if ret != RET_OK:
        sys.exit(f"ERROR BUY 79 -> {data}")
    print(f"sent BUY 79 limit {lim1}  id={data.iloc[0]['order_id']}  (cover)")
    time.sleep(15)

    n = net()
    print(f"net after cover = {n}  (want 0)")
    if n != 0:
        sys.exit(f"net {n} ≠ 0 — STOP, paste output before anything else")

    bid, ask = quote()
    lim2 = buy_cap(ask)
    ret, data = tc.place_order(price=lim2, qty=21, code=CODE, trd_side=TrdSide.BUY,
                               order_type=OrderType.NORMAL, trd_env=ENV,
                               acc_id=ACC_ID, remark="cleanup")
    if ret != RET_OK:
        sys.exit(f"ERROR BUY 21 -> {data}  (short already covered; restore leg pending)")
    print(f"sent BUY 21 limit {lim2}  id={data.iloc[0]['order_id']}  (restore)")
    time.sleep(15)

    n = net()
    print(f"net after restore = {n}  (want 21)")
    print("GOOGL restored to +21 — cleanup complete." if n == 21
          else f"?? net {n} — paste output")

    qc.close()
    tc.close()


if __name__ == "__main__":
    main()