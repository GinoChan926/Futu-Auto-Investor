"""
Professional Risk Manager
專業級風險管理 — ATR 動態止蝕 + 追蹤止盈 + Kelly 倉位
"""

import config
from utils import safe_float, format_currency


class RiskManager:
    def __init__(self, trader):
        self.trader = trader
        self.trailing_highs = {}  # {stock_code: highest_price_since_entry}

    def calculate_position_size(self, price: float, atr: float,
                                 total_capital: float) -> int:
        """
        Kelly Criterion + ATR 倉位計算
        根據波動率自動調整買幾多股
        """
        if price <= 0 or atr <= 0 or total_capital <= 0:
            return 0

        # ATR 止蝕距離
        stop_distance = atr * config.ATR_STOP_MULTIPLIER

        # 每蝕一股會蝕幾多錢
        risk_per_share = stop_distance

        # 最多肯蝕幾多錢（總資金 × Kelly 比例）
        max_risk = total_capital * config.KELLY_FRACTION * config.MAX_POSITION_PCT

        # 計算股數
        shares = int(max_risk / risk_per_share) if risk_per_share > 0 else 0

        # 上限限制
        shares = min(shares, config.MAX_POSITION_SIZE)
        shares = min(shares, int(config.MAX_TOTAL_INVESTMENT / price))

        return max(shares, 0)

    def calculate_stop_loss(self, entry_price: float, atr: float) -> float:
        """ATR 動態止蝕價"""
        return entry_price - (atr * config.ATR_STOP_MULTIPLIER)

    def check_trailing_stop(self, code: str, current_price: float,
                             entry_price: float) -> bool:
        """
        追蹤止盈 (Trailing Stop)
        當利潤超過啟動門檻後，從最高點回落指定距離即觸發平倉
        """
        profit_pct = (current_price - entry_price) / entry_price

        # 未達到啟動門檻
        if profit_pct < config.TRAILING_STOP_ACTIVATION:
            return False

        # 更新最高價
        if code not in self.trailing_highs:
            self.trailing_highs[code] = current_price
        else:
            self.trailing_highs[code] = max(self.trailing_highs[code], current_price)

        highest = self.trailing_highs[code]
        drawdown = (highest - current_price) / highest

        # 從最高點回落超過距離 → 觸發平倉
        if drawdown >= config.TRAILING_STOP_DISTANCE:
            return True

        return False

    def check_all_positions(self, market_fetcher):
        """掃描所有持倉，執行風控平倉"""
        positions = self.trader.get_positions()
        if positions is None or positions.empty:
            return

        print(f"\n🛡️ 風控掃描 ({len(positions)} 個持倉)...")

        for _, pos in positions.iterrows():
            code = str(pos.get('code', ''))
            qty = int(safe_float(pos.get('qty', 0)))
            cost = safe_float(pos.get('cost_price', 0))
            current = safe_float(pos.get('nominal_price', 0))

            if qty <= 0 or cost <= 0:
                continue

            pl_pct = (current - cost) / cost
            is_option = len(code.replace("US.", "")) > 10

            # 1. 固定止盈
            tp = config.OPTION_TAKE_PROFIT if is_option else config.STOCK_TAKE_PROFIT
            if pl_pct >= tp:
                print(f"  🎉 {code}: +{pl_pct:.1%} 觸發止盈 → 平倉")
                self.trader.place_sell_order(code, qty, current)
                self.trailing_highs.pop(code, None)
                continue

            # 2. 固定止蝕
            sl = config.OPTION_STOP_LOSS if is_option else config.STOCK_STOP_LOSS
            if pl_pct <= -sl:
                print(f"  🚨 {code}: {pl_pct:.1%} 觸發止蝕 → 斬倉")
                self.trader.place_sell_order(code, qty, current)
                self.trailing_highs.pop(code, None)
                continue

            # 3. 追蹤止盈
            if self.check_trailing_stop(code, current, cost):
                print(f"  📉 {code}: 從高位回落觸發追蹤止盈 → 平倉")
                self.trader.place_sell_order(code, qty, current)
                self.trailing_highs.pop(code, None)
                continue

            # 4. ATR 動態止蝕（正股）
            if not is_option:
                atr = safe_float(pos.get('atr', 0))
                if atr > 0:
                    stop_price = self.calculate_stop_loss(cost, atr)
                    if current <= stop_price:
                        print(f"  🩸 {code}: 跌穿 ATR 止蝕 ${stop_price:.2f} → 斬倉")
                        self.trader.place_sell_order(code, qty, current)
                        self.trailing_highs.pop(code, None)
                        continue

            print(f"  ✅ {code}: {pl_pct:+.1%} 安全")