"""
Institutional Auto Investor — Production Hardened
✅ All 8 bugs fixed:
   #1: Real qty before risk check
   #2: Actual stock code for costs
   #3: Daily reset on date change
   #4: PerformanceTracker fully wired (BUY + SELL with net PnL)
   #5: Optimizer + Monte Carlo in live loop
   #6: 2025-2026 holidays
   #7: Kelly 0.06 (conservative)
   #8: Liquidity + spread filter
"""

import sys
import time
import signal
from datetime import datetime

import config
from futu_market_data import FutuMarketDataFetcher
from futu_trader import FutuStockTrader
from dual_market_scheduler import DualMarketScheduler
from advanced_strategy import AdvancedStrategy
from cost_engine import CostEngine
from risk_manager import RiskManager
from event_guard import EventGuard
from alert_manager import AlertManager
from performance_tracker import PerformanceTracker
from backtest_engine import BacktestEngine
from strategy_optimizer import StrategyOptimizer
from market_regime import MarketRegimeFilter
from monte_carlo import MonteCarloEngine
from utils import setup_logger, safe_float

running = True


def signal_handler(sig, frame):
    global running
    print("\n\n⚠️ Shutdown signal received...")
    running = False


signal.signal(signal.SIGINT, signal_handler)


class AutoInvestor:
    """Institutional-grade 24/7 auto investor with production safeguards"""

    def __init__(self):
        self.logger = setup_logger()
        self.market_data = FutuMarketDataFetcher()
        self.trader = FutuStockTrader()
        self.scheduler = DualMarketScheduler()
        self.strategy = AdvancedStrategy()
        self.alert = AlertManager()
        self.perf = PerformanceTracker()
        self.regime = MarketRegimeFilter()
        self.event_guard = EventGuard()
        # ✅ FIX #4: Wire PerformanceTracker into RiskManager
        self.risk_manager = RiskManager(self.trader, self.alert, self.perf)
        self.optimizer = StrategyOptimizer(self.market_data)
        self.monte_carlo = MonteCarloEngine()

        self.last_trade_time = {}
        self.scan_count = 0
        self.trades_today = 0
        self.entry_strategies = {}
        self.last_optimize_time = 0
        self.last_stress_time = 0

    def start(self):
        print("\n" + "=" * 110)
        print("🏛️  INSTITUTIONAL AUTO INVESTOR — PRODUCTION HARDENED")
        print("   Real-Qty Risk | Real Costs | Daily Reset | Full PnL | Spread Filter")
        print("=" * 110)

        if not self.market_data.connect():
            sys.exit(1)
        if not self.trader.connect():
            sys.exit(1)

        self.regime.quote_ctx = self.market_data.quote_ctx
        mode = '📝 SIM' if config.USE_SIMULATE else '⚠️ REAL'
        print(f"✅ Connected ({mode}) | Kelly {config.KELLY_FRACTION} | "
              f"Max DD {config.MAX_DAILY_LOSS_PCT:.0%}/day, {config.MAX_MONTHLY_DRAWDOWN_PCT:.0%}/mo")
        print(f"📋 {len(config.WATCHLIST)} stocks | "
              f"🔄 Auto-optimize every {config.OPTIMIZE_INTERVAL_HOURS}h\n")

    def stop(self):
        self.perf.print_report()
        self.trader.reconcile_orders()
        self.market_data.close()
        self.trader.close()
        print("\n✅ Shutdown complete")

    def show_portfolio(self):
        """Display portfolio with account-level Value + cost tracking"""
        positions = self.trader.get_positions()
        combined = self.trader.get_all_account_info()

        print(f"\n{'='*110}")
        print(f"📊 PORTFOLIO | Scan #{self.scan_count} | Trades: {self.trades_today} | "
              f"Kill: {'🔴' if self.risk_manager.is_killed else '🟢'} | "
              f"Losses: {self.perf.consecutive_losses}")
        print("=" * 110)

        t = combined.get('total_assets', 0)
        c = combined.get('cash', 0)
        v = combined.get('market_val', 0)
        print(f"🌐 COMBINED: Total ${t:>12,.2f} | Cash ${c:>12,.2f} | Value ${v:>12,.2f}")

        if positions is not None and not positions.empty:
            print("-" * 110)
            print(f"{'Code':<12} {'Sector':<12} {'Strat':<10} {'Qty':>5} "
                  f"{'Cost':>8} {'Price':>8} {'Value':>10} {'P/L$':>9} {'P/L%':>7} {'Fee':>8}")
            print("-" * 110)

            total_pl = 0
            sector_exp = {}

            for _, pos in positions.iterrows():
                code = str(pos.get('code', 'N/A'))
                qty = safe_float(pos.get('qty', 0))
                cost = safe_float(pos.get('cost_price', 0))
                price = safe_float(pos.get('nominal_price', 0))
                val = qty * price
                pl = (price - cost) * qty
                pl_pct = (price - cost) / cost if cost > 0 else 0
                total_pl += pl

                sector = self.risk_manager.get_sector(code)
                strat = self.entry_strategies.get(code, '?')[:8]
                fee = CostEngine.calculate_round_trip_cost(code, price, int(qty))["total"]

                sector_exp[sector] = sector_exp.get(sector, 0) + val

                e = "🟢" if pl >= 0 else "🔴"
                print(f"{e} {code:<10} {sector:<12} {strat:<10} {qty:>5.0f} "
                      f"${cost:>7.2f} ${price:>7.2f} ${val:>9.2f} ${pl:>8.2f} {pl_pct:>+6.1%} ${fee:>7.2f}")

            print("-" * 110)
            print(f"{'💰 TOTAL P/L:':>55} ${total_pl:>9.2f}")

            if sector_exp:
                print(f"\n📊 Sector Exposure:")
                for sec, val in sorted(sector_exp.items(), key=lambda x: -x[1]):
                    print(f"   • {sec:<15} ${val:>10,.2f}")
        else:
            print("📭 No open positions")
        print("=" * 110)

    def can_trade_stock(self, stock_code: str) -> bool:
        if stock_code not in self.last_trade_time:
            return True
        return (time.time() - self.last_trade_time[stock_code]) >= config.TRADE_COOLDOWN_SEC

    def scan_and_trade(self, watchlist: list):
        """Analyze and trade with 3-layer defense + spread filter"""

        # Event Guard filter (no silent pass)
        safe_stocks, blocked = self.event_guard.filter_watchlist(watchlist)
        for stock, reason in blocked:
            self.logger.info(f"{reason} — {stock}")

        # After-hours liquidity block
        if config.AVOID_AFTERHOURS_TRADING and self.scheduler.is_afterhours():
            self.logger.info("🌙 After-hours: blocking new entries (thin liquidity)")
            safe_stocks = []

        opportunities = []

        for stock in safe_stocks:
            if not running:
                break
            try:
                df = self.market_data.get_historical_kline(
                    stock, num_days=config.KLINE_LOOKBACK
                )
                if df.empty or len(df) < 60:
                    continue

                # ✅ FIX #4/8: Fetch real bid/ask for spread check
                bid, ask = self.market_data.get_bid_ask(stock)

                # ✅ Pass stock + bid/ask for full liquidity gate
                result = self.strategy.analyze(df, stock=stock, bid=bid, ask=ask)
                result['stock'] = stock

                liq_icon = "✅" if result.get('liquidity_pass', True) else "🚫"
                spread_str = f"S:{result.get('spread_pct', 0):.2%}" if result.get('spread_pct', 0) > 0 else ""

                self.logger.info(
                    f"📊 {stock:12s} | ${result['price']:>8.2f} | "
                    f"Score {result['score']:>5.1f} | "
                    f"M:{result['momentum_score']:>4.0f} "
                    f"C:{result['contrarian_score']:>4.0f} "
                    f"B:{result['breakout_score']:>4.0f} | "
                    f"{result['signal'].value:25s} | "
                    f"Conf:{result['confidence']:>3d}% | Liq:{liq_icon} {spread_str}"
                )

                if result['action'] == 'BUY' and result['entry_ready']:
                    opportunities.append(result)

            except Exception as e:
                self.logger.error(f"Error analyzing {stock}: {e}")
            time.sleep(config.ANALYSIS_DELAY_SEC)

        opportunities.sort(key=lambda x: x['score'], reverse=True)

        top = opportunities[:config.SHOW_TOP_OPPORTUNITIES]
        if top:
            print(f"\n🏆 TOP {len(top)} OPPORTUNITIES:")
            for i, o in enumerate(top, 1):
                print(f"  {i}. {o['stock']:<12} | {o['strategy']:<12} | "
                      f"Score {o['score']:>5.1f} | Conf {o['confidence']:>3d}% | "
                      f"Spread {o.get('spread_pct', 0):.2%}")

        positions = self.trader.get_positions()
        held = set(positions['code'].values) if (positions is not None and not positions.empty) else set()

        for opp in opportunities:
            stock = opp['stock']
            if stock in held or not self.can_trade_stock(stock):
                continue

            market = 'US' if stock.startswith('US.') else 'HK'
            if not self.regime.should_trade(market):
                continue

            account = self.trader.get_account_info(market)
            if not account:
                continue

            # ✅ FIX #1: Calculate REAL qty FIRST
            cash = safe_float(account.get('cash', 0))
            qty = self.risk_manager.calculate_position_size(
                stock, opp['price'], opp['atr'], cash  # ✅ FIX #2: Real stock code
            )

            # Apply regime scaling
            if config.REGIME_SCALE_POSITIONS:
                qty = int(qty * self.regime.get_position_scale(market))

            if qty <= 0:
                continue

            # ✅ FIX #1: Pass REAL qty (not qty=1) to risk check
            if not self.risk_manager.can_open_new_position(stock, opp['price'], qty, account):
                continue

            # Execute order (Order State Machine + retry)
            result = self.trader.place_buy_order(stock, qty, opp['price'])
            if result.get('success'):
                self.last_trade_time[stock] = time.time()
                self.trades_today += 1
                self.risk_manager.register_trade()
                self.entry_strategies[stock] = opp['strategy']
                self.risk_manager.position_strategies[stock] = opp['strategy']

                # ✅ FIX #4: Record BUY (SELL recording happens in risk_manager)
                self.perf.record_trade(stock, 'BUY', opp['price'], qty, 0, opp['strategy'])

                if self.alert:
                    self.alert.alert_trade(stock, 'BUY', qty, opp['price'], opp['strategy'])

    def maybe_optimize(self):
        """✅ FIX #5: Auto-optimize during downtime"""
        if not config.AUTO_OPTIMIZE_ENABLED:
            return
        hours = (time.time() - self.last_optimize_time) / 3600
        if hours < config.OPTIMIZE_INTERVAL_HOURS:
            return
        if self.scheduler.get_active_markets():
            return
        print("\n🧠 Running auto-optimizer...")
        try:
            self.optimizer.optimize()
            # Reload strategy params after optimization
            self.strategy.reload_params()
        except Exception as e:
            self.logger.error(f"Optimizer error: {e}")
        self.last_optimize_time = time.time()

    def maybe_stress_test(self):
        """✅ FIX #5: Monte Carlo stress test during downtime"""
        hours = (time.time() - self.last_stress_time) / 3600
        if hours < config.STRESS_TEST_INTERVAL_HOURS:
            return
        if self.scheduler.get_active_markets():
            return

        print("\n🎲 Running Monte Carlo stress test...")
        try:
            engine = BacktestEngine()
            data = {}
            for stock in config.WATCHLIST[:10]:
                df = self.market_data.get_historical_kline(stock, num_days=180)
                if not df.empty:
                    data[stock] = df
                time.sleep(0.5)

            if data:
                bt_result = engine.run(data)
                if bt_result.equity_curve:
                    mc_result = self.monte_carlo.run_from_equity_curve(bt_result.equity_curve)
                    self.monte_carlo.print_report(mc_result)

                    if mc_result.worst_5pct_dd > 0.20:
                        msg = f"Worst-case 5% DD = {mc_result.worst_5pct_dd:.1%}"
                        if self.alert:
                            self.alert.alert(msg, "WARNING")
        except Exception as e:
            self.logger.error(f"Stress test error: {e}")

        self.last_stress_time = time.time()

    def run_backtest(self):
        """Manual backtest trigger"""
        print("\n🧪 Running historical backtest...")
        engine = BacktestEngine()
        data = {}

        for stock in config.WATCHLIST:
            print(f"  Fetching {stock}...")
            df = self.market_data.get_historical_kline(
                stock, num_days=config.BACKTEST_LOOKBACK_DAYS
            )
            if not df.empty:
                data[stock] = df
            time.sleep(0.5)

        if data:
            result = engine.run(data)
            engine.print_report(result, "FULL HISTORICAL BACKTEST")

            print("\n🔄 Walk-Forward Validation...")
            wf_results = engine.walk_forward(data)
            if wf_results:
                avg_return = sum(r.total_return_pct for r in wf_results) / len(wf_results)
                avg_sharpe = sum(r.sharpe_ratio for r in wf_results) / len(wf_results)
                avg_dd = sum(r.max_drawdown_pct for r in wf_results) / len(wf_results)
                print(f"  • Avg Return:   {avg_return:+.1%}")
                print(f"  • Avg Sharpe:   {avg_sharpe:.2f}")
                print(f"  • Avg Drawdown: {avg_dd:.1%}")

    def run_24_7(self):
        """Main 24/7 loop with all defenses"""
        global running
        self.start()
        self.show_portfolio()

        try:
            while running:
                # ✅ FIX #3: Detect new day and reset counters
                if self.scheduler.check_date_reset():
                    self.risk_manager.reset_daily()
                    self.trades_today = 0
                    if self.alert:
                        self.alert.alert("New trading day started", "INFO")

                self.scan_count += 1
                print(f"\n{'='*110}")
                print(f"🕐 SCAN #{self.scan_count} | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
                print("=" * 110)
                print(self.scheduler.get_session_summary())

                # Layer 1: Market regime check
                self.regime.check_regimes()
                print(self.regime.get_status())

                # Layer 2: Event guard (no silent pass)
                self.event_guard.refresh_earnings_calendar()
                print(self.event_guard.get_status())

                # Position risk scan
                self.risk_manager.check_all_positions(self.market_data)

                combined = self.trader.get_all_account_info()
                self.perf.update_equity(combined.get('total_assets', 0))
                self.risk_manager.check_monthly_breaker(combined.get('total_assets', 0))

                # Daily kill switch
                account = self.trader.get_account_info('US') or self.trader.get_account_info('HK')
                if account and self.risk_manager.check_daily_kill_switch(account):
                    print("🔴 Kill switch engaged. Pausing...")
                    time.sleep(config.SCAN_INTERVAL_CLOSED)
                    continue

                # ✅ FIX #5: Optimizer + Monte Carlo during downtime
                self.maybe_optimize()
                self.maybe_stress_test()

                watchlist = self.scheduler.get_active_watchlist()
                if not watchlist:
                    print("⏸️ No active markets. Sleeping...")
                    time.sleep(config.SCAN_INTERVAL_CLOSED)
                    continue

                print(f"\n🔍 Scanning {len(watchlist)} stocks...\n")
                self.scan_and_trade(watchlist)

                if config.SHOW_PORTFOLIO_EVERY_SCAN:
                    self.show_portfolio()

                interval = self.scheduler.get_scan_interval()
                print(f"\n⏳ Next scan in {interval}s\n")
                for _ in range(interval):
                    if not running:
                        break
                    time.sleep(1)

        except KeyboardInterrupt:
            pass
        finally:
            self.show_portfolio()
            print(f"\n📊 Total executions today: {self.trades_today}")
            self.stop()


def main():
    print("\n" + "=" * 110)
    print("🏛️  INSTITUTIONAL AUTO INVESTOR — PRODUCTION HARDENED")
    print("=" * 110)
    print("\n1. 🤖 Start 24/7 Auto Trading (US + HK)")
    print("2. 💼 Show Portfolio")
    print("3. 🔍 Analyze Single Stock")
    print("4. 🧪 Backtest + Walk-Forward")
    print("5. 📈 Performance Report")
    print("6. 🎲 Monte Carlo Stress Test")
    print("7. 🧠 Manual Optimize")
    print("0. 🚪 Exit")
    print("=" * 110)

    choice = input("\nSelect (0-7): ").strip()

    if choice == "1":
        AutoInvestor().run_24_7()
    elif choice == "2":
        inv = AutoInvestor()
        inv.start()
        inv.show_portfolio()
        inv.stop()
    elif choice == "3":
        stock = input("Enter stock (US.AAPL or HK.00700): ").strip().upper()
        if stock:
            inv = AutoInvestor()
            inv.start()
            df = inv.market_data.get_historical_kline(stock)
            if not df.empty:
                bid, ask = inv.market_data.get_bid_ask(stock)
                r = inv.strategy.analyze(df, stock=stock, bid=bid, ask=ask)
                print(f"\n📊 {stock}")
                print(f"   Score: {r['score']}/100 | Strategy: {r['strategy']}")
                print(f"   Signal: {r['signal'].value}")
                print(f"   Confidence: {r['confidence']}%")
                print(f"   RSI: {r['rsi']:.1f} | ADX: {r['adx']:.1f}")
                print(f"   Liquidity: {'✅' if r.get('liquidity_pass') else '🚫'} — {r.get('liquidity_reason', '')}")
                print(f"   Spread: {r.get('spread_pct', 0):.2%}")
            inv.stop()
    elif choice == "4":
        inv = AutoInvestor()
        inv.start()
        inv.run_backtest()
        inv.stop()
    elif choice == "5":
        inv = AutoInvestor()
        inv.perf.print_report()
    elif choice == "6":
        inv = AutoInvestor()
        inv.start()
        inv.maybe_stress_test()
        inv.stop()
    elif choice == "7":
        inv = AutoInvestor()
        inv.start()
        inv.optimizer.optimize()
        inv.stop()
    elif choice == "0":
        print("👋 Goodbye!")
    else:
        print("❌ Invalid choice")


if __name__ == "__main__":
    main()