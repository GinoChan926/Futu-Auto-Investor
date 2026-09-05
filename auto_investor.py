"""
🏛️ Institutional Auto Investor — Complete 24/7 Edition
✅ Fully Integrated Layers 1, 2, 3 Defense (Regime, Event Blackout, Monte Carlo)
✅ Order State Machine + Unified Cost Engine
✅ 24/7 Background Auto-Trading + Real-Time Manual Override Shell (Mode 1)
✅ Full Menu Modes 1 to 7 Restored
"""

import sys
import time
import signal
import threading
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
console_lock = threading.Lock()  # Prevents overlapping print statements in console


def signal_handler(sig, frame):
    global running
    print("\n\n⚠️ Shutdown signal received... Exiting terminal console.")
    running = False


signal.signal(signal.SIGINT, signal_handler)


class AutoInvestor:
    """Institutional-grade 24/7 self-optimizing auto investor with manual override console"""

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
        self.risk_manager = RiskManager(self.trader, self.alert, self.perf)
        self.optimizer = StrategyOptimizer(self.market_data)
        self.monte_carlo = MonteCarloEngine()
        self.entry_strategies_file = "position_strategies.json"
        self.entry_strategies = self._load_saved_strategies()
        self.risk_manager.position_strategies = self.entry_strategies

        self.last_trade_time = {}
        self.scan_count = 0
        self.trades_today = 0
        self.entry_strategies = {}
        self.last_optimize_time = 0
        self.last_stress_time = 0

    def start(self):
        print("\n" + "=" * 110)
        print("🏛️  INSTITUTIONAL AUTO INVESTOR — 24/7 CONCURRENT TRADING STATION")
        print("   Auto Scan (Background) + Interactive Manual Console (Foreground)")
        print("=" * 110)

        if not self.market_data.connect():
            sys.exit(1)
        if not self.trader.connect():
            sys.exit(1)

        self.regime.quote_ctx = self.market_data.quote_ctx
        mode = '📝 SIM' if config.USE_SIMULATE else '⚠️ REAL'
        print(f"✅ Connected ({mode}) | 💸 Costs ON | 🛡️ 3-Layer Defense ACTIVE")
        print(f"📋 Watchlist: {len(config.WATCHLIST)} stocks")
        print("💡 CONSOLE ACTIVE: Type 'help' to see manual trading commands at any time.")
        print("-" * 110 + "\n")

    def stop(self):
        self.perf.print_report()
        self.trader.reconcile_orders()
        self.market_data.close()
        self.trader.close()
        print("\n✅ Shutdown complete")

    def show_portfolio(self):
        """Display portfolio with account-level Value"""
        positions = self.trader.get_positions()
        combined = self.trader.get_all_account_info()

        with console_lock:
            print(f"\n{'='*110}")
            print(f"📊 PORTFOLIO | Scan #{self.scan_count} | Trades: {self.trades_today} | "
                  f"Kill: {'🔴' if self.risk_manager.is_killed else '🟢'} | "
                  f"Consec Loss: {self.perf.consecutive_losses}")
            print("=" * 110)

            t = combined.get('total_assets', 0)
            c = combined.get('cash', 0)
            v = combined.get('market_val', 0)
            print(f"🌐 COMBINED: Total ${t:>12,.2f} | Cash ${c:>12,.2f} | Value ${v:>12,.2f}")

            if positions is not None and not positions.empty:
                print("-" * 110)
                print(f"{'Code':<12} {'Sector':<12} {'Strat':<10} {'Qty':>5} "
                      f"{'Cost':>8} {'Price':>8} {'Value':>10} {'P/L $':>9} {'P/L %':>7} {'Est. Fee':>8}")
                print("-" * 110)

                total_pl = 0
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
                    strat = self.entry_strategies.get(code, 'UNKNOWN')[:8]
                    fee = CostEngine.calculate_round_trip_cost(code, price, int(qty))["total"]

                    emoji = "🟢" if pl >= 0 else "🔴"
                    print(f"{emoji} {code:<10} {sector:<12} {strat:<10} {qty:>5.0f} "
                          f"${cost:>7.2f} ${price:>7.2f} ${val:>9.2f} ${pl:>8.2f} {pl_pct:>+6.1%} ${fee:>7.2f}")

                print("-" * 110)
                print(f"{'💰 TOTAL UNREALIZED P/L:':>55} ${total_pl:>9.2f}")
            else:
                print("📭 No open positions")
            print("=" * 110)

    def _load_saved_strategies(self) -> dict:
        """從硬碟讀取持倉策略，防止重啟後失憶"""
        import json, os
        if os.path.exists(self.entry_strategies_file):
            try:
                with open(self.entry_strategies_file, 'r') as f:
                    return json.load(f)
            except Exception:
                pass
        # 如果係首次運行，將你現有的 4 隻舊車股預設還原為 CONTRARIAN
        return {
            "HK.01211": "CONTRARIAN",
            "HK.00175": "CONTRARIAN",
            "HK.02333": "CONTRARIAN",
            "HK.02015": "CONTRARIAN",
        }

    def _save_strategies(self):
        """將最新持倉策略持久化儲存到硬碟"""
        import json
        try:
            with open(self.entry_strategies_file, 'w') as f:
                json.dump(self.entry_strategies, f, indent=2)
        except Exception:
            pass

    def can_trade_stock(self, stock_code: str) -> bool:
        if stock_code not in self.last_trade_time:
            return True
        return (time.time() - self.last_trade_time[stock_code]) >= config.TRADE_COOLDOWN_SEC

    def scan_and_trade(self, watchlist: list):
        """Analyze stocks and execute risk-validated trades"""
        safe_stocks, blocked = self.event_guard.filter_watchlist(watchlist)

        # After-hours liquidity check
        if config.AVOID_AFTERHOURS_TRADING and self.scheduler.is_afterhours():
            safe_stocks = []

        opportunities = []
        for stock in safe_stocks:
            if not running:
                break
            try:
                df = self.market_data.get_historical_kline(stock, num_days=config.KLINE_LOOKBACK)
                if df.empty or len(df) < 60:
                    continue

                # Fetch real-time bid/ask from snapshot for spread check
                bid, ask = self.market_data.get_bid_ask(stock)
                result = self.strategy.analyze(df, stock=stock, bid=bid, ask=ask)
                result['stock'] = stock

                liq_status = "✅" if result.get('liquidity_pass', True) else "🚫"
                self.logger.info(
                    f"📊 {stock:12s} | ${result['price']:>8.2f} | "
                    f"Score {result['score']:>5.1f} | "
                    f"M:{result['momentum_score']:>4.0f} "
                    f"C:{result['contrarian_score']:>4.0f} "
                    f"B:{result['breakout_score']:>4.0f} | "
                    f"{result['signal'].value:25s} | "
                    f"Conf:{result['confidence']:>3d}% | Liq:{liq_status}"
                )

                if result['action'] == 'BUY' and result['entry_ready']:
                    opportunities.append(result)

            except Exception as e:
                self.logger.error(f"Error analyzing {stock}: {e}")
            time.sleep(config.ANALYSIS_DELAY_SEC)

        opportunities.sort(key=lambda x: x['score'], reverse=True)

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

            cash = safe_float(account.get('cash', 0))
            qty = self.risk_manager.calculate_position_size(stock, opp['price'], opp['atr'], cash)

            if config.REGIME_SCALE_POSITIONS:
                qty = int(qty * self.regime.get_position_scale(market))

            if qty <= 0:
                continue

            if not self.risk_manager.can_open_new_position(stock, opp['price'], qty, account):
                continue

            # Execute Order
            result = self.trader.place_buy_order(stock, qty, opp['price'])
            if result.get('success'):
                self.last_trade_time[stock] = time.time()
                self.trades_today += 1
                self.risk_manager.register_trade()
                self.entry_strategies[stock] = opp['strategy']
                self.risk_manager.position_strategies[stock] = opp['strategy']
                self._save_strategies()
                self.perf.record_trade(stock, 'BUY', opp['price'], qty, 0, opp['strategy'])

                if self.alert:
                    self.alert.alert_trade(stock, 'BUY', qty, opp['price'], opp['strategy'])

    def maybe_optimize(self):
        if not config.AUTO_OPTIMIZE_ENABLED:
            return
        hours = (time.time() - self.last_optimize_time) / 3600
        if hours < config.OPTIMIZE_INTERVAL_HOURS:
            return
        if self.scheduler.get_active_markets():
            return
        with console_lock:
            print("\n🧠 Auto-optimizing parameters...")
            self.optimizer.optimize()
            self.strategy.reload_params()
        self.last_optimize_time = time.time()

    def maybe_stress_test(self):
        hours = (time.time() - self.last_stress_time) / 3600
        if hours < config.STRESS_TEST_INTERVAL_HOURS:
            return
        if self.scheduler.get_active_markets():
            return

        with console_lock:
            self.run_manual_stress_test()
        self.last_stress_time = time.time()

    def run_manual_stress_test(self):
        """🎲 Monte Carlo stress test on current portfolios"""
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
                else:
                    print("❌ Backtest generated no trades. Cannot run Monte Carlo.")
            else:
                print("❌ Failed to fetch historical data for stress testing.")
        except Exception as e:
            self.logger.error(f"Stress test error: {e}")

    # ==================================================================
    # 24/7 BACKGROUND AUTO TRADING LOOP (THREAD 1)
    # ==================================================================
    def _background_auto_loop(self):
        """Background scanning task"""
        global running
        while running:
            # Daily date boundary reset
            if self.scheduler.check_date_reset():
                self.risk_manager.reset_daily()
                self.trades_today = 0
                if self.alert:
                    self.alert.alert("New trading day started", "INFO")

            self.scan_count += 1
            with console_lock:
                print(f"\n{'='*110}")
                print(f"🕐 BACKGROUND SCAN #{self.scan_count} | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
                print("=" * 110)
                print(self.scheduler.get_session_summary())

                self.regime.check_regimes()
                print(self.regime.get_status())
                self.event_guard.refresh_earnings_calendar()
                print(self.event_guard.get_status())

            # Real-time position trailing risk scanner
            self.risk_manager.check_all_positions(self.market_data)

            combined = self.trader.get_all_account_info()
            self.perf.update_equity(combined.get('total_assets', 0))
            self.risk_manager.check_monthly_breaker(combined.get('total_assets', 0))

            account = self.trader.get_account_info('US') or self.trader.get_account_info('HK')
            if account and self.risk_manager.check_daily_kill_switch(account):
                time.sleep(config.SCAN_INTERVAL_CLOSED)
                continue

            self.maybe_optimize()
            self.maybe_stress_test()

            watchlist = self.scheduler.get_active_watchlist()
            if not watchlist:
                time.sleep(config.SCAN_INTERVAL_CLOSED)
                continue

            with console_lock:
                print(f"\n🔍 Scanning {len(watchlist)} stocks in active markets...\n")

            self.scan_and_trade(watchlist)

            if config.SHOW_PORTFOLIO_EVERY_SCAN:
                self.show_portfolio()

            # Dynamic interval sleep
            interval = self.scheduler.get_scan_interval()
            with console_lock:
                print(f"\n⏳ Next automatic scan in {interval}s. Console interactive.")
                print("auto-investor> ", end="", flush=True)

            for _ in range(interval):
                if not running:
                    break
                time.sleep(1)

    # ==================================================================
    # INTERACTIVE COMMAND-LINE OVERRIDE TERMINAL (MAIN THREAD / THREAD 2)
    # ==================================================================
    def _run_interactive_terminal(self):
        """User Command Line Terminal for Manual Overlay Trading"""
        global running
        time.sleep(2)  # Wait for startup logs to print

        while running:
            try:
                cmd_input = input("auto-investor> ").strip()
                if not cmd_input:
                    continue

                parts = cmd_input.split()
                cmd = parts[0].lower()

                if cmd == "help":
                    print("\n🛠  MANUAL INTERACTIVE COMMANDS:")
                    print("  • buy <ticker> <qty> [price]   - Force Buy a stock (e.g. buy US.AAPL 10)")
                    print("  • sell <ticker> <qty> [price]  - Force Sell a stock (e.g. sell US.AAPL 10)")
                    print("  • portfolio                    - Show combined real-time portfolio holdings")
                    print("  • stats                        - Print Performance analytics dashboard")
                    print("  • reset                        - Reset risk limit counters manually")
                    print("  • help                         - Show this help manual")
                    print("  • exit / quit                  - Stop trading and shutdown system safely\n")

                elif cmd in ["exit", "quit"]:
                    running = False
                    break

                elif cmd == "portfolio":
                    self.show_portfolio()

                elif cmd == "stats":
                    self.perf.print_report()

                elif cmd == "reset":
                    self.risk_manager.reset_daily()
                    print("  🔄 Manual reset applied.")

                elif cmd in ["buy", "sell"]:
                    if len(parts) < 3:
                        print("❌ Syntax error! Correct format: buy/sell <ticker> <qty> [price]")
                        continue

                    stock = parts[1].upper()
                    try:
                        qty = int(parts[2])
                    except ValueError:
                        print("❌ Error: Quantity must be an integer.")
                        continue

                    price = float(parts[3]) if len(parts) > 3 else self.market_data.get_current_price(stock)

                    if price <= 0:
                        print(f"❌ Error: Real-time price fetch failed for {stock}. Check symbol.")
                        continue

                    market = 'US' if stock.startswith('US.') else 'HK'
                    account = self.trader.get_account_info(market)

                    if not account:
                        print(f"❌ Error: No trade context active for {market} market.")
                        continue

                    if cmd == "buy":
                        if not self.risk_manager.can_open_new_position(stock, price, qty, account):
                            confirm = input("⚠️  RISK WARNING: Manual order exceeds exposure limits. Force buy? (y/n): ").strip().lower()
                            if confirm != 'y':
                                print("🚫 Trade cancelled by user.")
                                continue

                        self.entry_strategies[stock] = "MANUAL"
                        self.risk_manager.position_strategies[stock] = "MANUAL"

                        result = self.trader.place_buy_order(stock, qty, price)
                        if result.get('success'):
                            self.trades_today += 1
                            self.risk_manager.register_trade()
                            self.perf.record_trade(stock, 'BUY', price, qty, 0, "MANUAL")
                            if self.alert:
                                self.alert.alert_trade(stock, 'MANUAL_BUY', qty, price, "MANUAL")

                    elif cmd == "sell":
                        positions = self.trader.get_positions()
                        if positions is None or positions.empty or stock not in positions['code'].values:
                            print(f"❌ Error: You do not currently hold {stock} in your portfolio.")
                            continue

                        held_qty = int(safe_float(positions[positions['code'] == stock].iloc[0]['qty']))
                        if qty > held_qty:
                            print(f"⚠️ Warning: Attempting to sell {qty} but only hold {held_qty}. Reducing sell to {held_qty}.")
                            qty = held_qty

                        cost = safe_float(positions[positions['code'] == stock].iloc[0]['cost_price'])
                        strategy = self.entry_strategies.get(stock, "MANUAL")

                        result = self.trader.place_sell_order(stock, qty, price)
                        if result.get('success'):
                            self.trades_today += 1
                            self.risk_manager.register_trade()

                            net_pnl = CostEngine.net_pnl(stock, cost, price, qty)
                            self.risk_manager.record_trade_result(stock, strategy, net_pnl)
                            self.perf.record_trade(stock, 'SELL', price, qty, net_pnl, strategy)

                            self.trailing_highs.pop(stock, None)
                            self.entry_strategies.pop(stock, None)
                            self.risk_manager.position_strategies.pop(stock, None)
                            self._save_strategies()

                            if self.alert:
                                self.alert.alert_trade(stock, 'MANUAL_SELL', qty, price, "MANUAL")

                else:
                    print(f"❌ Unknown command '{cmd}'. Type 'help' to see instructions.")

            except Exception as e:
                print(f"❌ Console error: {e}")

    def run_24_7(self):
        """Dual-Threaded execution interface"""
        global running
        self.start()

        bg_thread = threading.Thread(target=self._background_auto_loop, name="QuantBackgroundScanner")
        bg_thread.daemon = True
        bg_thread.start()

        self._run_interactive_terminal()
        self.stop()

    def run_backtest(self):
        """Historical backtest suite"""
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


def main():
    print("\n" + "=" * 110)
    print("🏛️  INSTITUTIONAL AUTO INVESTOR — PRODUCTION WORKSTATION")
    print("=" * 110)
    print("\n1. 🤖 Start 24/7 Auto Trading Console (Active US + HK)")
    print("2. 💼 Show Portfolio Summary")
    print("3. 🔍 Analyze Single Stock")
    print("4. 🧪 Run Historical Backtest + Walk-Forward Validation")
    print("5. 📈 Print Performance Analytics Dashboard")
    print("6. 🎲 Monte Carlo Stress Test")
    print("7. 🌍 Check Market Regime")
    print("0. 🚪 Exit")
    print("=" * 110)

    choice = input("\nSelect mode (0-7): ").strip()

    if choice == "1":
        AutoInvestor().run_24_7()
    elif choice == "2":
        inv = AutoInvestor()
        inv.start()
        inv.show_portfolio()
        inv.stop()
    elif choice == "3":
        stock = input("Enter stock (e.g. US.AAPL or HK.00700): ").strip().upper()
        if stock:
            inv = AutoInvestor()
            inv.start()
            df = inv.market_data.get_historical_kline(stock)
            if not df.empty:
                bid, ask = inv.market_data.get_bid_ask(stock)
                r = inv.strategy.analyze(df, stock=stock, bid=bid, ask=ask)
                print(f"\n📊 {stock}:")
                print(f"   • Score: {r['score']}/100 | Strategy: {r['strategy']}")
                print(f"   • Signal: {r['signal'].value}")
                print(f"   • Liquidity: {'✅' if r.get('liquidity_pass') else '🚫'} — {r.get('liquidity_reason', '')}")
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
        inv.run_manual_stress_test()
        inv.stop()
    elif choice == "7":
        inv = AutoInvestor()
        inv.start()
        inv.regime.check_regimes()
        print(inv.regime.get_status())
        inv.stop()
    elif choice == "0":
        print("👋 Goodbye!")
    else:
        print("❌ Invalid choice")


if __name__ == "__main__":
    main()