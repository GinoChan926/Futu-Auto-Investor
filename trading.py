"""Module for executing trades via Futu OpenD"""

from futu import (
    OpenSecTradeContext,
    TrdEnv,
    TrdSide,
    OrderType,
    TrdMarket,
    RET_OK,
    SecurityFirm,
)
import pandas as pd
import config


class Trader:
    def __init__(self):
        self.trd_ctx = None
        self.trd_env = TrdEnv.SIMULATE if config.USE_SIMULATE else TrdEnv.REAL
        self.positions = {}  # Track our positions

    def connect(self):
        """Connect to Futu OpenD trading context"""
        self.trd_ctx = OpenSecTradeContext(
            host=config.OPEND_HOST,
            port=config.OPEND_PORT,
            filter_trdmarket=TrdMarket.US,  # Change for HK market
            security_firm=SecurityFirm.FUTUSECURITIES,
        )
        print(f"✅ Connected to Futu OpenD (Trade Context) "
              f"- {'SIMULATE' if config.USE_SIMULATE else '⚠️ REAL'} mode")

    def close(self):
        """Close the connection"""
        if self.trd_ctx:
            self.trd_ctx.close()
            print("🔌 Trade context closed")

    def get_account_info(self) -> dict:
        """Get account balance and info"""
        ret, data = self.trd_ctx.accinfo_query(trd_env=self.trd_env)
        if ret == RET_OK:
            print(f"💰 Account Info:\n{data}")
            return data.to_dict('records')[0] if len(data) > 0 else {}
        else:
            print(f"❌ Error fetching account info: {data}")
            return {}

    def get_positions(self) -> pd.DataFrame:
        """Get current positions"""
        ret, data = self.trd_ctx.position_list_query(trd_env=self.trd_env)
        if ret == RET_OK:
            return data
        else:
            print(f"❌ Error fetching positions: {data}")
            return pd.DataFrame()

    def get_open_orders(self) -> pd.DataFrame:
        """Get all open/pending orders"""
        ret, data = self.trd_ctx.order_list_query(trd_env=self.trd_env)
        if ret == RET_OK:
            return data
        else:
            print(f"❌ Error fetching orders: {data}")
            return pd.DataFrame()

    def place_buy_order(self, stock_code: str, quantity: int,
                        price: float = None, order_type=OrderType.MARKET) -> dict:
        """
        Place a buy order
        Args:
            stock_code: e.g., 'US.AAPL'
            quantity: number of shares
            price: limit price (optional for market orders)
            order_type: MARKET, NORMAL (limit), etc.
        """
        if order_type == OrderType.MARKET:
            # For market orders, we still need a price reference
            ret, data = self.trd_ctx.place_order(
                price=price if price else 0.0,
                qty=quantity,
                code=stock_code,
                trd_side=TrdSide.BUY,
                order_type=order_type,
                trd_env=self.trd_env,
            )
        else:
            ret, data = self.trd_ctx.place_order(
                price=price,
                qty=quantity,
                code=stock_code,
                trd_side=TrdSide.BUY,
                order_type=OrderType.NORMAL,
                trd_env=self.trd_env,
            )

        if ret == RET_OK:
            order_id = data['order_id'].iloc[0]
            print(f"✅ BUY order placed: {quantity}x {stock_code} "
                  f"@ {'MARKET' if not price else price} | Order ID: {order_id}")
            return {'success': True, 'order_id': order_id, 'data': data}
        else:
            print(f"❌ Buy order failed: {data}")
            return {'success': False, 'error': data}

    def place_sell_order(self, stock_code: str, quantity: int,
                         price: float = None, order_type=OrderType.MARKET) -> dict:
        """Place a sell order"""
        ret, data = self.trd_ctx.place_order(
            price=price if price else 0.0,
            qty=quantity,
            code=stock_code,
            trd_side=TrdSide.SELL,
            order_type=order_type,
            trd_env=self.trd_env,
        )

        if ret == RET_OK:
            order_id = data['order_id'].iloc[0]
            print(f"✅ SELL order placed: {quantity}x {stock_code} "
                  f"@ {'MARKET' if not price else price} | Order ID: {order_id}")
            return {'success': True, 'order_id': order_id, 'data': data}
        else:
            print(f"❌ Sell order failed: {data}")
            return {'success': False, 'error': data}

    def cancel_order(self, order_id: str) -> bool:
        """Cancel a pending order"""
        ret, data = self.trd_ctx.modify_order(
            modify_order_op=2,  # CANCEL
            order_id=order_id,
            qty=0,
            price=0,
            trd_env=self.trd_env,
        )

        if ret == RET_OK:
            print(f"✅ Order {order_id} cancelled")
            return True
        else:
            print(f"❌ Cancel failed: {data}")
            return False

    def get_order_history(self) -> pd.DataFrame:
        """Get historical orders"""
        ret, data = self.trd_ctx.history_order_list_query(trd_env=self.trd_env)
        if ret == RET_OK:
            return data
        else:
            print(f"❌ Error fetching order history: {data}")
            return pd.DataFrame()