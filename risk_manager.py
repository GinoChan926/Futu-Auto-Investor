"""
Institutional Risk Manager — Production Hardened
✅ Constructor fixed: accepts perf_tracker
✅ Real stock code for cost calculation
✅ Multi-layer circuit breakers (symbol/strategy/portfolio/global)
✅ Cross-market unified capital view
✅ SELL net PnL tracking via CostEngine
✅ Daily reset properly implemented
"""

import config
from cost_engine import CostEngine
from utils import safe_float


class RiskManager:
    """Production-grade risk control with multi-layer breakers"""

    def __init__(self, trader, alert_manager=None, perf_tracker=None):
        """
        ✅ FIX: Constructor now accepts all 3 parameters from auto_investor.py
        Args:
            trader: FutuStockTrader instance
            alert_manager: AlertManager instance (optional)
            perf_tracker: PerformanceTracker instance (optional)
        """
        self.trader = trader
        self.alert = alert_manager
        self.perf = perf_tracker  # ✅ FIX: properly assigned from parameter

        self.trailing_highs = {}
        self.position_strategies = {}
        self.daily_start_equity = None
        self.daily_trade_count = 0
        self.is_killed = False

        # Multi-layer breaker state
        self.symbol_losses = {}       # {stock: consecutive_losses}
        self.strategy_losses = {}     # {strategy: consecutive_losses}
        self.monthly_peak_equity = None
        self.breaker_state = {
            'symbol': set(),          # Blocked symbols
            'strategy': set(),        # Blocked strategies
            'portfolio': False,       # Daily halt
            'global': False,          # Monthly halt
        }

    def reset_daily(self):
        """Reset all daily counters (called on date change)"""
        self.daily_trade_count = 0
        self.daily_start_equity = None
        self.breaker_state['portfolio'] = False
        self.is_killed = False
        print("  🔄 Daily counters reset")

    def get_sector(self, stock_code: str) -> str:
        return config.SECTOR_MAP.get(stock_code, "UNKNOWN")

    def calculate_trading_cost(self, stock: str, price: float,
                               qty: int, action: str) -> float:
        """Use unified CostEngine with actual stock code"""
        costs = CostEngine.calculate_round_trip_cost(stock, price, qty)
        return costs["buy"] if action == "BUY" else costs["sell"]

    def calculate_position_size(self, stock_code: str, price: float,
                                atr: float, cash: float) -> int:
        """
        Kelly + ATR position sizing using ACTUAL stock code for cost.
        """
        if price <= 0 or atr <= 0 or cash <= 0:
            return 0

        stop_distance = atr * config.ATR_STOP_MULTIPLIER
        cost_per_share = CostEngine.get_min_profit_threshold(stock_code, price, 1)
        effective_risk = stop_distance + cost_per_share

        max_risk = cash * config.KELLY_FRACTION * config.MAX_POSITION_PCT
        shares = int(max_risk / effective_risk) if effective_risk > 0 else 0
        return min(max(shares, 0), config.MAX_POSITION_SIZE)

    # === MULTI-LAYER CIRCUIT BREAKERS ===

    def check_symbol_breaker(self, stock: str) -> bool:
        """Block symbol after N consecutive losses"""
        if stock in self.breaker_state['symbol']:
            return True
        if self.symbol_losses.get(stock, 0) >= config.SYMBOL_BREAKER_LOSSES:
            self.breaker_state['symbol'].add(stock)
            msg = f"Symbol breaker: {stock} blocked ({config.SYMBOL_BREAKER_LOSSES} losses)"
            print(f"  🔴 {msg}")
            if self.alert:
                self.alert.alert_circuit_breaker("SYMBOL", msg)
            return True
        return False

    def check_strategy_breaker(self, strategy: str) -> bool:
        """Block strategy after N consecutive losses"""
        if strategy in self.breaker_state['strategy']:
            return True
        if self.strategy_losses.get(strategy, 0) >= config.STRATEGY_BREAKER_LOSSES:
            self.breaker_state['strategy'].add(strategy)
            msg = f"Strategy breaker: {strategy} blocked ({config.STRATEGY_BREAKER_LOSSES} losses)"
            print(f"  🔴 {msg}")
            if self.alert:
                self.alert.alert_circuit_breaker("STRATEGY", msg)
            return True
        return False

    def check_daily_kill_switch(self, account_info: dict) -> bool:
        """Daily loss limit + trade count limit"""
        if self.breaker_state['portfolio'] or self.breaker_state['global']:
            return True

        if self.daily_start_equity is None:
            total = safe_float(account_info.get('total_assets', 0))
            if total > 0:
                self.daily_start_equity = total
            return False

        equity = safe_float(account_info.get('total_assets', 0))
        if equity <= 0 or self.daily_start_equity <= 0:
            return False

        drawdown = (self.daily_start_equity - equity) / self.daily_start_equity

        if drawdown >= config.MAX_DAILY_LOSS_PCT:
            self.breaker_state['portfolio'] = True
            self.is_killed = True
            msg = f"Daily loss {drawdown:.1%} >= {config.MAX_DAILY_LOSS_PCT:.0%}"
            print(f"\n🚨 KILL SWITCH: {msg}")
            if self.alert:
                self.alert.alert_circuit_breaker("PORTFOLIO", msg)
            return True

        if self.daily_trade_count >= config.MAX_DAILY_TRADES:
            self.breaker_state['portfolio'] = True
            self.is_killed = True
            msg = f"Trade limit {self.daily_trade_count}/{config.MAX_DAILY_TRADES}"
            print(f"\n⚠️ {msg}")
            if self.alert:
                self.alert.alert_circuit_breaker("PORTFOLIO", msg)
            return True

        return False

    def check_monthly_breaker(self, total_equity: float) -> bool:
        """Monthly drawdown limit"""
        if self.breaker_state['global']:
            return True
        if self.monthly_peak_equity is None:
            self.monthly_peak_equity = total_equity
            return False
        if total_equity > self.monthly_peak_equity:
            self.monthly_peak_equity = total_equity
        dd = (self.monthly_peak_equity - total_equity) / self.monthly_peak_equity
        if dd >= config.MAX_MONTHLY_DRAWDOWN_PCT:
            self.breaker_state['global'] = True
            self.is_killed = True
            msg = f"Monthly DD {dd:.1%} >= {config.MAX_MONTHLY_DRAWDOWN_PCT:.0%}"
            print(f"\n💀 GLOBAL HALT: {msg}")
            if self.alert:
                self.alert.alert_circuit_breaker("GLOBAL", msg)
            return True
        return False

    def record_trade_result(self, stock: str, strategy: str, pnl: float):
        """Update consecutive loss counters"""
        if pnl < 0:
            self.symbol_losses[stock] = self.symbol_losses.get(stock, 0) + 1
            self.strategy_losses[strategy] = self.strategy_losses.get(strategy, 0) + 1
        else:
            self.symbol_losses[stock] = 0
            self.strategy_losses[strategy] = 0
            self.breaker_state['symbol'].discard(stock)
            self.breaker_state['strategy'].discard(strategy)

    def check_sector_limits(self, stock_code: str, price: float,
                            qty: int, positions) -> bool:
        """Check sector concentration limits using unified capital"""
        sector = self.get_sector(stock_code)
        if sector == "UNKNOWN":
            return True

        sector_count = 0
        sector_value = 0.0

        if positions is not None and not positions.empty:
            for _, pos in positions.iterrows():
                code = str(pos.get('code', ''))
                if code == stock_code:
                    continue
                if self.get_sector(code) == sector:
                    sector_count += 1
                    sector_value += safe_float(pos.get('qty', 0)) * safe_float(pos.get('nominal_price', 0))

        if sector_count >= config.MAX_POSITIONS_PER_SECTOR:
            print(f"  ⛔ SECTOR LIMIT: {sector} has {sector_count} positions (max {config.MAX_POSITIONS_PER_SECTOR})")
            return False

        account = self.trader.get_all_account_info()
        total = account.get('total_assets', 0)
        if total > 0 and (sector_value + price * qty) / total > config.MAX_SECTOR_EXPOSURE_PCT:
            print(f"  ⛔ SECTOR EXPOSURE: {sector} would exceed {config.MAX_SECTOR_EXPOSURE_PCT:.0%}")
            return False

        return True

    def can_open_new_position(self, stock_code: str, price: float,
                              qty: int, account_info: dict) -> bool:
        """
        Full pre-trade risk check.
        ✅ Receives ACTUAL qty (not qty=1).
        """
        if self.is_killed:
            return False
        if price <= 0 or qty <= 0:
            return False

        # Multi-layer breakers
        strategy = self.position_strategies.get(stock_code, 'UNKNOWN')
        if self.check_symbol_breaker(stock_code):
            return False
        if self.check_strategy_breaker(strategy):
            return False
        if self.check_daily_kill_switch(account_info):
            return False

        # Unified capital view
        combined = self.trader.get_all_account_info()
        total_capital = combined.get('total_assets', 0)
        if total_capital <= 0:
            return False

        target_value = price * qty
        if target_value / total_capital > config.MAX_POSITION_PCT:
            print(f"  ⛔ Position too large: ${target_value:,.0f} = {target_value/total_capital:.1%} > {config.MAX_POSITION_PCT:.0%}")
            return False

        positions = self.trader.get_positions()
        if positions is not None and not positions.empty:
            if len(positions) >= config.MAX_CONCURRENT_POSITIONS:
                return False
            if not self.check_sector_limits(stock_code, price, qty, positions):
                return False

            current_exposure = sum(
                safe_float(p.get('qty', 0)) * safe_float(p.get('nominal_price', 0))
                for _, p in positions.iterrows()
                if str(p.get('code', '')) != stock_code
            )
            if (current_exposure + target_value) / total_capital > config.MAX_TOTAL_EXPOSURE:
                print(f"  ⛔ Total exposure would exceed {config.MAX_TOTAL_EXPOSURE:.0%}")
                return False

        return True

    def register_trade(self):
        self.daily_trade_count += 1

    def check_all_positions(self, market_fetcher):
        """Scan all positions for risk exits with net PnL tracking"""
        positions = self.trader.get_positions()
        if positions is None or positions.empty:
            return

        for _, pos in positions.iterrows():
            code = str(pos.get('code', ''))
            qty = int(safe_float(pos.get('qty', 0)))
            cost = safe_float(pos.get('cost_price', 0))
            current = safe_float(pos.get('nominal_price', 0))

            if qty <= 0 or cost <= 0:
                continue

            pl_pct = (current - cost) / cost
            strategy = self.position_strategies.get(code, 'MOMENTUM')

            if strategy == 'CONTRARIAN':
                tp, sl = config.CONTRARIAN_TAKE_PROFIT, config.CONTRARIAN_STOP_LOSS
            else:
                tp, sl = config.STOCK_TAKE_PROFIT, config.STOCK_STOP_LOSS

            # --- Take Profit ---
            if pl_pct >= tp:
                print(f"  🎉 {code}: +{pl_pct:.1%} → TP ({strategy})")
                self.trader.place_sell_order(code, qty, current)
                self.record_trade_result(code, strategy, pl_pct * cost * qty)
                self.trailing_highs.pop(code, None)
                self.position_strategies.pop(code, None)
                self.register_trade()
                # ✅ Record SELL with real net PnL (after costs)
                if self.perf:
                    net = CostEngine.net_pnl(code, cost, current, qty)
                    self.perf.record_trade(code, 'SELL', current, qty, net, strategy)
                if self.alert:
                    self.alert.alert_trade(code, 'SELL(TP)', qty, current, strategy)
                continue

            # --- Stop Loss ---
            if pl_pct <= -sl:
                print(f"  🚨 {code}: {pl_pct:.1%} → SL ({strategy})")
                self.trader.place_sell_order(code, qty, current)
                self.record_trade_result(code, strategy, pl_pct * cost * qty)
                self.trailing_highs.pop(code, None)
                self.position_strategies.pop(code, None)
                self.register_trade()
                # ✅ Record SELL with real net PnL
                if self.perf:
                    net = CostEngine.net_pnl(code, cost, current, qty)
                    self.perf.record_trade(code, 'SELL', current, qty, net, strategy)
                if self.alert:
                    self.alert.alert_stop_loss(code, pl_pct, strategy)
                continue

            # --- Trailing Stop ---
            if pl_pct >= config.TRAILING_STOP_ACTIVATION:
                if code not in self.trailing_highs:
                    self.trailing_highs[code] = current
                else:
                    self.trailing_highs[code] = max(self.trailing_highs[code], current)

                peak = self.trailing_highs[code]
                drawdown = (peak - current) / peak if peak > 0 else 0

                if drawdown >= config.TRAILING_STOP_DISTANCE:
                    print(f"  📉 {code}: Trail stop ({strategy})")
                    self.trader.place_sell_order(code, qty, current)
                    self.record_trade_result(code, strategy, pl_pct * cost * qty)
                    self.trailing_highs.pop(code, None)
                    self.position_strategies.pop(code, None)
                    self.register_trade()
                    # ✅ Record SELL with real net PnL
                    if self.perf:
                        net = CostEngine.net_pnl(code, cost, current, qty)
                        self.perf.record_trade(code, 'SELL', current, qty, net, strategy)
                    if self.alert:
                        self.alert.alert_trade(code, 'SELL(TRAIL)', qty, current, strategy)