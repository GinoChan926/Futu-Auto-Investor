"""
Direct Futu OpenD Market Data Fetcher — with Bid/Ask Support
Provides snapshot, K-line, real-time quotes, and order book data
"""

import socket
from datetime import datetime, timedelta
import pandas as pd
from futu import OpenQuoteContext, KLType, SubType, RET_OK
import config


def check_opend_running(host: str, port: int, timeout: int = 3) -> bool:
    """Check if FutuOpenD is running and reachable"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((host, port))
        sock.close()
        return result == 0
    except Exception:
        return False


class FutuMarketDataFetcher:
    """Direct Futu OpenD data fetcher with full snapshot including bid/ask"""

    def __init__(self):
        self.quote_ctx = None

    def connect(self):
        """Establish Futu OpenD quote context"""
        if not check_opend_running(config.OPEND_HOST, config.OPEND_PORT):
            print(f"❌ FutuOpenD not running at {config.OPEND_HOST}:{config.OPEND_PORT}")
            print("   Please start FutuOpenD and try again.")
            return False

        try:
            self.quote_ctx = OpenQuoteContext(
                host=config.OPEND_HOST,
                port=config.OPEND_PORT
            )
            print("✅ FutuOpenD connected")
            return True
        except Exception as e:
            print(f"❌ Connection failed: {e}")
            return False

    def close(self):
        """Close the quote context"""
        if self.quote_ctx:
            self.quote_ctx.close()
            print("🔌 FutuOpenD closed")

    def get_current_price(self, stock_code: str) -> float:
        """Get latest last price for a stock"""
        if not self.quote_ctx:
            return -1.0
        try:
            ret, data = self.quote_ctx.get_market_snapshot([stock_code])
            if ret == RET_OK and not data.empty:
                return float(data['last_price'].iloc[0])
        except Exception as e:
            print(f"⚠️ Price fetch error for {stock_code}: {e}")
        return -1.0

    def get_stock_snapshot(self, stock_codes: list) -> pd.DataFrame:
        """
        Get full market snapshot including bid/ask for spread calculation.
        Returns DataFrame with: code, name, last_price, volume, bid_price, ask_price, etc.
        """
        if not self.quote_ctx:
            return pd.DataFrame()
        try:
            ret, data = self.quote_ctx.get_market_snapshot(stock_codes)
            if ret == RET_OK and not data.empty:
                # Include bid/ask for spread filter
                cols = [
                    'code', 'name', 'last_price', 'open_price',
                    'high_price', 'low_price', 'volume', 'turnover',
                    'bid_price', 'ask_price',  # For spread check
                    'bid_vol', 'ask_vol',       # For depth check
                ]
                available = [c for c in cols if c in data.columns]
                return data[available]
        except Exception as e:
            print(f"⚠️ Snapshot error: {e}")
        return pd.DataFrame()

    def get_historical_kline(self, stock_code: str, num_days: int = 120) -> pd.DataFrame:
        """Fetch historical K-line data directly from Futu"""
        if not self.quote_ctx:
            return pd.DataFrame()

        end_date = datetime.now().strftime('%Y-%m-%d')
        start_date = (datetime.now() - timedelta(days=num_days)).strftime('%Y-%m-%d')

        try:
            ret, data, _ = self.quote_ctx.request_history_kline(
                stock_code,
                start=start_date,
                end=end_date,
                ktype=KLType.K_DAY,
                max_count=500
            )

            if ret == RET_OK and not data.empty:
                data = data[['time_key', 'open', 'close', 'high', 'low', 'volume']].copy()
                data.rename(columns={
                    'time_key': 'Date',
                    'open': 'Open',
                    'close': 'Close',
                    'high': 'High',
                    'low': 'Low',
                    'volume': 'Volume'
                }, inplace=True)
                data['Date'] = pd.to_datetime(data['Date'])
                return data.sort_values('Date')
            return pd.DataFrame()
        except Exception as e:
            print(f"⚠️ K-line error for {stock_code}: {e}")
            return pd.DataFrame()

    def subscribe_realtime(self, stock_codes: list):
        """Subscribe to real-time price updates"""
        if not self.quote_ctx:
            return
        try:
            ret, data = self.quote_ctx.subscribe(stock_codes, [SubType.QUOTE])
            if ret == RET_OK:
                print(f"📡 Subscribed to {len(stock_codes)} real-time quotes")
            else:
                print(f"⚠️ Subscribe failed: {data}")
        except Exception as e:
            print(f"⚠️ Subscribe error: {e}")

    def get_realtime_quote(self, stock_codes: list) -> pd.DataFrame:
        """Get latest real-time quotes for subscribed stocks"""
        if not self.quote_ctx:
            return pd.DataFrame()
        try:
            ret, data = self.quote_ctx.get_stock_quote(stock_codes)
            if ret == RET_OK:
                return data
        except Exception:
            pass
        return pd.DataFrame()

    def get_order_book(self, stock_code: str, depth: int = 10) -> dict:
        """Fetch L2 order book (bid/ask levels)"""
        if not self.quote_ctx:
            return {}
        try:
            ret, data = self.quote_ctx.get_order_book(stock_code, num=depth)
            if ret == RET_OK:
                return data
        except Exception:
            pass
        return {}

    def get_bid_ask(self, stock_code: str) -> tuple:
        """
        Quick helper to get current bid/ask prices.
        Returns: (bid, ask) or (0, 0) if unavailable
        """
        snap = self.get_stock_snapshot([stock_code])
        if snap.empty:
            return 0.0, 0.0
        try:
            bid = float(snap.iloc[0].get('bid_price', 0) or 0)
            ask = float(snap.iloc[0].get('ask_price', 0) or 0)
            return bid, ask
        except Exception:
            return 0.0, 0.0