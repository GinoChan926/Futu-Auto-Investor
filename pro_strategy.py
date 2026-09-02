"""
Professional Multi-Indicator Trading Strategy
專業級多指標融合策略 — 機構級分析邏輯

指標組合:
  1. EMA Triple Crossover (9/21/55)     — 趨勢方向
  2. MACD Histogram                       — 動量確認
  3. RSI + Divergence                     — 超買超賣
  4. Bollinger Bands Squeeze              — 波動率突破
  5. ATR (Average True Range)             — 動態止蝕
  6. ADX (Average Directional Index)      — 趨勢強度
  7. Volume Profile                       — 成交量確認
"""

import pandas as pd
import numpy as np
from datetime import datetime
from enum import Enum
import config
from utils import to_yahoo_symbol

try:
    import yfinance as yf
except ImportError:
    yf = None


class ProSignal(Enum):
    STRONG_BUY = "🟢🟢 STRONG BUY (強烈買入)"
    BUY = "🟢 BUY (買入)"
    WEAK_BUY = "🟡🟢 WEAK BUY (偏多觀望)"
    HOLD = "⚪ HOLD (中性觀望)"
    WEAK_SELL = "🟡🔴 WEAK SELL (偏空觀望)"
    SELL = "🔴 SELL (賣出)"
    STRONG_SELL = "🔴🔴 STRONG SELL (強烈賣出)"


class ProfessionalStrategy:
    def __init__(self):
        self.ema_fast = config.EMA_FAST
        self.ema_mid = config.EMA_MID
        self.ema_slow = config.EMA_SLOW
        self.rsi_period = config.RSI_PERIOD
        self.atr_period = config.ATR_PERIOD

    # ------------------------------------------------------------------
    # 計算所有技術指標
    # ------------------------------------------------------------------
    def calculate_all_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """一次性計算所有專業指標"""
        if df.empty or len(df) < 60:
            return df

        close = df['Close']
        high = df['High']
        low = df['Low']
        volume = df['Volume']

        # 1. EMA 三重交叉
        df['EMA_fast'] = close.ewm(span=self.ema_fast, adjust=False).mean()
        df['EMA_mid'] = close.ewm(span=self.ema_mid, adjust=False).mean()
        df['EMA_slow'] = close.ewm(span=self.ema_slow, adjust=False).mean()

        # 2. MACD
        ema12 = close.ewm(span=config.MACD_FAST, adjust=False).mean()
        ema26 = close.ewm(span=config.MACD_SLOW, adjust=False).mean()
        df['MACD'] = ema12 - ema26
        df['MACD_signal'] = df['MACD'].ewm(span=config.MACD_SIGNAL, adjust=False).mean()
        df['MACD_hist'] = df['MACD'] - df['MACD_signal']

        # 3. RSI
        delta = close.diff()
        gain = delta.where(delta > 0, 0).ewm(span=self.rsi_period, adjust=False).mean()
        loss = (-delta.where(delta < 0, 0)).ewm(span=self.rsi_period, adjust=False).mean()
        rs = gain / loss
        df['RSI'] = 100 - (100 / (1 + rs))

        # 4. Bollinger Bands
        df['BB_mid'] = close.rolling(window=config.BB_PERIOD).mean()
        bb_std = close.rolling(window=config.BB_PERIOD).std()
        df['BB_upper'] = df['BB_mid'] + config.BB_STD * bb_std
        df['BB_lower'] = df['BB_mid'] - config.BB_STD * bb_std
        df['BB_width'] = (df['BB_upper'] - df['BB_lower']) / df['BB_mid']
        df['BB_pct'] = (close - df['BB_lower']) / (df['BB_upper'] - df['BB_lower'])

        # 5. ATR (Average True Range)
        tr1 = high - low
        tr2 = abs(high - close.shift(1))
        tr3 = abs(low - close.shift(1))
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        df['ATR'] = tr.rolling(window=self.atr_period).mean()

        # 6. ADX (Average Directional Index)
        plus_dm = high.diff()
        minus_dm = -low.diff()
        plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
        minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)
        atr_smooth = tr.ewm(span=self.atr_period, adjust=False).mean()
        plus_di = 100 * plus_dm.ewm(span=self.atr_period, adjust=False).mean() / atr_smooth
        minus_di = 100 * minus_dm.ewm(span=self.atr_period, adjust=False).mean() / atr_smooth
        dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di)
        df['ADX'] = dx.ewm(span=config.ADX_PERIOD, adjust=False).mean()
        df['plus_DI'] = plus_di
        df['minus_DI'] = minus_di

        # 7. Volume Analysis
        df['Vol_SMA'] = volume.rolling(window=20).mean()
        df['Vol_ratio'] = volume / df['Vol_SMA']

        # 8. Stochastic RSI
        rsi_min = df['RSI'].rolling(window=14).min()
        rsi_max = df['RSI'].rolling(window=14).max()
        df['Stoch_RSI'] = (df['RSI'] - rsi_min) / (rsi_max - rsi_min) * 100

        return df

    # ------------------------------------------------------------------
    # 專業評分系統 (0-100 分)
    # ------------------------------------------------------------------
    def score_stock(self, df: pd.DataFrame) -> dict:
        """
        多指標融合評分系統
        每個指標投票，最後加權平均得出總分 (0-100)
        50 = 中性，>70 = 買入，<30 = 賣出
        """
        if df.empty or len(df) < 60:
            return {
                'score': 50,
                'signal': ProSignal.HOLD,
                'reasons': ['數據不足'],
                'price': 0.0,
                'atr': 0.0,
                'rsi': 50.0,
                'adx': 0.0,
                'volume_ratio': 1.0,
                'price_above_ema': False,
                'trend_strength': 'neutral',
            }

        latest = df.iloc[-1]
        prev = df.iloc[-2]
        scores = {}
        reasons = []

        # --- 1. EMA 趨勢 (權重 25%) ---
        if latest['EMA_fast'] > latest['EMA_mid'] > latest['EMA_slow']:
            scores['EMA'] = 85  # 完美多頭排列
            reasons.append("EMA 多頭排列 (9>21>55)")
        elif latest['EMA_fast'] < latest['EMA_mid'] < latest['EMA_slow']:
            scores['EMA'] = 15  # 完美空頭排列
            reasons.append("EMA 空頭排列 (9<21<55)")
        elif latest['EMA_fast'] > latest['EMA_mid']:
            scores['EMA'] = 65
            reasons.append("EMA 短期偏多")
        elif latest['EMA_fast'] < latest['EMA_mid']:
            scores['EMA'] = 35
            reasons.append("EMA 短期偏空")
        else:
            scores['EMA'] = 50

        # --- 2. MACD 動量 (權重 20%) ---
        if latest['MACD_hist'] > 0 and prev['MACD_hist'] <= 0:
            scores['MACD'] = 90  # MACD 柱由負轉正（金叉）
            reasons.append("MACD 柱狀圖金叉")
        elif latest['MACD_hist'] < 0 and prev['MACD_hist'] >= 0:
            scores['MACD'] = 10  # MACD 柱由正轉負（死叉）
            reasons.append("MACD 柱狀圖死叉")
        elif latest['MACD_hist'] > 0 and latest['MACD_hist'] > prev['MACD_hist']:
            scores['MACD'] = 75  # 動量增強
            reasons.append("MACD 動量增強")
        elif latest['MACD_hist'] < 0 and latest['MACD_hist'] < prev['MACD_hist']:
            scores['MACD'] = 25
            reasons.append("MACD 動量減弱")
        else:
            scores['MACD'] = 50

        # --- 3. RSI 超買超賣 (權重 15%) ---
        rsi = latest['RSI']
        if rsi < config.RSI_OVERSOLD:
            scores['RSI'] = 85
            reasons.append(f"RSI 超賣 ({rsi:.1f})")
        elif rsi > config.RSI_OVERBOUGHT:
            scores['RSI'] = 15
            reasons.append(f"RSI 超買 ({rsi:.1f})")
        elif 40 <= rsi <= 60:
            scores['RSI'] = 50
            reasons.append(f"RSI 中性 ({rsi:.1f})")
        elif rsi < 40:
            scores['RSI'] = 65
            reasons.append(f"RSI 偏低 ({rsi:.1f})")
        else:
            scores['RSI'] = 35
            reasons.append(f"RSI 偏高 ({rsi:.1f})")

        # --- 4. Bollinger Bands (權重 15%) ---
        bb_pct = latest['BB_pct']
        bb_width = latest['BB_width']
        if bb_pct < 0.05:
            scores['BB'] = 80  # 觸及下軌（超賣）
            reasons.append("Bollinger 觸及下軌")
        elif bb_pct > 0.95:
            scores['BB'] = 20  # 觸及上軌（超買）
            reasons.append("Bollinger 觸及上軌")
        elif bb_width < df['BB_width'].rolling(50).mean().iloc[-1] * 0.7:
            scores['BB'] = 70  # Squeeze（即將突破）
            reasons.append("Bollinger Squeeze (即將突破)")
        else:
            scores['BB'] = 50

        # --- 5. ADX 趨勢強度 (權重 10%) ---
        adx = latest['ADX']
        if adx > config.ADX_TREND_THRESHOLD:
            if latest['plus_DI'] > latest['minus_DI']:
                scores['ADX'] = 80
                reasons.append(f"ADX 強趨勢向上 ({adx:.1f})")
            else:
                scores['ADX'] = 20
                reasons.append(f"ADX 強趨勢向下 ({adx:.1f})")
        else:
            scores['ADX'] = 50
            reasons.append(f"ADX 無明確趨勢 ({adx:.1f})")

        # --- 6. 成交量確認 (權重 10%) ---
        vol_ratio = latest['Vol_ratio']
        if vol_ratio > 2.0:
            scores['Volume'] = 75
            reasons.append(f"成交量放大 ({vol_ratio:.1f}x)")
        elif vol_ratio < 0.5:
            scores['Volume'] = 40
            reasons.append(f"成交量萎縮 ({vol_ratio:.1f}x)")
        else:
            scores['Volume'] = 55

        # --- 7. Stochastic RSI (權重 5%) ---
        stoch = latest['Stoch_RSI']
        if stoch < 20:
            scores['StochRSI'] = 80
            reasons.append(f"StochRSI 超賣 ({stoch:.0f})")
        elif stoch > 80:
            scores['StochRSI'] = 20
            reasons.append(f"StochRSI 超買 ({stoch:.0f})")
        else:
            scores['StochRSI'] = 50

        # === 加權總分 ===
        weights = {
            'EMA': 0.25, 'MACD': 0.20, 'RSI': 0.15,
            'BB': 0.15, 'ADX': 0.10, 'Volume': 0.10, 'StochRSI': 0.05
        }

        total_score = sum(scores[k] * weights[k] for k in weights)

        # 判斷訊號
        if total_score >= 80:
            signal = ProSignal.STRONG_BUY
        elif total_score >= 70:
            signal = ProSignal.BUY
        elif total_score >= 60:
            signal = ProSignal.WEAK_BUY
        elif total_score >= 40:
            signal = ProSignal.HOLD
        elif total_score >= 30:
            signal = ProSignal.WEAK_SELL
        elif total_score >= 20:
            signal = ProSignal.SELL
        else:
            signal = ProSignal.STRONG_SELL

        price_above_ema = latest['Close'] > latest['EMA_mid']
        trend_strength = 'bullish' if latest['ADX'] > config.MIN_TRUSTED_TREND and latest['plus_DI'] > latest['minus_DI'] else 'bearish' if latest['ADX'] > config.MIN_TRUSTED_TREND and latest['plus_DI'] < latest['minus_DI'] else 'neutral'

        result = {
            'score': round(total_score, 1),
            'signal': signal,
            'scores': scores,
            'reasons': reasons,
            'price': float(latest['Close']),
            'atr': float(latest['ATR']),
            'rsi': float(rsi),
            'adx': float(adx),
            'volume_ratio': float(latest['Vol_ratio']),
            'price_above_ema': price_above_ema,
            'trend_strength': trend_strength,
        }
        result.update(self.evaluate_trade_decision(result))
        return result

    def evaluate_trade_decision(self, result: dict) -> dict:
        """Professional entry/exit gate with multi-confirmation logic."""
        score = float(result.get('score', 50))
        signal = result.get('signal', ProSignal.HOLD)
        price = float(result.get('price', 0))
        rsi = float(result.get('rsi', 50))
        adx = float(result.get('adx', 0))
        volume_ratio = float(result.get('volume_ratio', 1.0))
        price_above_ema = bool(result.get('price_above_ema', False))

        bullish_confirmations = 0
        bearish_confirmations = 0

        if price_above_ema:
            bullish_confirmations += 1
        if adx >= config.MIN_TRUSTED_TREND:
            bullish_confirmations += 1
        if volume_ratio >= config.MIN_VOLUME_RATIO:
            bullish_confirmations += 1
        if 40 <= rsi <= 70:
            bullish_confirmations += 1
        if price <= 0:
            bullish_confirmations = 0

        if not price_above_ema:
            bearish_confirmations += 1
        if adx >= config.MIN_TRUSTED_TREND:
            bearish_confirmations += 1
        if volume_ratio < 1.0:
            bearish_confirmations += 1
        if rsi >= 70:
            bearish_confirmations += 1

        buy_ready = (
            score >= config.ENTRY_CONFIRMATION_SCORE and
            signal in [ProSignal.BUY, ProSignal.STRONG_BUY] and
            bullish_confirmations >= 3 and
            price_above_ema
        )

        sell_ready = (
            score <= config.EXIT_CONFIRMATION_SCORE or
            signal in [ProSignal.SELL, ProSignal.STRONG_SELL] and
            bearish_confirmations >= 3
        )

        if buy_ready:
            action = "BUY"
            confidence = min(99, int((score - 70) * 2 + bullish_confirmations * 8))
        elif sell_ready:
            action = "SELL"
            confidence = min(99, int((35 - score) * 2 + bearish_confirmations * 8))
        else:
            action = "HOLD"
            confidence = 50

        return {
            'action': action,
            'entry_ready': buy_ready,
            'exit_ready': sell_ready,
            'confidence': max(0, min(100, confidence)),
            'bullish_confirmations': bullish_confirmations,
            'bearish_confirmations': bearish_confirmations,
        }

    # ------------------------------------------------------------------
    # 完整分析入口
    # ------------------------------------------------------------------
    def analyze(self, symbol: str) -> dict:
        """分析單隻股票，返回專業評分"""
        clean = to_yahoo_symbol(symbol)

        if yf is None:
            return {'score': 50, 'signal': ProSignal.HOLD, 'reasons': ['yfinance 未安裝']}

        try:
            ticker = yf.Ticker(clean)
            hist = ticker.history(period="6mo")
            if hist.empty:
                return {'score': 50, 'signal': ProSignal.HOLD, 'reasons': ['無數據']}

            df = self.calculate_all_indicators(hist)
            result = self.score_stock(df)
            result['symbol'] = symbol
            return result

        except Exception as e:
            return {'score': 50, 'signal': ProSignal.HOLD, 'reasons': [f'錯誤: {e}']}

    def print_analysis(self, result: dict):
        """靚靚咁印出分析結果"""
        symbol = result.get('symbol', 'N/A')
        score = result.get('score', 50)
        signal = result.get('signal', ProSignal.HOLD)
        scores = result.get('scores', {})

        # 分數顏色條
        bar_len = int(score / 5)
        bar = "█" * bar_len + "░" * (20 - bar_len)

        print(f"\n{'='*65}")
        print(f"📊 {symbol} 專業分析報告")
        print(f"{'='*65}")
        print(f"  綜合評分: [{bar}] {score}/100")
        print(f"  交易訊號: {signal.value}")
        print(f"  現價:     ${result.get('price', 0):.2f}")
        print(f"  ATR:      ${result.get('atr', 0):.2f}")
        print(f"  RSI:      {result.get('rsi', 0):.1f}")
        print(f"  ADX:      {result.get('adx', 0):.1f}")
        print(f"\n  指標明細:")
        for k, v in scores.items():
            indicator_bar = "█" * int(v / 10) + "░" * (10 - int(v / 10))
            print(f"    {k:10s} [{indicator_bar}] {v:.0f}/100")
        print(f"\n  分析原因:")
        for r in result.get('reasons', []):
            print(f"    • {r}")
        print(f"{'='*65}")