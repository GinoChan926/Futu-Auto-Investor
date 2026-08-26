"""Module for fetching market data from Futu OpenD"""

import socket
import sys
from datetime import datetime, timedelta
import pandas as pd
from futu import (
    OpenQuoteContext,
    KLType,
    KL_FIELD,
    SubType,
    RET_OK,
    RET_ERROR,
)
import config


def check_opend_running(host: str, port: int, timeout: int = 3) -> bool:
    """檢查 FutuOpenD 係咪開咗同連唔連到"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((host, port))
        sock.close()
        return result == 0
    except Exception:
        return False


class MarketDataFetcher:
    def __init__(self):
        self.quote_ctx = None

    def connect(self):
        """Connect to Futu OpenD quote context"""
        if not check_opend_running(config.OPEND_HOST, config.OPEND_PORT):
            print(f"❌ 無法連線至 FutuOpenD ({config.OPEND_HOST}:{config.OPEND_PORT})，請確保 OpenD 已經啟動！")
            return

        try:
            self.quote_ctx = OpenQuoteContext(
                host=config.OPEND_HOST,
                port=config.OPEND_PORT
            )
            print("✅ 行情連線成功 (Quote Context Connected)")
        except Exception as e:
            print(f"❌ 行情連線失敗: {e}")

    def close(self):
        """Close the connection"""
        if self.quote_ctx:
            self.quote_ctx.close()
            print("🔌 行情連線已中斷 (Quote Context Closed)")

    def get_stock_snapshot(self, stock_codes: list) -> pd.DataFrame:
        """獲取股票快照報價 (Snapshot)"""
        if not self.quote_ctx:
            return pd.DataFrame()
        ret, data = self.quote_ctx.get_market_snapshot(stock_codes)
        if ret == RET_OK:
            cols = ['code', 'name', 'last_price', 'open_price',
                    'high_price', 'low_price', 'volume',
                    'turnover', 'pe_ratio', 'turnover_rate',
                    'market_val']
            available_cols = [c for c in cols if c in data.columns]
            return data[available_cols]
        else:
            print(f"❌ 獲取快照失敗: {data}")
            return pd.DataFrame()

    def get_current_price(self, stock_code: str) -> float:
        """獲取單隻股票最新現價"""
        if not self.quote_ctx:
            return -1.0
        ret, data = self.quote_ctx.get_market_snapshot([stock_code])
        if ret == RET_OK and not data.empty:
            return float(data['last_price'].iloc[0])
        return -1.0

    def get_historical_kline(self, stock_code: str, kl_type=KLType.K_DAY,
                              num_days: int = 60) -> pd.DataFrame:
        """獲取歷史 K 線 (日K) 數據"""
        if not self.quote_ctx:
            return pd.DataFrame()

        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=num_days)).strftime('%Y-%m-%d')

        ret, data, page_req_key = self.quote_ctx.request_history_kline(
            stock_code,
            start=start_date,
            end=end_date,
            ktype=kl_type,
            max_count=500
        )

        if ret == RET_OK:
            data['time_key'] = pd.to_datetime(data['time_key'])
            return data
        else:
            return pd.DataFrame()

    def subscribe_realtime(self, stock_codes: list, sub_type=SubType.QUOTE):
        """訂閱即時報價推送"""
        if not self.quote_ctx:
            return
        ret, data = self.quote_ctx.subscribe(stock_codes, [sub_type])
        if ret == RET_OK:
            print(f"📡 成功訂閱即時報價: {stock_codes}")
        else:
            print(f"❌ 訂閱失敗: {data}")

    def get_realtime_quote(self, stock_codes: list) -> pd.DataFrame:
        """獲取已訂閱股票的最新即時行情"""
        if not self.quote_ctx:
            return pd.DataFrame()
        ret, data = self.quote_ctx.get_stock_quote(stock_codes)
        if ret == RET_OK:
            return data
        else:
            return pd.DataFrame()

    def get_order_book(self, stock_code: str) -> dict:
        """獲取買賣十檔擺盤 (Order Book)"""
        if not self.quote_ctx:
            return {}
        ret, data = self.quote_ctx.get_order_book(stock_code, num=10)
        if ret == RET_OK:
            return data
        return {}