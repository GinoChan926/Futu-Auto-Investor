"""
Options Trader: 負責透過 Futu OpenD 執行期權開倉、平倉、查詢持倉
"""

from futu import (
    OpenSecTradeContext,
    TrdEnv,
    TrdSide,
    OrderType,
    TrdMarket,
    SecurityFirm,
    RET_OK,
)
import config
from utils import safe_float, format_currency


class OptionsTrader:
    def __init__(self):
        self.trd_ctx = None
        self.trd_env = TrdEnv.SIMULATE if config.USE_SIMULATE else TrdEnv.REAL

    def connect(self):
        try:
            self.trd_ctx = OpenSecTradeContext(
                host=config.OPEND_HOST,
                port=config.OPEND_PORT,
                filter_trdmarket=TrdMarket.US,
                security_firm=SecurityFirm.FUTUSECURITIES,
            )
            print(f"✅ 期權交易通道已連線 ({'📝 SIMULATE 模擬盤' if config.USE_SIMULATE else '⚠️ REAL 實盤'})")
        except Exception as e:
            print(f"❌ 期權交易連線失敗: {e}")

    def close(self):
        if self.trd_ctx:
            self.trd_ctx.close()
            print("🔌 期權交易通道已關閉")

    def buy_option(self, option_code: str, contracts: int, price: float) -> dict:
        """買入開倉期權 (Buy to Open)"""
        print(f"\n🛒 正在發送【買入開倉】指令: {contracts} 張 {option_code} @ ${price:.2f}")
        ret, data = self.trd_ctx.place_order(
            price=price,
            qty=contracts,
            code=option_code,
            trd_side=TrdSide.BUY,
            order_type=OrderType.NORMAL,
            trd_env=self.trd_env,
        )
        if ret == RET_OK:
            order_id = data['order_id'].iloc[0]
            print(f"   🎉 落單成功！訂單 ID: {order_id}")
            return {'success': True, 'order_id': order_id}
        else:
            print(f"   ❌ 落單失敗: {data}")
            return {'success': False, 'error': str(data)}

    def sell_option_to_close(self, option_code: str, contracts: int, price: float) -> dict:
        """賣出平倉期權 (Sell to Close)"""
        print(f"\n💰 正在發送【賣出平倉】指令: {contracts} 張 {option_code} @ ${price:.2f}")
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
            print(f"   🎉 平倉成功！訂單 ID: {order_id}")
            return {'success': True, 'order_id': order_id}
        else:
            print(f"   ❌ 平倉失敗: {data}")
            return {'success': False, 'error': str(data)}

    def get_option_positions(self):
        """獲取所有持有的期權合約"""
        if not self.trd_ctx:
            return []
        ret, data = self.trd_ctx.position_list_query(trd_env=self.trd_env)
        if ret == RET_OK and not data.empty:
            # 篩選長代碼（期權合約長度 > 10，例如 US.AAPL250919C00230000）
            options = data[data['code'].str.replace("US.", "").str.len() > 8]
            return options
        return None

    def get_account_info(self):
        """查詢戶口資金"""
        if not self.trd_ctx:
            return {}
        ret, data = self.trd_ctx.accinfo_query(trd_env=self.trd_env)
        if ret == RET_OK and not data.empty:
            return data.iloc[0].to_dict()
        return {}