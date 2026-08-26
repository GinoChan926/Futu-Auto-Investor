"""Module for options trading via Futu OpenD"""

from futu import (
    OpenSecTradeContext,
    TrdEnv,
    TrdSide,
    OrderType,
    TrdMarket,
    RET_OK,
    SecurityFirm,
)
import config


class OptionsTrader:
    def __init__(self):
        self.trd_ctx = None
        self.trd_env = TrdEnv.SIMULATE if config.USE_SIMULATE else TrdEnv.REAL

    def connect(self):
        self.trd_ctx = OpenSecTradeContext(
            host=config.OPEND_HOST,
            port=config.OPEND_PORT,
            filter_trdmarket=TrdMarket.US,
            security_firm=SecurityFirm.FUTUSECURITIES,
        )
        print(f"✅ Options Trader connected - "
              f"{'SIMULATE' if config.USE_SIMULATE else '⚠️ REAL'} mode")

    def close(self):
        if self.trd_ctx:
            self.trd_ctx.close()

    def buy_option(self, option_code: str, contracts: int,
                   price: float) -> dict:
        """
        買入期權
        Args:
            option_code: 期權代號 e.g. 'US.AAPL250919C150000'
            contracts: 張數（1 張 = 100 股）
            price: 期權金（每股）
        """
        total_cost = price * contracts * 100
        print(f"\n🛒 Buying {contracts}x {option_code}")
        print(f"   Premium: ${price:.2f}/share")
        print(f"   Total Cost: ${total_cost:.2f}")

        ret, data = self.trd_ctx.place_order(
            price=price,
            qty=contracts,
            code=option_code,
            trd_side=TrdSide.BUY,
            order_type=OrderType.NORMAL,  # 限價單
            trd_env=self.trd_env,
        )

        if ret == RET_OK:
            order_id = data['order_id'].iloc[0]
            print(f"   ✅ Order placed! ID: {order_id}")
            return {'success': True, 'order_id': order_id}
        else:
            print(f"   ❌ Order failed: {data}")
            return {'success': False, 'error': str(data)}

    def sell_option(self, option_code: str, contracts: int,
                    price: float) -> dict:
        """賣出期權（平倉）"""
        total_value = price * contracts * 100
        print(f"\n💰 Selling {contracts}x {option_code}")
        print(f"   Premium: ${price:.2f}/share")
        print(f"   Total Value: ${total_value:.2f}")

        ret, data = self.trd_ctx.place_order(
            price=price,
            qty=contracts,
            code=option_code,
            trd_side=TrdSide.SELL,
            order_type=OrderType.NORMAL,
            trd_env=self.trd_env,
        )

        if ret == RET_OK:
            order_id = data['order_id'].iloc[0]
            print(f"   ✅ Order placed! ID: {order_id}")
            return {'success': True, 'order_id': order_id}
        else:
            print(f"   ❌ Order failed: {data}")
            return {'success': False, 'error': str(data)}

    def get_option_positions(self):
        """睇下而家持有咩期權"""
        ret, data = self.trd_ctx.position_list_query(trd_env=self.trd_env)
        if ret == RET_OK:
            # 篩選期權持倉（期權代號通常比較長）
            if not data.empty:
                options = data[data['code'].str.len() > 10]
                return options
            return data
        return None