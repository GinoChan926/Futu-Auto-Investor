#!/usr/bin/env python3
"""cleanup_paper.py — one-shot paper-account cleanup via OpenD (SIMULATE 20574532).

Clears the Nov-17 orphan fallout:
  exercised stock legs  : AMZN +200 / TSLA +100 (SELL)
                          NVDA -100 / META -100 / GOOGL net -79 (BUY)
  option orphans        : INTC 261120 P54 ×2, BABA 261120 P88 ×1 (SELL)

Run during US REGULAR session (HK 22:30–05:00), with the bot GUI closed:
  uv run python cleanup_paper.py
"""
import sys
import time
from futu import (OpenSecTradeContext, TrdEnv, TrdMarket, TrdSide,
                  OrderType, RET_OK)

HOST, PORT = "127.0.0.1", 11111
ACC_ID, ENV = 20574532, TrdEnv.SIMULATE

# code, side, qty_to_trade, expected_net_now (None = resolve live), why
LEGS = [
    ("US.AMZN",  TrdSide.SELL, 200,  200, "exercised C260 ×2 → long 200"),
    ("US.TSLA",  TrdSide.SELL, 100,  100, "exercised C382.5 ×1 → long 100"),
    ("US.NVDA",  TrdSide.BUY,  100, -100, "exercised P155 ×1 → short 100"),
    ("US.META",  TrdSide.BUY,  100, -100, "exercised P620 ×1 → short 100 (confirm below!)"),
    ("US.GOOGL", TrdSide.BUY,  100,  -79, "exercised P282.5 ×1 → net −79; buy 100 → +21"),
]
OPTION_PREFIXES = [
    ("US.INTC261120P", "orphan P54 — clear before Fri expiry"),
    ("US.BABA261120P", "orphan P88 — clear before Fri expiry"),
]
STOCK_AFTER = {"US.AMZN": 0, "US.TSLA": 0, "US.NVDA": 0,
               "US.META": 0, "US.GOOGL": 21}


def main():
    tc = OpenSecTradeContext(filter_trdmarket=TrdMarket.US, host=HOST, port=PORT)

    ret, accs = tc.get_acc_list()
    print("── accounts ──")
    print(accs if ret == RET_OK else accs)

    ret, df = tc.position_list_query(trd_env=ENV, acc_id=ACC_ID)
    if ret != RET_OK:
        sys.exit(f"position_list_query failed: {df}")
    cols = [c for c in ("code", "qty", "can_sell_qty", "cost_price",
                        "nominal_price", "pl_val") if c in df.columns]
    print("── current positions ──")
    print(df[cols].to_string(index=False) if not df.empty else "  (empty)")
    if df.empty:
        sys.exit("nothing to clean")

    plan = []
    for code, side, qty, exp, note in LEGS:
        row = df[df["code"] == code]
        if row.empty:
            print(f"SKIP {code:<9} — no position row ({note})")
            continue
        cur = int(row.iloc[0]["qty"])
        if cur != exp:
            print(f"SKIP {code:<9} — net {cur} ≠ expected {exp}; "
                  f"handle manually or fix LEGS")
            continue
        plan.append((code, side, qty, note))

    for pref, note in OPTION_PREFIXES:
        for _, r in df[df["code"].str.startswith(pref)].iterrows():
            q = int(r["can_sell_qty"])
            if q > 0:
                plan.append((r["code"], TrdSide.SELL, q,
                             f"{note} (can_sell {q})"))

    if not plan:
        sys.exit("no legs passed verification — nothing sent")
    print("── PLAN (all MARKET) ──")
    for code, side, qty, note in plan:
        print(f"  {side if isinstance(side, str) else side.name:<4} {qty:>3}  {code:<26} # {note}")
    if input("type CLOSE to execute, anything else aborts: ").strip() != "CLOSE":
        sys.exit("aborted — nothing sent")

    for code, side, qty, _ in plan:
        ret, data = tc.place_order(price=0.0, qty=qty, code=code,
                                   trd_side=side, order_type=OrderType.NORMAL,
                                   trd_env=ENV, acc_id=ACC_ID, remark="cleanup")
        if ret == RET_OK:
            print(f"sent  {side if isinstance(side, str) else side.name} {qty} {code}  id={data.iloc[0]['order_id']}")
        else:
            print(f"ERROR {side if isinstance(side, str) else side.name} {qty} {code}  -> {data}")

    print("waiting 15s for SIMULATE fills...")
    time.sleep(15)

    ret, odf = tc.order_list_query(trd_env=ENV, acc_id=ACC_ID)
    if ret == RET_OK and not odf.empty:
        if "remark" in odf.columns:
            odf = odf[odf["remark"].astype(str).str.contains("cleanup")]
        ocols = [c for c in ("code", "trd_side", "order_status", "qty",
                             "dealt_qty", "dealt_avg_price") if c in odf.columns]
        print("── cleanup orders ──")
        print(odf[ocols].to_string(index=False) if not odf.empty else "  (none)")

    ret, df2 = tc.position_list_query(trd_env=ENV, acc_id=ACC_ID)
    print("── positions after ──")
    if ret == RET_OK:
        print(df2[cols].to_string(index=False) if not df2.empty else "  (empty)")
        for code, want in STOCK_AFTER.items():
            row = df2[df2["code"] == code] if not df2.empty else df2
            cur = int(row.iloc[0]["qty"]) if not row.empty else 0
            print(f"  {code:<9} net {cur:>4}   {'OK' if cur == want else f'?? want {want}'}")
    tc.close()


if __name__ == "__main__":
    main()