"""
Advanced Multi-Strategy Engine — Production Hardened
7 Factors + 3 Strategies (Momentum + Contrarian + Breakout)
+ Liquidity Filter + Bid-Ask Spread Filter + Dynamic Parameter Loading
"""

import pandas as pd
import numpy as np
from enum import Enum
import config


class Signal(Enum):
    STRONG_BUY = "🟢🟢 STRONG BUY"
    BUY = "🟢 BUY"
    CONTRARIAN_BUY = "🟣 CONTRARIAN BUY"
    BREAKOUT_BUY = "⚡ BREAKOUT BUY"
    HOLD = "⚪ HOLD"
    SELL = "🔴 SELL"
    STRONG_SELL = "🔴🔴 STRONG SELL"


class Strategy(Enum):
    MOMENTUM = "MOMENTUM"
    CONTRARIAN = "CONTRARIAN"
    BREAKOUT = "BREAKOUT"
    NONE = "NONE"


class AdvancedStrategy:
    """Multi-strategy analyzer with 12+ technical indicators, liquidity + spread filter"""

    def __init__(self):
        self.reload_params()

    def reload_params(self):
        """Reload parameters from config (called after auto-optimization)"""
        self.ema_fast = config.EMA_FAST
        self.ema_mid = config.EMA_MID
        self.ema_slow = config.EMA_SLOW
        self.rsi_period = config.RSI_PERIOD
        self.atr_period = config.ATR_PERIOD

    # ==================================================================
    # 1. Calculate All Technical Indicators
    # ==================================================================
    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty or len(df) < 60:
            return df

        close = df['Close']
        high = df['High']
        low = df['Low']
        volume = df['Volume']

        # EMAs
        df['EMA9'] = close.ewm(span=self.ema_fast, adjust=False).mean()
        df['EMA21'] = close.ewm(span=self.ema_mid, adjust=False).mean()
        df['EMA55'] = close.ewm(span=self.ema_slow, adjust=False).mean()

        # SMA 200
        if len(df) >= config.SMA_200:
            df['SMA200'] = close.rolling(window=config.SMA_200).mean()
        else:
            df['SMA200'] = close.rolling(window=min(len(df), 50)).mean()

        # MACD
        ema12 = close.ewm(span=config.MACD_FAST, adjust=False).mean()
        ema26 = close.ewm(span=config.MACD_SLOW, adjust=False).mean()
        df['MACD'] = ema12 - ema26
        df['MACD_signal'] = df['MACD'].ewm(span=config.MACD_SIGNAL, adjust=False).mean()
        df['MACD_hist'] = df['MACD'] - df['MACD_signal']

        # RSI
        delta = close.diff()
        gain = delta.where(delta > 0, 0).ewm(span=self.rsi_period, adjust=False).mean()
        loss = (-delta.where(delta < 0, 0)).ewm(span=self.rsi_period, adjust=False).mean()
        rs = gain / (loss + 1e-10)
        df['RSI'] = 100 - (100 / (1 + rs))

        # Bollinger Bands
        df['BB_mid'] = close.rolling(window=config.BB_PERIOD).mean()
        bb_std = close.rolling(window=config.BB_PERIOD).std()
        df['BB_upper'] = df['BB_mid'] + config.BB_STD * bb_std
        df['BB_lower'] = df['BB_mid'] - config.BB_STD * bb_std
        df['BB_pct'] = (close - df['BB_lower']) / (df['BB_upper'] - df['BB_lower'] + 1e-10)
        df['BB_width'] = (df['BB_upper'] - df['BB_lower']) / (df['BB_mid'] + 1e-10)

        # ATR
        tr1 = high - low
        tr2 = abs(high - close.shift(1))
        tr3 = abs(low - close.shift(1))
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        df['ATR'] = tr.rolling(window=self.atr_period).mean()
        df['ATR_pct'] = df['ATR'] / close

        # Keltner Channels
        df['KC_mid'] = close.ewm(span=config.KELTNER_PERIOD, adjust=False).mean()
        df['KC_upper'] = df['KC_mid'] + config.KELTNER_MULT * df['ATR']
        df['KC_lower'] = df['KC_mid'] - config.KELTNER_MULT * df['ATR']

        # ADX
        plus_dm = high.diff()
        minus_dm = -low.diff()
        plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
        minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)
        atr_smooth = tr.ewm(span=self.atr_period, adjust=False).mean()
        plus_di = 100 * plus_dm.ewm(span=self.atr_period, adjust=False).mean() / (atr_smooth + 1e-10)
        minus_di = 100 * minus_dm.ewm(span=self.atr_period, adjust=False).mean() / (atr_smooth + 1e-10)
        dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 1e-10)
        df['ADX'] = dx.ewm(span=config.ADX_PERIOD, adjust=False).mean()
        df['plus_DI'] = plus_di
        df['minus_DI'] = minus_di

        # Stochastic
        low_min = low.rolling(window=config.STOCH_K).min()
        high_max = high.rolling(window=config.STOCH_K).max()
        df['STOCH_K'] = 100 * (close - low_min) / (high_max - low_min + 1e-10)
        df['STOCH_D'] = df['STOCH_K'].rolling(window=config.STOCH_D).mean()

        # Volume
        df['Vol_SMA'] = volume.rolling(window=config.VOLUME_SMA).mean()
        df['Vol_ratio'] = volume / (df['Vol_SMA'] + 1e-10)

        # OBV
        df['OBV'] = (np.sign(close.diff()) * volume).fillna(0).cumsum()
        df['OBV_SMA'] = df['OBV'].rolling(window=config.OBV_PERIOD).mean()
        df['OBV_trend'] = (df['OBV'] - df['OBV_SMA']) / (df['OBV_SMA'].abs() + 1e-10)

        # Price changes
        df['price_change_1d'] = close.pct_change()
        df['price_change_5d'] = close.pct_change(periods=5)
        df['price_change_20d'] = close.pct_change(periods=20)

        # Pivots
        recent = df.tail(config.PIVOT_LOOKBACK)
        df['pivot_high'] = recent['High'].max()
        df['pivot_low'] = recent['Low'].min()
        df['distance_to_high'] = (df['pivot_high'] - close) / close
        df['distance_to_low'] = (close - df['pivot_low']) / close

        # Fibonacci
        fib_high = df['High'].tail(config.FIBONACCI_LOOKBACK).max()
        fib_low = df['Low'].tail(config.FIBONACCI_LOOKBACK).min()
        fib_diff = fib_high - fib_low
        df['fib_236'] = fib_high - 0.236 * fib_diff
        df['fib_382'] = fib_high - 0.382 * fib_diff
        df['fib_500'] = fib_high - 0.500 * fib_diff
        df['fib_618'] = fib_high - 0.618 * fib_diff

        return df

    # ==================================================================
    # 2. Liquidity Filter with Bid-Ask Spread Check
    # ==================================================================
    def check_liquidity(self, df: pd.DataFrame, stock: str,
                        bid: float = 0, ask: float = 0) -> dict:
        """
        Liquidity gate with 3 checks:
          1. Minimum daily turnover
          2. Volume vs 20-day average
          3. Bid-Ask spread (if bid/ask provided)
        """
        if df.empty or len(df) < 20:
            return {
                "pass": False,
                "reason": "Insufficient data",
                "turnover": 0, "vol_ratio": 0, "spread_pct": 0,
            }

        latest = df.iloc[-2] if len(df) >= 2 else df.iloc[-1]
        volume = float(latest.get('Volume', 0))
        close = float(latest.get('Close', 0))
        turnover = volume * close

        vol_sma = df['Volume'].rolling(20).mean().iloc[-1]
        vol_ratio = volume / (vol_sma + 1e-10) if vol_sma > 0 else 0

        if stock.startswith('HK.'):
            min_turnover = config.MIN_DAILY_TURNOVER_HK
            curr = "HK$"
        else:
            min_turnover = config.MIN_DAILY_TURNOVER_US
            curr = "US$"

        # Check 1: Minimum turnover
        if turnover < min_turnover:
            return {
                "pass": False,
                "reason": f"Low turnover {curr}{turnover/1e6:.1f}M < {curr}{min_turnover/1e6:.0f}M",
                "turnover": turnover, "vol_ratio": vol_ratio, "spread_pct": 0,
            }

        # Check 2: Volume ratio
        if vol_ratio < config.MIN_VOLUME_RATIO_FOR_ENTRY:
            return {
                "pass": False,
                "reason": f"Weak volume {vol_ratio:.2f}x < {config.MIN_VOLUME_RATIO_FOR_ENTRY}x",
                "turnover": turnover, "vol_ratio": vol_ratio, "spread_pct": 0,
            }

        # Check 3: Bid-Ask Spread
        spread_pct = 0
        if bid > 0 and ask > 0:
            spread_pct = (ask - bid) / bid
            if spread_pct > config.MAX_BID_ASK_SPREAD_PCT:
                return {
                    "pass": False,
                    "reason": f"Wide spread {spread_pct:.2%} > {config.MAX_BID_ASK_SPREAD_PCT:.1%}",
                    "turnover": turnover, "vol_ratio": vol_ratio,
                    "spread_pct": spread_pct,
                }

        return {
            "pass": True,
            "reason": f"OK ({curr}{turnover/1e6:.1f}M, vol {vol_ratio:.1f}x, spread {spread_pct:.2%})",
            "turnover": turnover, "vol_ratio": vol_ratio, "spread_pct": spread_pct,
        }

    # ==================================================================
    # 3. Strategy 1: Momentum
    # ==================================================================
    def analyze_momentum(self, df: pd.DataFrame) -> dict:
        latest = df.iloc[-1]
        prev = df.iloc[-2]
        scores = {}

        if latest['EMA9'] > latest['EMA21'] > latest['EMA55']:
            scores['EMA'] = 90
        elif latest['EMA9'] > latest['EMA21']:
            scores['EMA'] = 70
        elif latest['EMA9'] < latest['EMA21'] < latest['EMA55']:
            scores['EMA'] = 10
        else:
            scores['EMA'] = 40

        if latest['MACD_hist'] > 0 and prev['MACD_hist'] <= 0:
            scores['MACD'] = 95
        elif latest['MACD_hist'] > prev['MACD_hist'] > 0:
            scores['MACD'] = 75
        elif latest['MACD_hist'] < prev['MACD_hist'] < 0:
            scores['MACD'] = 25
        else:
            scores['MACD'] = 50

        adx = latest['ADX']
        if adx > 30 and latest['plus_DI'] > latest['minus_DI']:
            scores['ADX'] = 80
        elif adx > 20 and latest['plus_DI'] > latest['minus_DI']:
            scores['ADX'] = 65
        elif adx > 30 and latest['plus_DI'] < latest['minus_DI']:
            scores['ADX'] = 20
        else:
            scores['ADX'] = 50

        vol_ratio = latest['Vol_ratio']
        obv_trend = latest['OBV_trend']
        if vol_ratio > 1.5 and obv_trend > 0:
            scores['Volume'] = 75
        elif vol_ratio < 0.7:
            scores['Volume'] = 30
        else:
            scores['Volume'] = 50

        if latest['Close'] > latest['SMA200']:
            scores['LongTerm'] = 70
        else:
            scores['LongTerm'] = 30

        weights = {'EMA': 0.30, 'MACD': 0.25, 'ADX': 0.20, 'Volume': 0.15, 'LongTerm': 0.10}
        score = sum(scores[k] * w for k, w in weights.items())
        return {'strategy': 'MOMENTUM', 'score': score, 'sub_scores': scores}

    # ==================================================================
    # 4. Strategy 2: Contrarian
    # ==================================================================
    def analyze_contrarian(self, df: pd.DataFrame) -> dict:
        latest = df.iloc[-1]
        scores = {}

        rsi = latest['RSI']
        if rsi < config.RSI_EXTREME_OVERSOLD:
            scores['RSI'] = 95
        elif rsi < config.RSI_OVERSOLD:
            scores['RSI'] = 80
        elif rsi < 40:
            scores['RSI'] = 60
        else:
            scores['RSI'] = 20

        bb_pct = latest['BB_pct']
        if bb_pct < 0.05:
            scores['BB'] = 90
        elif bb_pct < config.CONTRARIAN_BB_MAX:
            scores['BB'] = 75
        elif bb_pct < 0.3:
            scores['BB'] = 55
        else:
            scores['BB'] = 20

        stoch_k = latest['STOCH_K']
        if stoch_k < 20:
            scores['Stoch'] = 85
        elif stoch_k < 30:
            scores['Stoch'] = 65
        else:
            scores['Stoch'] = 30

        long_term = latest['price_change_20d']
        if long_term > -0.15:
            scores['Quality'] = 70
        elif long_term > -0.25:
            scores['Quality'] = 40
        else:
            scores['Quality'] = 10

        close = latest['Close']
        if close < latest['fib_618']:
            scores['Fib'] = 80
        elif close < latest['fib_500']:
            scores['Fib'] = 65
        elif close < latest['fib_382']:
            scores['Fib'] = 50
        else:
            scores['Fib'] = 30

        weights = {'RSI': 0.30, 'BB': 0.25, 'Stoch': 0.20, 'Quality': 0.15, 'Fib': 0.10}
        score = sum(scores[k] * w for k, w in weights.items())
        return {'strategy': 'CONTRARIAN', 'score': score, 'sub_scores': scores}

    # ==================================================================
    # 5. Strategy 3: Breakout
    # ==================================================================
    def analyze_breakout(self, df: pd.DataFrame) -> dict:
        latest = df.iloc[-1]
        scores = {}

        vol_ratio = latest['Vol_ratio']
        if vol_ratio > 3.0:
            scores['Volume'] = 95
        elif vol_ratio > config.BREAKOUT_VOLUME_MULT:
            scores['Volume'] = 80
        elif vol_ratio > 1.5:
            scores['Volume'] = 60
        else:
            scores['Volume'] = 20

        price_change = latest['price_change_1d']
        if price_change > 0.05:
            scores['Price'] = 90
        elif price_change > config.BREAKOUT_PRICE_CHANGE:
            scores['Price'] = 70
        elif price_change > 0:
            scores['Price'] = 50
        else:
            scores['Price'] = 20

        distance_to_high = latest['distance_to_high']
        if distance_to_high < 0.02:
            scores['Breakout'] = 85
        elif distance_to_high < 0.05:
            scores['Breakout'] = 65
        else:
            scores['Breakout'] = 40

        if latest['Close'] > latest['KC_upper']:
            scores['KC'] = 80
        elif latest['Close'] > latest['KC_mid']:
            scores['KC'] = 60
        else:
            scores['KC'] = 30

        weights = {'Volume': 0.35, 'Price': 0.30, 'Breakout': 0.20, 'KC': 0.15}
        score = sum(scores[k] * w for k, w in weights.items())
        return {'strategy': 'BREAKOUT', 'score': score, 'sub_scores': scores}

    # ==================================================================
    # 6. Main Analysis Pipeline
    # ==================================================================
    def analyze(self, df: pd.DataFrame, stock: str = "",
                bid: float = 0, ask: float = 0) -> dict:
        """
        Full analysis pipeline with liquidity + spread gate.
        Args:
            df: OHLCV DataFrame
            stock: Stock code (for liquidity check)
            bid: Real-time bid price (for spread check)
            ask: Real-time ask price (for spread check)
        """
        df = self.calculate_indicators(df)

        if df.empty or len(df) < 60:
            return self._empty_result()

        latest = df.iloc[-1]

        momentum = self.analyze_momentum(df)
        contrarian = self.analyze_contrarian(df)
        breakout = self.analyze_breakout(df)

        strategies = [momentum, contrarian, breakout]
        best = max(strategies, key=lambda x: x['score'])
        strategy_type = best['strategy']
        score = best['score']

        if strategy_type == 'MOMENTUM':
            if score >= 78:
                signal = Signal.STRONG_BUY
                action = 'BUY'
                strategy_used = Strategy.MOMENTUM
            elif score >= config.MOMENTUM_ENTRY_SCORE:
                signal = Signal.BUY
                action = 'BUY'
                strategy_used = Strategy.MOMENTUM
            elif score <= config.MOMENTUM_EXIT_SCORE:
                signal = Signal.SELL
                action = 'SELL'
                strategy_used = Strategy.NONE
            else:
                signal = Signal.HOLD
                action = 'HOLD'
                strategy_used = Strategy.NONE
        elif strategy_type == 'CONTRARIAN':
            if score >= 75 and latest['RSI'] < config.RSI_OVERSOLD:
                signal = Signal.CONTRARIAN_BUY
                action = 'BUY'
                strategy_used = Strategy.CONTRARIAN
            else:
                signal = Signal.HOLD
                action = 'HOLD'
                strategy_used = Strategy.NONE
        elif strategy_type == 'BREAKOUT':
            if score >= 70:
                signal = Signal.BREAKOUT_BUY
                action = 'BUY'
                strategy_used = Strategy.BREAKOUT
            else:
                signal = Signal.HOLD
                action = 'HOLD'
                strategy_used = Strategy.NONE
        else:
            signal = Signal.HOLD
            action = 'HOLD'
            strategy_used = Strategy.NONE

        confidence = min(100, max(0, int(score - 30)))

        entry_ready = False
        exit_ready = False

        if action == 'BUY':
            if strategy_used == Strategy.MOMENTUM and confidence >= config.MIN_CONFIDENCE_MOMENTUM:
                entry_ready = True
            elif strategy_used == Strategy.CONTRARIAN and confidence >= config.MIN_CONFIDENCE_CONTRARIAN:
                entry_ready = True
            elif strategy_used == Strategy.BREAKOUT and confidence >= config.MIN_CONFIDENCE_BREAKOUT:
                entry_ready = True

        if action == 'SELL' and score <= 35:
            exit_ready = True

        # === LIQUIDITY + SPREAD FILTER ===
        liquidity_pass = True
        liquidity_reason = 'N/A'
        turnover = 0
        vol_ratio_liq = 0
        spread_pct = 0

        if stock:
            liq = self.check_liquidity(df, stock, bid=bid, ask=ask)
            liquidity_pass = liq['pass']
            liquidity_reason = liq['reason']
            turnover = liq['turnover']
            vol_ratio_liq = liq['vol_ratio']
            spread_pct = liq['spread_pct']

            if not liquidity_pass:
                entry_ready = False

        return {
            'score': round(score, 1),
            'signal': signal,
            'action': action,
            'strategy': strategy_used.value,
            'confidence': confidence,
            'price': float(latest['Close']),
            'atr': float(latest['ATR']),
            'rsi': float(latest['RSI']),
            'adx': float(latest['ADX']),
            'volume_ratio': float(latest['Vol_ratio']),
            'bb_pct': float(latest['BB_pct']),
            'entry_ready': entry_ready,
            'exit_ready': exit_ready,
            'momentum_score': round(momentum['score'], 1),
            'contrarian_score': round(contrarian['score'], 1),
            'breakout_score': round(breakout['score'], 1),
            'liquidity_pass': liquidity_pass,
            'liquidity_reason': liquidity_reason,
            'turnover': turnover,
            'liq_vol_ratio': vol_ratio_liq,
            'spread_pct': spread_pct,
        }

    def _empty_result(self):
        return {
            'score': 50, 'signal': Signal.HOLD, 'action': 'HOLD',
            'strategy': 'NONE', 'confidence': 0, 'price': 0, 'atr': 0,
            'rsi': 50, 'adx': 0, 'volume_ratio': 1.0, 'bb_pct': 0.5,
            'entry_ready': False, 'exit_ready': False,
            'momentum_score': 50, 'contrarian_score': 50, 'breakout_score': 50,
            'liquidity_pass': False, 'liquidity_reason': 'No data',
            'turnover': 0, 'liq_vol_ratio': 0, 'spread_pct': 0,
        }