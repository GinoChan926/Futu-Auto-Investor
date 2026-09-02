"""Module for fetching options data (Futu + Free Yahoo Finance Fallback)"""

import pandas as pd
from datetime import datetime, timedelta
import config
from utils import to_yahoo_symbol

try:
    from futu import OpenQuoteContext, SecurityFirm, RET_OK, OptionType
    FUTU_AVAILABLE = True
except ImportError:
    FUTU_AVAILABLE = False

try:
    import yfinance as yf
    YFINANCE_AVAILABLE = True
except ImportError:
    YFINANCE_AVAILABLE = False


class OptionsDataFetcher:
    def __init__(self):
        self.quote_ctx = None

    def connect(self):
        print("✅ 期權數據模組已準備 (支援免費 Yahoo Finance / 富途)")

    def close(self):
        pass

    def normalize_symbol(self, ticker_symbol: str) -> str:
        symbol = str(ticker_symbol or '').strip().upper()
        if not symbol:
            return ''
        if '.' in symbol:
            return symbol
        return f"US.{symbol}"

    def get_option_chain_futu(self, ticker_symbol: str) -> pd.DataFrame:
        """Use Futu OpenD's native option chain when available so order codes match broker IDs."""
        if not FUTU_AVAILABLE:
            print("❌ Futu API not installed. Install via pip install -r requirements.txt")
            return pd.DataFrame()

        symbol = self.normalize_symbol(ticker_symbol)
        try:
            quote_ctx = OpenQuoteContext(
                host=config.OPEND_HOST,
                port=config.OPEND_PORT,
                security_firm=SecurityFirm.FUTUSECURITIES,
            )
            ret, data = quote_ctx.get_option_chain(code=symbol)
            quote_ctx.close()
            if ret != RET_OK or data.empty:
                print(f"⚠️ Futu option chain unavailable for {symbol}: {data}")
                return pd.DataFrame()

            data = data.copy()
            if 'code' in data.columns:
                data['contractSymbol'] = data['code'].astype(str)
            if 'strike_price' in data.columns:
                data['strike'] = data['strike_price']
            if 'strike_time' in data.columns:
                data['expiry'] = data['strike_time']
            return data
        except Exception as e:
            print(f"⚠️ Unable to fetch Futu option chain for {symbol}: {e}")
            return pd.DataFrame()

    def get_option_chain_free(self, ticker_symbol: str) -> pd.DataFrame:
        """使用 Yahoo Finance 免費獲取美股期權鏈"""
        if not YFINANCE_AVAILABLE:
            print("❌ Yahoo Finance not installed. Run: pip install -r requirements.txt")
            return pd.DataFrame()

        symbol = to_yahoo_symbol(ticker_symbol)

        print(f"🌐 正在透過 Yahoo Finance 免費獲取 {symbol} 的期權數據...")
        ticker = yf.Ticker(symbol)

        try:
            expirations = ticker.options
            if not expirations:
                print(f"❌ 找不到 {symbol} 的期權數據")
                return pd.DataFrame()

            # ✅ 改良：跳過今日到期嘅合約，揀未來 2-6 星期到期嘅
            from datetime import datetime, timedelta
            today = datetime.now().date()
            min_expiry = today + timedelta(days=14)  # 至少 2 星期後
            max_expiry = today + timedelta(days=45)  # 最多 6 星期後

            good_expirations = [
                exp for exp in expirations
                if min_expiry <= datetime.strptime(exp, '%Y-%m-%d').date() <= max_expiry
            ]

            if not good_expirations:
                # 如果冇合適嘅，就用最遠嗰幾個
                good_expirations = expirations[-2:]
                print(f"⚠️ 冇找到 2-6 星期內到期嘅合約，改用: {good_expirations}")
            else:
                good_expirations = good_expirations[:2]  # 最多揀 2 個到期日
                print(f"📅 揀選到期日: {good_expirations}")

            records = []
            for exp_date in good_expirations:
                opt_chain = ticker.option_chain(exp_date)

                for _, row in opt_chain.calls.iterrows():
                    records.append({
                        'code': row['contractSymbol'],
                        'strike_price': row['strike'],
                        'strike_time': exp_date,
                        'option_type': 'CALL',
                        'last_price': row['lastPrice'],
                        'bid': row['bid'],
                        'ask': row['ask'],
                        'volume': row['volume'],
                        'open_interest': row['openInterest'],
                        'implied_volatility': f"{row['impliedVolatility']:.1%}"
                    })

                for _, row in opt_chain.puts.iterrows():
                    records.append({
                        'code': row['contractSymbol'],
                        'strike_price': row['strike'],
                        'strike_time': exp_date,
                        'option_type': 'PUT',
                        'last_price': row['lastPrice'],
                        'bid': row['bid'],
                        'ask': row['ask'],
                        'volume': row['volume'],
                        'open_interest': row['openInterest'],
                        'implied_volatility': f"{row['impliedVolatility']:.1%}"
                    })

            df = pd.DataFrame(records)
            return df
        except Exception as e:
            print(f"❌ 免費獲取期權失敗: {e}")
            return pd.DataFrame()

    def display_option_chain_summary(self, underlying: str):
        """格式化輸出期權鏈列表（改良版：顯示最接近現價嘅合約）"""
        chain = self.get_option_chain_free(underlying)
        if chain.empty:
            print("⚠️ 無法取得期權鏈數據。")
            return

        # 嘗試獲取正股現價
        symbol = to_yahoo_symbol(underlying)
        current_price = 0
        try:
            import yfinance as yf
            ticker = yf.Ticker(symbol)
            current_price = ticker.info.get('currentPrice',
                                            ticker.info.get('regularMarketPrice', 0))
            print(f"\n💰 {symbol} 正股現價: ${current_price:.2f}")
        except Exception:
            pass

        print("\n" + "=" * 95)
        print(f"📊 {underlying} 期權鏈 (到期日: {chain['strike_time'].iloc[0]})")
        print("=" * 95)

        cols = ['code', 'strike_price', 'last_price', 'bid', 'ask',
                'volume', 'open_interest', 'implied_volatility']
        available_cols = [c for c in cols if c in chain.columns]

        for opt_type in ['CALL', 'PUT']:
            subset = chain[chain['option_type'] == opt_type].copy()
            if subset.empty:
                continue

            emoji = "🟢 認購 睇升 (CALL)" if opt_type == "CALL" else "🔴 認沽 睇跌 (PUT)"
            print(f"\n{emoji}:")
            print("-" * 95)

            # ✅ 改良：如果知道現價，就顯示最接近現價嘅 10 張合約
            if current_price > 0:
                subset['distance'] = abs(subset['strike_price'] - current_price)
                subset = subset.sort_values('distance')
                display_df = subset.head(10)
            else:
                # 如果唔知現價，就顯示中間嘅合約
                mid = len(subset) // 2
                display_df = subset.iloc[max(0, mid - 5):mid + 5]

            print(display_df[available_cols].to_string(index=False))

        print("=" * 95)

        # 新手提示
        print("\n💡 新手提示:")
        print("  • bid/ask = 0 代表美股收市中，等開市後再查")
        print("  • volume 越高 = 越多人交易 = 越容易買賣")
        print("  • 新手建議揀 strike 最接近現價嘅 ATM 合約")
        print("  • 開市時間：香港時間 21:30 - 04:00（夏令）")

    def find_best_option(self, underlying: str, option_type: str = "CALL", condition: str = "ATM") -> dict:
        """尋找最合適的期權合約"""
        chain = self.get_option_chain_free(underlying)
        if chain.empty:
            return {}

        subset = chain[chain['option_type'] == option_type.upper()]
        if subset.empty:
            return {}

        best = subset.iloc[len(subset) // 2]  # 選中間行使價 (約略平價)

        return {
            'code': best['code'],
            'strike_price': best['strike_price'],
            'expiry_date': best['strike_time'],
            'option_type': option_type.upper(),
            'last_price': best['last_price']
        }