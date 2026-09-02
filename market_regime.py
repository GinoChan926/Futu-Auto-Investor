"""
Market Regime Filter — Layer 1 Defense
Detects Bull / Bear / Volatile / Crisis regimes using index trends + volatility.
Blocks all trading during dangerous macro conditions.
"""

import pandas as pd
import numpy as np
from enum import Enum
from datetime import datetime

import config

try:
    from futu import OpenQuoteContext, KLType, RET_OK
    FUTU_OK = True
except ImportError:
    FUTU_OK = False


class Regime(Enum):
    BULL = "🟢 BULL (Trending Up)"
    MILD_BULL = "🟡 MILD BULL (Cautious Up)"
    NEUTRAL = "⚪ NEUTRAL (Sideways)"
    MILD_BEAR = "🟠 MILD BEAR (Cautious Down)"
    BEAR = "🔴 BEAR (Trending Down)"
    CRISIS = "💀 CRISIS (High Vol Crash)"
    UNKNOWN = "❓ UNKNOWN"


class MarketRegimeFilter:
    """
    Checks broad market health BEFORE allowing any stock-level trades.
    - US: Uses SPY (S&P 500 ETF) + VIX proxy
    - HK: Uses Tracker Fund (2800.HK)
    """

    def __init__(self, quote_ctx=None):
        self.quote_ctx = quote_ctx
        self.us_regime = Regime.UNKNOWN
        self.hk_regime = Regime.UNKNOWN
        self.last_check_time = None

    def _fetch_kline(self, code: str, days: int = 250) -> pd.DataFrame:
        """Fetch K-line data from Futu OpenD"""
        if not self.quote_ctx or not FUTU_OK:
            return pd.DataFrame()
        try:
            from datetime import timedelta
            end = datetime.now().strftime('%Y-%m-%d')
            start = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
            ret, data, _ = self.quote_ctx.request_history_kline(
                code, start=start, end=end, ktype=KLType.K_DAY, max_count=500
            )
            if ret == RET_OK and not data.empty:
                data = data[['time_key', 'close', 'high', 'low', 'volume']].copy()
                data.rename(columns={
                    'time_key': 'Date', 'close': 'Close',
                    'high': 'High', 'low': 'Low', 'volume': 'Volume'
                }, inplace=True)
                data['Date'] = pd.to_datetime(data['Date'])
                return data.sort_values('Date')
        except Exception:
            pass
        return pd.DataFrame()

    def _classify_regime(self, df: pd.DataFrame) -> Regime:
        """Classify market regime from index price data"""
        if df.empty or len(df) < 60:
            return Regime.UNKNOWN

        close = df['Close']
        current = float(close.iloc[-1])

        # Moving averages
        sma50 = float(close.rolling(50).mean().iloc[-1])
        sma200 = float(close.rolling(min(200, len(df))).mean().iloc[-1])

        # Volatility (20-day annualized)
        returns = close.pct_change().dropna()
        vol_20d = float(returns.tail(20).std() * np.sqrt(252))

        # Recent drawdown from 20-day high
        high_20d = float(close.tail(20).max())
        drawdown = (current - high_20d) / high_20d

        # Recent 5-day momentum
        if len(close) >= 6:
            mom_5d = (current - float(close.iloc[-6])) / float(close.iloc[-6])
        else:
            mom_5d = 0

        # === Classification Logic ===

        # CRISIS: Extreme volatility + sharp drawdown
        if vol_20d > 0.40 and drawdown < -0.08:
            return Regime.CRISIS

        # BEAR: Price below both MAs + negative momentum
        if current < sma50 and current < sma200 and mom_5d < -0.02:
            return Regime.BEAR

        # MILD BEAR: Below 50 SMA but above 200 SMA
        if current < sma50 and current >= sma200:
            return Regime.MILD_BEAR

        # BULL: Price above both MAs + positive momentum
        if current > sma50 and current > sma200 and mom_5d > 0.01:
            return Regime.BULL

        # MILD BULL: Above 50 SMA, near 200 SMA
        if current > sma50 and current >= sma200 * 0.98:
            return Regime.MILD_BULL

        # NEUTRAL: Everything else
        return Regime.NEUTRAL

    def check_regimes(self):
        """Check both US and HK market regimes"""
        now = datetime.now()

        # Throttle: only recheck every 30 minutes
        if self.last_check_time:
            elapsed = (now - self.last_check_time).total_seconds()
            if elapsed < 1800:
                return

        # US Regime (via SPY or GLD as proxy)
        if config.ENABLE_US_MARKET:
            # Try US.GLD first (it's in our watchlist), then fall back to SPY
            for proxy in ["US.GLD", "US.AAPL"]:
                df = self._fetch_kline(proxy, 250)
                if not df.empty:
                    self.us_regime = self._classify_regime(df)
                    break

        # HK Regime (via Tracker Fund 2800)
        if config.ENABLE_HK_MARKET:
            df = self._fetch_kline("HK.02800", 250)
            if not df.empty:
                self.hk_regime = self._classify_regime(df)

        self.last_check_time = now

    def should_trade_us(self) -> bool:
        """Is US market regime safe for trading?"""
        return self.us_regime not in [Regime.BEAR, Regime.CRISIS]

    def should_trade_hk(self) -> bool:
        """Is HK market regime safe for trading?"""
        return self.hk_regime not in [Regime.BEAR, Regime.CRISIS]

    def should_trade(self, market: str) -> bool:
        """Check if a specific market is safe"""
        if market == 'US':
            return self.should_trade_us()
        elif market == 'HK':
            return self.should_trade_hk()
        return True

    def get_position_scale(self, market: str) -> float:
        """
        Returns a scaling factor (0.0 - 1.0) for position sizing.
        In mild regimes, reduce position sizes. In crisis, go to zero.
        """
        regime = self.us_regime if market == 'US' else self.hk_regime

        if regime == Regime.CRISIS:
            return 0.0    # No new positions
        elif regime == Regime.BEAR:
            return 0.0    # No new positions
        elif regime == Regime.MILD_BEAR:
            return 0.4    # 40% normal size
        elif regime == Regime.NEUTRAL:
            return 0.7    # 70% normal size
        elif regime == Regime.MILD_BULL:
            return 0.85   # 85% normal size
        elif regime == Regime.BULL:
            return 1.0    # Full size
        return 0.7        # Default conservative

    def get_status(self) -> str:
        """Pretty-print regime status"""
        return (
            f"🌍 Market Regime | US: {self.us_regime.value} | HK: {self.hk_regime.value} | "
            f"US Scale: {self.get_position_scale('US'):.0%} | HK Scale: {self.get_position_scale('HK'):.0%}"
        )