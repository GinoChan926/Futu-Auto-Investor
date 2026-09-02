"""
Professional Stock Trader via Futu OpenD — Phase 1 Upgrade
Order State Machine + Retry + Partial Fill + Reconciliation
"""

import time
import uuid
from enum import Enum
from futu import (
    OpenSecTradeContext, TrdEnv, TrdSide, OrderType,
    TrdMarket, SecurityFirm, RET_OK, OrderStatus,
)
import pandas as pd
import config
from utils import log_trade


class OrderState(Enum):
    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    PARTIAL_FILL = "PARTIAL_FILL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    TIMEOUT = "TIMEOUT"
    UNKNOWN = "UNKNOWN"


class FutuStockTrader:
    """Order execution with full state machine and reconciliation"""

    def __init__(self):
        self.trd_env = TrdEnv.SIMULATE if config.USE_SIMULATE else TrdEnv.REAL
        self.us_ctx = None
        self.hk_ctx = None
        self.order_log = {}  # {order_id: state_history}

    def connect_us(self):
        try:
            self.us_ctx = OpenSecTradeContext(
                host=config.OPEND_HOST, port=config.OPEND_PORT,
                filter_trdmarket=TrdMarket.US,
                security_firm=SecurityFirm.FUTUSECURITIES,
            )
            mode = '📝 SIMULATE' if config.USE_SIMULATE else '⚠️ REAL'
            print(f"✅ US market connected ({mode})")
            return True
        except Exception as e:
            print(f"❌ US connection failed: {e}")
            return False

    def connect_hk(self):
        try:
            self.hk_ctx = OpenSecTradeContext(
                host=config.OPEND_HOST, port=config.OPEND_PORT,
                filter_trdmarket=TrdMarket.HK,
                security_firm=SecurityFirm.FUTUSECURITIES,
            )
            mode = '📝 SIMULATE' if config.USE_SIMULATE else '⚠️ REAL'
            print(f"✅ HK market connected ({mode})")
            return True
        except Exception as e:
            print(f"❌ HK connection failed: {e}")
            return False

    def connect(self):
        success = True
        if config.ENABLE_US_MARKET:
            success = self.connect_us() and success
        if config.ENABLE_HK_MARKET:
            success = self.connect_hk() and success
        return success

    def close(self):
        if self.us_ctx:
            self.us_ctx.close()
        if self.hk_ctx:
            self.hk_ctx.close()

    def _get_ctx(self, stock_code: str):
        if stock_code.startswith('US.'):
            return self.us_ctx
        elif stock_code.startswith('HK.'):
            return self.hk_ctx
        return None

    def get_account_info(self, market: str = 'US') -> dict:
        ctx = self.us_ctx if market == 'US' else self.hk_ctx
        if not ctx:
            return {}
        try:
            ret, data = ctx.accinfo_query(trd_env=self.trd_env)
            if ret == RET_OK and not data.empty:
                return data.iloc[0].to_dict()
        except Exception as e:
            print(f"⚠️ Account query failed ({market}): {e}")
        return {}

    def get_all_account_info(self) -> dict:
        """Get combined US + HK account info (Phase 2: Unified Capital View)"""
        us = self.get_account_info('US')
        hk = self.get_account_info('HK')

        combined = {
            'total_assets': 0, 'cash': 0, 'market_val': 0,
            'us_total': 0, 'us_cash': 0,
            'hk_total': 0, 'hk_cash': 0,
        }

        for key in ['total_assets', 'cash', 'market_val']:
            us_val = float(us.get(key, 0) or 0)
            hk_val = float(hk.get(key, 0) or 0)
            combined[key] = us_val + hk_val
            combined[f'us_{key}' if key != 'market_val' else 'us_mkt'] = us_val
            combined[f'hk_{key}' if key != 'market_val' else 'hk_mkt'] = hk_val

        combined['total_assets'] = float(us.get('total_assets', 0) or 0) + float(hk.get('total_assets', 0) or 0)
        combined['cash'] = float(us.get('cash', 0) or 0) + float(hk.get('cash', 0) or 0)
        combined['market_val'] = float(us.get('market_val', 0) or 0) + float(hk.get('market_val', 0) or 0)

        return combined

    def get_positions(self, market: str = 'BOTH') -> pd.DataFrame:
        all_pos = []
        if market in ['US', 'BOTH'] and self.us_ctx:
            try:
                ret, data = self.us_ctx.position_list_query(trd_env=self.trd_env)
                if ret == RET_OK and not data.empty:
                    all_pos.append(data)
            except Exception:
                pass
        if market in ['HK', 'BOTH'] and self.hk_ctx:
            try:
                ret, data = self.hk_ctx.position_list_query(trd_env=self.trd_env)
                if ret == RET_OK and not data.empty:
                    all_pos.append(data)
            except Exception:
                pass
        return pd.concat(all_pos, ignore_index=True) if all_pos else pd.DataFrame()

    def _poll_order_status(self, ctx, order_id: str, timeout_sec: int = None) -> OrderState:
        """
        Poll broker for actual order status (Order State Machine core).
        Never trust place_order() return alone — always verify with broker.
        """
        timeout = timeout_sec or config.ORDER_TIMEOUT_SEC
        start = time.time()

        while time.time() - start < timeout:
            try:
                ret, data = ctx.order_list_query(
                    order_id=order_id, trd_env=self.trd_env
                )
                if ret == RET_OK and not data.empty:
                    row = data.iloc[0]
                    status = row.get('order_status', -1)

                    # Map Futu OrderStatus to our state machine
                    if status == OrderStatus.FILLED_ALL:
                        return OrderState.FILLED
                    elif status == OrderStatus.FILLED_PART:
                        return OrderState.PARTIAL_FILL
                    elif status in [OrderStatus.CANCELLED_ALL, OrderStatus.CANCELLED_PART]:
                        return OrderState.CANCELLED
                    elif status == OrderStatus.FAILED:
                        return OrderState.REJECTED
                    elif status in [OrderStatus.SUBMITTED, OrderStatus.WAITING_SUBMIT, OrderStatus.SUBMITTING]:
                        return OrderState.SUBMITTED
            except Exception:
                pass

            time.sleep(0.5)

        return OrderState.TIMEOUT

    def _execute_with_retry(self, ctx, stock_code: str, qty: int, price: float,
                            side: TrdSide, max_retries: int = 2) -> dict:
        """
        Place order with retry logic and state machine verification.
        Handles: rejection, timeout, partial fill.
        """
        idempotency_key = f"{stock_code}_{side}_{int(time.time())}"

        for attempt in range(max_retries + 1):
            try:
                ret, data = ctx.place_order(
                    price=price, qty=qty, code=stock_code,
                    trd_side=side,
                    order_type=OrderType.MARKET if price <= 0 else OrderType.NORMAL,
                    trd_env=self.trd_env,
                )

                if ret != RET_OK:
                    error_msg = str(data)
                    print(f"  ⚠️ Order rejected (attempt {attempt+1}): {error_msg}")
                    if attempt < max_retries:
                        time.sleep(1)
                        continue
                    return {
                        'success': False, 'state': OrderState.REJECTED.value,
                        'error': error_msg, 'idempotency_key': idempotency_key,
                    }

                order_id = str(data['order_id'].iloc[0]) if 'order_id' in data.columns else ""

                # === STATE MACHINE: Verify with broker ===
                state = self._poll_order_status(ctx, order_id)

                # Log state transition
                self.order_log[order_id] = {
                    'stock': stock_code, 'side': 'BUY' if side == TrdSide.BUY else 'SELL',
                    'qty': qty, 'price': price, 'state': state.value,
                    'idempotency_key': idempotency_key,
                }

                if state == OrderState.FILLED:
                    return {'success': True, 'state': state.value, 'order_id': order_id}

                elif state == OrderState.PARTIAL_FILL:
                    # Check how much actually filled
                    try:
                        ret2, data2 = ctx.order_list_query(order_id=order_id, trd_env=self.trd_env)
                        filled_qty = int(data2.iloc[0].get('filled_qty', 0)) if ret2 == RET_OK else 0
                    except Exception:
                        filled_qty = 0
                    print(f"  ⚠️ Partial fill: {filled_qty}/{qty} filled")
                    return {
                        'success': True, 'state': state.value,
                        'order_id': order_id, 'filled_qty': filled_qty,
                    }

                elif state == OrderState.TIMEOUT:
                    print(f"  ⚠️ Order timeout after {config.ORDER_TIMEOUT_SEC}s (attempt {attempt+1})")
                    # Try to cancel the stale order
                    self._cancel_stale_order(ctx, order_id)
                    if attempt < max_retries:
                        time.sleep(1)
                        continue
                    return {'success': False, 'state': state.value, 'order_id': order_id}

                elif state == OrderState.REJECTED:
                    print(f"  ❌ Order rejected by broker")
                    return {'success': False, 'state': state.value, 'order_id': order_id}

                else:
                    # SUBMITTED but not yet filled — treat as success for simulate
                    return {'success': True, 'state': state.value, 'order_id': order_id}

            except Exception as e:
                print(f"  ❌ Execution error (attempt {attempt+1}): {e}")
                if attempt < max_retries:
                    time.sleep(1)
                    continue
                return {'success': False, 'state': OrderState.UNKNOWN.value, 'error': str(e)}

        return {'success': False, 'state': OrderState.UNKNOWN.value, 'error': 'Max retries exceeded'}

    def _cancel_stale_order(self, ctx, order_id: str):
        """Cancel an order that timed out"""
        try:
            ctx.modify_order(
                modify_order_op=2, order_id=order_id,
                qty=0, price=0, trd_env=self.trd_env,
            )
            print(f"  🗑️ Stale order {order_id} cancelled")
        except Exception:
            pass

    def place_buy_order(self, stock_code: str, qty: int, price: float = 0.0) -> dict:
        ctx = self._get_ctx(stock_code)
        if not ctx:
            return {'success': False, 'error': f'No context for {stock_code}'}

        result = self._execute_with_retry(ctx, stock_code, qty, price, TrdSide.BUY)

        if result.get('success'):
            filled = result.get('filled_qty', qty)
            print(f"  ✅ BUY {filled}x {stock_code} @ ${price:.2f} | State: {result['state']}")
            log_trade(stock_code, 'BUY', price, filled, 'strategy_entry')
        else:
            print(f"  ❌ BUY FAILED {stock_code} | State: {result.get('state')} | {result.get('error', '')}")

        return result

    def place_sell_order(self, stock_code: str, qty: int, price: float = 0.0) -> dict:
        ctx = self._get_ctx(stock_code)
        if not ctx:
            return {'success': False, 'error': f'No context for {stock_code}'}

        result = self._execute_with_retry(ctx, stock_code, qty, price, TrdSide.SELL)

        if result.get('success'):
            filled = result.get('filled_qty', qty)
            print(f"  ✅ SELL {filled}x {stock_code} @ ${price:.2f} | State: {result['state']}")
            log_trade(stock_code, 'SELL', price, filled, 'strategy_exit')
        else:
            print(f"  ❌ SELL FAILED {stock_code} | State: {result.get('state')} | {result.get('error', '')}")

        return result

    def reconcile_orders(self) -> dict:
        """
        Phase 2: Broker reconciliation.
        Compare our internal state with broker's actual state.
        Detect discrepancies (e.g., we think filled but broker says cancelled).
        """
        discrepancies = []

        for order_id, info in self.order_log.items():
            ctx = self._get_ctx(info['stock'])
            if not ctx:
                continue

            actual_state = self._poll_order_status(ctx, order_id, timeout_sec=3)
            if actual_state.value != info['state']:
                discrepancies.append({
                    'order_id': order_id,
                    'stock': info['stock'],
                    'our_state': info['state'],
                    'broker_state': actual_state.value,
                })
                info['state'] = actual_state.value  # Update to broker truth

        if discrepancies:
            print(f"\n⚠️ ORDER RECONCILIATION: {len(discrepancies)} discrepancies found!")
            for d in discrepancies:
                print(f"   {d['stock']} Order {d['order_id']}: "
                      f"Our={d['our_state']} → Broker={d['broker_state']}")

        return {'total_orders': len(self.order_log), 'discrepancies': len(discrepancies)}