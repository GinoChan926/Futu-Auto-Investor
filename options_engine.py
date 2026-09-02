"""
Professional Options Engine
7-Factor Scoring + IV Rank + Greeks-Aware Contract Selection
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import config
from utils import to_yahoo_symbol

try:
    import yfinance as yf
except ImportError:
    yf = None

try:
    from scipy.stats import norm
except ImportError:  # pragma: no cover - runtime fallback when SciPy is unavailable
    norm = None


class OptionsEngine:
    def __init__(self):
        self.last_contract_reject_reason = ""

    # ------------------------------------------------------------------
    # 1. Underlying Analysis (7-Factor + IV Rank)
    # ------------------------------------------------------------------
    def analyze_underlying(self, ticker_symbol: str) -> dict:
        """
        Full professional analysis of the underlying stock.
        Returns score (0-100), direction, IV Rank, and all sub-scores.
        """
        symbol = to_yahoo_symbol(ticker_symbol)
        if yf is None:
            return self._empty_result(ticker_symbol, "yfinance not installed")

        try:
            ticker = yf.Ticker(symbol)
            df = ticker.history(period="1y")
            if df.empty or len(df) < 60:
                return self._empty_result(ticker_symbol, "Insufficient data")

            close = df['Close']
            high = df['High']
            low = df['Low']
            volume = df['Volume']
            current_price = float(close.iloc[-1])

            scores = {}
            reasons = []

            # --- Factor 1: EMA Triple (25%) ---
            ema9 = close.ewm(span=config.EMA_FAST, adjust=False).mean()
            ema21 = close.ewm(span=config.EMA_MID, adjust=False).mean()
            ema55 = close.ewm(span=config.EMA_SLOW, adjust=False).mean()

            if float(ema9.iloc[-1]) > float(ema21.iloc[-1]) > float(ema55.iloc[-1]):
                scores['EMA'] = 85
                reasons.append("EMA bullish alignment (9>21>55)")
            elif float(ema9.iloc[-1]) < float(ema21.iloc[-1]) < float(ema55.iloc[-1]):
                scores['EMA'] = 15
                reasons.append("EMA bearish alignment (9<21<55)")
            elif float(ema9.iloc[-1]) > float(ema21.iloc[-1]):
                scores['EMA'] = 65
                reasons.append("EMA short-term bullish")
            else:
                scores['EMA'] = 35
                reasons.append("EMA short-term bearish")

            # --- Factor 2: MACD (20%) ---
            ema12 = close.ewm(span=config.MACD_FAST, adjust=False).mean()
            ema26 = close.ewm(span=config.MACD_SLOW, adjust=False).mean()
            macd = ema12 - ema26
            sig = macd.ewm(span=config.MACD_SIGNAL, adjust=False).mean()
            hist = macd - sig

            if float(hist.iloc[-1]) > 0 and float(hist.iloc[-2]) <= 0:
                scores['MACD'] = 90
                reasons.append("MACD histogram golden cross")
            elif float(hist.iloc[-1]) < 0 and float(hist.iloc[-2]) >= 0:
                scores['MACD'] = 10
                reasons.append("MACD histogram death cross")
            elif float(hist.iloc[-1]) > 0 and float(hist.iloc[-1]) > float(hist.iloc[-2]):
                scores['MACD'] = 75
                reasons.append("MACD momentum expanding")
            elif float(hist.iloc[-1]) < 0 and float(hist.iloc[-1]) < float(hist.iloc[-2]):
                scores['MACD'] = 25
                reasons.append("MACD momentum contracting")
            else:
                scores['MACD'] = 50
                reasons.append("MACD neutral")

            # --- Factor 3: RSI (15%) ---
            delta = close.diff()
            gain = delta.where(delta > 0, 0).ewm(span=config.RSI_PERIOD, adjust=False).mean()
            loss = (-delta.where(delta < 0, 0)).ewm(span=config.RSI_PERIOD, adjust=False).mean()
            rs = gain / loss
            rsi = 100 - (100 / (1 + rs))
            cur_rsi = float(rsi.iloc[-1])

            if cur_rsi < config.RSI_OVERSOLD:
                scores['RSI'] = 85
                reasons.append(f"RSI oversold ({cur_rsi:.1f})")
            elif cur_rsi > config.RSI_OVERBOUGHT:
                scores['RSI'] = 15
                reasons.append(f"RSI overbought ({cur_rsi:.1f})")
            elif cur_rsi < 40:
                scores['RSI'] = 65
                reasons.append(f"RSI low ({cur_rsi:.1f})")
            elif cur_rsi > 60:
                scores['RSI'] = 35
                reasons.append(f"RSI high ({cur_rsi:.1f})")
            else:
                scores['RSI'] = 50
                reasons.append(f"RSI neutral ({cur_rsi:.1f})")

            # --- Factor 4: Bollinger Bands (15%) ---
            bb_mid = close.rolling(config.BB_PERIOD).mean()
            bb_std = close.rolling(config.BB_PERIOD).std()
            bb_upper = bb_mid + config.BB_STD * bb_std
            bb_lower = bb_mid - config.BB_STD * bb_std
            bb_pct = float((close.iloc[-1] - bb_lower.iloc[-1]) /
                           (bb_upper.iloc[-1] - bb_lower.iloc[-1]))

            if bb_pct < 0.05:
                scores['BB'] = 80
                reasons.append("Bollinger lower band touch")
            elif bb_pct > 0.95:
                scores['BB'] = 20
                reasons.append("Bollinger upper band touch")
            else:
                scores['BB'] = 50
                reasons.append(f"Bollinger mid-range ({bb_pct:.0%})")

            # --- Factor 5: ADX Trend Strength (10%) ---
            plus_dm = high.diff()
            minus_dm = -low.diff()
            plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
            minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)
            tr = pd.concat([high - low,
                            abs(high - close.shift(1)),
                            abs(low - close.shift(1))], axis=1).max(axis=1)
            atr_s = tr.ewm(span=config.ATR_PERIOD, adjust=False).mean()
            plus_di = 100 * plus_dm.ewm(span=config.ATR_PERIOD, adjust=False).mean() / atr_s
            minus_di = 100 * minus_dm.ewm(span=config.ATR_PERIOD, adjust=False).mean() / atr_s
            dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 1e-10)
            adx = float(dx.ewm(span=config.ADX_PERIOD, adjust=False).mean().iloc[-1])

            if adx > config.ADX_TREND_THRESHOLD:
                if float(plus_di.iloc[-1]) > float(minus_di.iloc[-1]):
                    scores['ADX'] = 80
                    reasons.append(f"ADX strong uptrend ({adx:.1f})")
                else:
                    scores['ADX'] = 20
                    reasons.append(f"ADX strong downtrend ({adx:.1f})")
            else:
                scores['ADX'] = 50
                reasons.append(f"ADX no trend ({adx:.1f})")

            # --- Factor 6: Volume (10%) ---
            vol_sma = volume.rolling(20).mean()
            vol_ratio = float(volume.iloc[-1] / vol_sma.iloc[-1]) if vol_sma.iloc[-1] > 0 else 1.0
            if vol_ratio > 2.0:
                scores['Volume'] = 75
                reasons.append(f"Volume surge ({vol_ratio:.1f}x)")
            elif vol_ratio < 0.5:
                scores['Volume'] = 35
                reasons.append(f"Volume dry ({vol_ratio:.1f}x)")
            else:
                scores['Volume'] = 55
                reasons.append(f"Volume normal ({vol_ratio:.1f}x)")

            # --- Factor 7: Stoch RSI (5%) ---
            rsi_min = rsi.rolling(14).min()
            rsi_max = rsi.rolling(14).max()
            stoch_rsi = float(((rsi - rsi_min) / (rsi_max - rsi_min + 1e-10)).iloc[-1] * 100)
            if stoch_rsi < 20:
                scores['StochRSI'] = 80
                reasons.append(f"StochRSI oversold ({stoch_rsi:.0f})")
            elif stoch_rsi > 80:
                scores['StochRSI'] = 20
                reasons.append(f"StochRSI overbought ({stoch_rsi:.0f})")
            else:
                scores['StochRSI'] = 50

            # === Weighted Total ===
            weights = {
                'EMA': 0.25, 'MACD': 0.20, 'RSI': 0.15,
                'BB': 0.15, 'ADX': 0.10, 'Volume': 0.10, 'StochRSI': 0.05
            }
            total_score = sum(scores.get(k, 50) * w for k, w in weights.items())
            total_score = max(0, min(100, total_score))

            # --- IV Rank (separate from score, used as filter) ---
            iv_rank = self._calculate_iv_rank(ticker)

            # --- ATR for stop-loss ---
            cur_atr = float(atr_s.iloc[-1])

            # --- Direction ---
            bull = config.OPT_BULLISH_THRESHOLD
            bear = config.OPT_BEARISH_THRESHOLD
            if total_score >= bull:
                direction = "CALL"
            elif total_score <= bear:
                direction = "PUT"
            else:
                direction = "HOLD"

            return {
                'symbol': ticker_symbol,
                'price': current_price,
                'score': round(total_score, 1),
                'direction': direction,
                'scores': scores,
                'reasons': reasons,
                'rsi': cur_rsi,
                'adx': adx,
                'atr': cur_atr,
                'iv_rank': iv_rank,
            }

        except Exception as e:
            return self._empty_result(ticker_symbol, str(e))

    def _calculate_iv_rank(self, ticker) -> float:
        """
        Calculate IV Rank using real option-chain IV data when available.
        This is more realistic than using stock.info.impliedVolatility,
        because yfinance exposes IV on option contracts, not on the stock itself.
        """
        try:
            symbol = ticker.ticker.replace("US.", "").replace("HK.", "")
            expirations = ticker.options
            if not expirations:
                return 50.0

            today = datetime.now().date()
            valid_exps = [
                e for e in expirations
                if 0 <= (datetime.strptime(e, "%Y-%m-%d").date() - today).days <= 45
            ]
            exp = valid_exps[0] if valid_exps else expirations[0]
            chain = ticker.option_chain(exp)
            contracts = pd.concat([chain.calls, chain.puts], ignore_index=True)

            iv_series = pd.to_numeric(contracts.get('impliedVolatility', pd.Series(dtype=float)), errors='coerce').dropna()
            if iv_series.empty:
                return 50.0

            current_price = float(ticker.history(period="5d").tail(1)['Close'].iloc[-1])
            if 'strike' in contracts.columns:
                atm = contracts.assign(distance=abs(contracts['strike'] - current_price)).sort_values('distance')
                current_iv = float(atm.iloc[0].get('impliedVolatility', iv_series.median()))
            else:
                current_iv = float(iv_series.median())

            iv_min = float(iv_series.min())
            iv_max = float(iv_series.max())
            if iv_max <= iv_min:
                return 50.0

            iv_rank = ((current_iv - iv_min) / (iv_max - iv_min)) * 100.0
            return round(max(0.0, min(100.0, iv_rank)), 1)

        except Exception:
            return 50.0

    def _find_futu_contract_code(self, ticker_symbol: str, option_type: str,
                                expiry_str: str, current_price: float) -> str:
        """Prefer Futu native contract code over Yahoo IDs to avoid broker symbol mismatch."""
        try:
            from futu import OpenQuoteContext, SecurityFirm, RET_OK, OptionType

            symbol = str(ticker_symbol).strip().upper()
            cleaned = symbol.replace('US.', '').replace('HK.', '')
            code_variants = []
            if symbol:
                code_variants.append(symbol)
            if cleaned:
                code_variants.append(cleaned)
            if cleaned and not cleaned.startswith('US.'):
                code_variants.append(f"US.{cleaned}")
            if cleaned and not cleaned.startswith('HK.'):
                code_variants.append(f"HK.{cleaned}")
            seen = set(); code_variants = [c for c in code_variants if not (c in seen or seen.add(c))]

            quote_ctx = OpenQuoteContext(
                host=config.OPEND_HOST,
                port=config.OPEND_PORT,
                security_firm=SecurityFirm.FUTUSECURITIES,
            )
            option_enums = [
                OptionType.CALL if str(option_type).upper() == 'CALL' else OptionType.PUT,
                OptionType.ALL,
            ]

            for code in code_variants:
                for option_enum in option_enums:
                    try:
                        ret, chain = quote_ctx.get_option_chain(
                            code=code,
                            start=expiry_str,
                            end=expiry_str,
                            option_type=option_enum,
                        )
                    except Exception:
                        continue
                    if ret == RET_OK and not chain.empty:
                        match = chain.copy()
                        if 'option_type' in match.columns and 'code' in match.columns:
                            match = match[match['option_type'] == option_enum]
                        if match.empty:
                            continue
                        match['distance'] = abs(match['strike_price'] - current_price)
                        best = match.sort_values('distance').iloc[0]
                        contract = str(best.get('code', '')).strip()
                        quote_ctx.close()
                        if contract:
                            return contract

            try:
                ret, expirations = quote_ctx.get_option_expiration_date(code=code_variants[0])
                if ret == RET_OK and not expirations.empty:
                    for expiry in expirations['strike_time'].dropna().head(5):
                        for code in code_variants:
                            for option_enum in option_enums:
                                try:
                                    ret2, chain2 = quote_ctx.get_option_chain(
                                        code=code,
                                        start=expiry,
                                        end=expiry,
                                        option_type=option_enum,
                                    )
                                except Exception:
                                    continue
                                if ret2 == RET_OK and not chain2.empty:
                                    match = chain2.copy()
                                    if 'option_type' in match.columns and 'code' in match.columns:
                                        match = match[match['option_type'] == option_enum]
                                    if match.empty:
                                        continue
                                    match['distance'] = abs(match['strike_price'] - current_price)
                                    best = match.sort_values('distance').iloc[0]
                                    contract = str(best.get('code', '')).strip()
                                    quote_ctx.close()
                                    if contract:
                                        return contract
            except Exception:
                pass

            quote_ctx.close()
            return ""
        except Exception:
            return ""

    def _empty_result(self, symbol, reason):
        return {
            'symbol': symbol, 'price': 0, 'score': 50,
            'direction': 'HOLD', 'scores': {}, 'reasons': [reason],
            'rsi': 50, 'adx': 0, 'atr': 0, 'iv_rank': 50,
        }

    # ------------------------------------------------------------------
    # 2. Professional Contract Selection (Greeks + Liquidity + IV)
    # ------------------------------------------------------------------
    def pick_best_contract(self, ticker_symbol: str, option_type: str,
                           current_price: float) -> dict:
        """
        Multi-criteria contract selection:
        1. DTE: 14-45 days (optimal ~30)
        2. Delta: 0.35-0.65 (ATM sweet spot)
        3. Liquidity: OI > 100, Volume > 50, Spread < 20%
        4. Cost: Within budget
        5. Score: Rank by distance-to-ATM + liquidity
        """
        symbol = to_yahoo_symbol(ticker_symbol)
        self.last_contract_reject_reason = ""
        ticker = yf.Ticker(symbol)

        try:
            expirations = ticker.options
            if not expirations:
                self.last_contract_reject_reason = "No option expirations available"
                return {}

            today = datetime.now().date()
            min_exp = today + timedelta(days=config.MIN_DTE)
            max_exp = today + timedelta(days=config.MAX_DTE)

            valid_exps = [
                e for e in expirations
                if min_exp <= datetime.strptime(e, '%Y-%m-%d').date() <= max_exp
            ]
            if not valid_exps:
                valid_exps = [expirations[-1]] if expirations else []
            if not valid_exps:
                self.last_contract_reject_reason = "No expirations in target DTE window"
                return {}

            # Score each expiry (prefer closest to OPTIMAL_DTE)
            best_exp = min(valid_exps, key=lambda e: abs(
                (datetime.strptime(e, '%Y-%m-%d').date() - today).days - config.OPTIMAL_DTE
            ))

            chain = ticker.option_chain(best_exp)
            contracts = chain.calls if option_type == "CALL" else chain.puts
            if contracts.empty:
                self.last_contract_reject_reason = f"{option_type} chain is empty for {best_exp}"
                return {}

            contracts = contracts.copy()

            # --- Filter 1: Delta range ---
            if 'lastPrice' in contracts.columns:
                # Approximate Delta from moneyness (proxy when Greeks unavailable)
                contracts['approx_delta'] = contracts.apply(
                    lambda r: self._approx_delta(
                        current_price, r['strike'], best_exp, option_type
                    ), axis=1
                )
                delta_min = config.TARGET_DELTA_MIN
                delta_max = config.TARGET_DELTA_MAX
                delta_filtered = contracts[
                    (contracts['approx_delta'] >= delta_min) &
                    (contracts['approx_delta'] <= delta_max)
                ]
                if not delta_filtered.empty:
                    contracts = delta_filtered

            # --- Filter 2: Liquidity ---
            min_oi = config.MIN_OPEN_INTEREST
            min_vol = config.MIN_VOLUME
            liq_filtered = contracts[
                (contracts['openInterest'] >= min_oi) |
                (contracts['volume'] >= min_vol)
            ]
            if not liq_filtered.empty:
                contracts = liq_filtered

            # --- Filter 3: Bid-Ask Spread ---
            contracts['spread_pct'] = contracts.apply(
                lambda r: (r['ask'] - r['bid']) / r['bid']
                if r['bid'] > 0 else 999, axis=1
            )
            spread_filtered = contracts[
                contracts['spread_pct'] <= config.MAX_BID_ASK_SPREAD_PCT
            ]
            if not spread_filtered.empty:
                contracts = spread_filtered

            # --- Rank: closest to ATM + highest liquidity ---
            contracts['atm_dist'] = abs(contracts['strike'] - current_price)
            contracts['liq_score'] = (
                contracts['openInterest'].fillna(0) * 0.001 +
                contracts['volume'].fillna(0) * 0.01
            )
            contracts['rank'] = contracts['atm_dist'] - contracts['liq_score']
            contracts = contracts.sort_values('rank')

            # --- Pick first within budget ---
            max_premium = config.MAX_PREMIUM_PER_CONTRACT
            for _, row in contracts.iterrows():
                ask = float(row['ask']) if row['ask'] > 0 else 0
                last = float(row['lastPrice']) if row['lastPrice'] > 0 else 0
                price = ask if ask > 0 else last
                total = price * 100
                spread_pct = float(row.get('spread_pct', 0))
                dte = (datetime.strptime(best_exp, '%Y-%m-%d').date() - today).days
                approx_d = float(row.get('approx_delta', 0.5))
                oi = int(row.get('openInterest', 0) or 0)
                vol = int(row.get('volume', 0) or 0)
                liq_base = min(
                    100.0,
                    (oi / max(config.MIN_OPEN_INTEREST, 1)) * 55 +
                    (vol / max(config.MIN_VOLUME, 1)) * 45
                )
                liquidity_score = max(0.0, min(100.0, liq_base - spread_pct * 100 * 0.5))

                if 0 < total <= max_premium and dte >= config.OPT_DTE_MIN and dte <= config.OPT_DTE_MAX:
                    if spread_pct <= config.OPT_MAX_SPREAD_PCT and liquidity_score >= config.OPT_MIN_LIQUIDITY_SCORE:
                        futu_code = self._find_futu_contract_code(
                            ticker_symbol,
                            option_type,
                            best_exp,
                            current_price,
                        )
                        if not futu_code:
                            self.last_contract_reject_reason = (
                                "Futu native contract lookup failed; Yahoo contract IDs are not valid broker codes for live orders"
                            )
                            return {}
                        return {
                            'futu_code': futu_code,
                            'strike': float(row['strike']),
                            'expiry': best_exp,
                            'option_type': option_type,
                            'premium': price,
                            'total_cost': total,
                            'bid': float(row['bid']),
                            'ask': float(row['ask']),
                            'volume': vol,
                            'open_interest': oi,
                            'dte': dte,
                            'approx_delta': round(approx_d, 2),
                            'spread_pct': spread_pct,
                            'liquidity_score': round(liquidity_score, 1),
                            'quality_score': round(max(0, min(100, 85 - abs(approx_d - 0.5) * 70 - spread_pct * 100)), 1),
                        }

            self.last_contract_reject_reason = (
                f"No contract passed cost/DTE/spread/liquidity filters "
                f"(max premium {max_premium}, max spread {config.OPT_MAX_SPREAD_PCT:.0%}, "
                f"min liquidity score {config.OPT_MIN_LIQUIDITY_SCORE})"
            )
            return {}

        except Exception as e:
            self.last_contract_reject_reason = f"Contract selection error: {e}"
            return {}

    def _approx_delta(self, spot: float, strike: float,
                      expiry_str: str, opt_type: str) -> float:
        """
        Approximate Delta using Black-Scholes moneyness.
        ATM ≈ 0.50, ITM → 1.0, OTM → 0.0
        """
        try:
            dte = max((datetime.strptime(expiry_str, '%Y-%m-%d').date() -
                       datetime.now().date()).days, 1)
            t = dte / 365.0
            vol = 0.30  # Assume 30% vol as default
            d1 = (np.log(spot / strike) + (vol ** 2 / 2) * t) / (vol * np.sqrt(t))

            if norm is not None:
                if opt_type == "CALL":
                    return float(norm.cdf(d1))
                else:
                    return float(norm.cdf(d1) - 1)
        except Exception:
            pass

        # Fallback: simple moneyness approximation
        if opt_type == "CALL":
            if strike <= spot * 0.95:
                return 0.70
            elif strike <= spot * 1.05:
                return 0.50
            else:
                return 0.30
        else:
            if strike >= spot * 1.05:
                return -0.70
            elif strike >= spot * 0.95:
                return -0.50
            else:
                return -0.30

    def evaluate_option_trade(self, ticker_symbol: str, option_type: str, current_price: float = None) -> dict:
        """Production-grade options trade gate for daily usage.

        This function combines:
        - underlying directional signal
        - IV rank filter
        - delta / DTE / liquidity quality
        - risk-adjusted execution gate
        """
        symbol = ticker_symbol.replace('US.', '').replace('HK.', '')
        if current_price is None:
            current_price = self.analyze_underlying(ticker_symbol).get('price', 0)

        base = self.analyze_underlying(ticker_symbol)
        if base.get('direction') == 'HOLD' or base.get('score', 0) < config.OPT_MIN_ENTRY_SCORE:
            return {
                'decision': 'HOLD',
                'confidence': 0,
                'quality_score': 0,
                'reason': 'Underlying trend too weak for option entry',
                'underlying_score': base.get('score', 0),
                'iv_rank': base.get('iv_rank', 50),
            }

        direction = str(base.get('direction', 'HOLD')).upper()
        if direction != str(option_type).upper():
            return {
                'decision': 'HOLD',
                'confidence': 0,
                'quality_score': 0,
                'reason': f"Underlying direction {direction} does not match option type {option_type}",
                'underlying_score': base.get('score', 0),
                'iv_rank': base.get('iv_rank', 50),
            }

        iv_rank = float(base.get('iv_rank', 50))
        if iv_rank < config.OPT_MIN_IV_RANK:
            return {
                'decision': 'HOLD',
                'confidence': 0,
                'quality_score': 0,
                'reason': f"IV Rank too low ({iv_rank:.0f}%), skip low-quality cheap-vol setup",
                'underlying_score': base.get('score', 0),
                'iv_rank': iv_rank,
            }

        iv_score = 100 - iv_rank if iv_rank <= config.OPT_MAX_IV_RANK else max(0, 100 - iv_rank)
        trend_score = min(100, float(base.get('score', 0)))

        # Stronger production gate: allow entries only when direction is clear,
        # IV is in a healthy trading zone, and the underlying score is comfortably above the minimum.
        quality = 0.55 * trend_score + 0.30 * iv_score + 0.15 * min(100, max(0, 100 - abs(iv_rank - 20) * 2))
        quality = max(0, min(100, quality))

        if iv_rank > config.OPT_MAX_IV_RANK:
            return {
                'decision': 'HOLD',
                'confidence': 0,
                'quality_score': quality,
                'reason': f"IV Rank too high ({iv_rank:.0f}%), skip expensive volatility",
                'underlying_score': base.get('score', 0),
                'iv_rank': iv_rank,
            }

        if trend_score < config.OPT_MIN_ENTRY_SCORE:
            return {
                'decision': 'HOLD',
                'confidence': round(quality, 1),
                'quality_score': round(quality, 1),
                'reason': 'Trend is only borderline; not enough force for a production option entry',
                'underlying_score': base.get('score', 0),
                'iv_rank': iv_rank,
            }

        decision = 'BUY' if quality >= config.OPT_MIN_CONFIDENCE else 'HOLD'
        return {
            'decision': decision,
            'confidence': round(quality, 1),
            'quality_score': round(quality, 1),
            'reason': 'Qualified option setup: strong trend + healthy IV + valid direction + disciplined risk gate',
            'underlying_score': base.get('score', 0),
            'iv_rank': iv_rank,
            'direction': direction,
        }

    # ------------------------------------------------------------------
    # 3. Print Professional Report
    # ------------------------------------------------------------------
    def print_report(self, result: dict):
        """Pretty-print the full analysis report"""
        sym = result.get('symbol', 'N/A')
        score = result.get('score', 50)
        direction = result.get('direction', 'HOLD')
        iv_rank = result.get('iv_rank', 50)
        scores = result.get('scores', {})

        bar_len = int(score / 5)
        bar = "█" * bar_len + "░" * (20 - bar_len)

        iv_ok = iv_rank <= config.IV_RANK_MAX_FOR_BUY
        iv_emoji = "✅" if iv_ok else "❌"

        print(f"\n{'='*65}")
        print(f"📊 {sym} Options Analysis Report")
        print(f"{'='*65}")
        print(f"  Score:      [{bar}] {score}/100")
        print(f"  Direction:  {direction}")
        print(f"  Price:      ${result.get('price', 0):.2f}")
        print(f"  ATR:        ${result.get('atr', 0):.2f}")
        print(f"  RSI:        {result.get('rsi', 0):.1f}")
        print(f"  ADX:        {result.get('adx', 0):.1f}")
        print(f"  IV Rank:    {iv_rank:.0f}% {iv_emoji} "
              f"({'Cheap vol — BUY' if iv_ok else 'Expensive vol — SKIP'})")

        if scores:
            print(f"\n  Factor Breakdown:")
            for k, v in scores.items():
                fb = "█" * int(v / 10) + "░" * (10 - int(v / 10))
                print(f"    {k:10s} [{fb}] {v:.0f}")

        print(f"\n  Reasons:")
        for r in result.get('reasons', []):
            print(f"    • {r}")
        print(f"{'='*65}")