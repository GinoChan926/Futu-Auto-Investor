"""
Options Risk Manager: 全天候監控期權持倉，觸發止盈、止蝕或時間止蝕時自動平倉
"""

import config
from utils import safe_float, format_currency
from datetime import datetime


class OptionsRiskGuard:
    def __init__(self, trader):
        self.trader = trader

    def scan_and_auto_close(self):
        """掃描所有期權持倉，達到條件自動平倉"""
        positions = self.trader.get_option_positions()
        if positions is None or positions.empty:
            return

        print(f"\n🛡️ [{datetime.now().strftime('%H:%M:%S')}] 正在掃描期權持倉安全防線 (共 {len(positions)} 個期權持倉)...")

        for _, pos in positions.iterrows():
            code = str(pos.get('code', ''))
            qty = int(safe_float(pos.get('qty', 0)))
            cost_price = safe_float(pos.get('cost_price', 0))
            current_price = safe_float(pos.get('nominal_price', pos.get('last_price', 0)))

            if qty <= 0 or cost_price <= 0:
                continue

            # 計算單張期權盈虧比率
            pl_ratio = (current_price - cost_price) / cost_price
            pl_dollar = (current_price - cost_price) * qty * 100

            print(f"  📌 持倉: {code} | 數量: {qty}張 | 成本: ${cost_price:.2f} | 現價: ${current_price:.2f} | 盈虧: {pl_ratio:+.1%} ({format_currency(pl_dollar)})")

            # 1. 🟢 觸發期權止盈 (+40%)
            if pl_ratio >= config.OPTION_TAKE_PROFIT:
                print(f"\n🎉🎉 【期權獲利止盈】{code} 盈利達到 +{pl_ratio:.1%}！(目標 +{config.OPTION_TAKE_PROFIT:.0%})")
                self.trader.sell_option_to_close(code, qty, current_price)

            # 2. 🔴 觸發期權止蝕 (-30%)
            elif pl_ratio <= -config.OPTION_STOP_LOSS:
                print(f"\n🚨🚨 【期權斬倉止蝕】{code} 虧損達到 {pl_ratio:.1%}！(止蝕線 -{config.OPTION_STOP_LOSS:.0%})")
                self.trader.sell_option_to_close(code, qty, current_price)