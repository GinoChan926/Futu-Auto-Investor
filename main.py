"""
Futu Auto Investor & Options Trader — Professional 24/7 Edition
"""

import sys
import time
import signal
from datetime import datetime

import config
from market_data import MarketDataFetcher, check_opend_running
from trading import Trader
from pro_strategy import ProfessionalStrategy, ProSignal
from market_scheduler import MarketScheduler
from risk_manager import RiskManager
from utils import (
    setup_logger, log_trade, print_portfolio_summary,
    format_currency, safe_float,
)

try:
    from options_data import OptionsDataFetcher
    from options_trading import OptionsTrader
    OPTIONS_AVAILABLE = True
except ImportError:
    OPTIONS_AVAILABLE = False

running = True


def signal_handler(sig, frame):
    global running
    print("\n\n⚠️ 收到停止訊號，正在安全退出...")
    running = False


signal.signal(signal.SIGINT, signal_handler)


class AutoInvestor:
    def __init__(self):
        self.logger = setup_logger()
        self.market_data = MarketDataFetcher()
        self.trader = Trader()
        self.strategy = ProfessionalStrategy()  # ✅ 用新嘅專業策略
        self.tracked_buys = {}

    def start(self):
        print("🚀 正在啟動 Futu Auto Investor...")
        print("=" * 60)

        if not check_opend_running(config.OPEND_HOST, config.OPEND_PORT):
            print(f"❌ 無法連線至 FutuOpenD ({config.OPEND_HOST}:{config.OPEND_PORT})")
            print("👉 請確保 FutuOpenD 已經開啟並登入！")
            sys.exit(1)

        print("  ✅ FutuOpenD 連線正常")
        print(f"  ✅ 模式: {'📝 SIMULATE' if config.USE_SIMULATE else '⚠️ REAL'}")
        print(f"  ✅ 監察: {', '.join(config.WATCHLIST)}")
        print("=" * 60)

        self.market_data.connect()
        self.trader.connect()
        self.market_data.subscribe_realtime(config.WATCHLIST)

    def stop(self):
        self.market_data.close()
        self.trader.close()
        print("🔌 所有連線已關閉")

    def show_portfolio(self):
        account_info = self.trader.get_account_info()
        positions = self.trader.get_positions()
        print_portfolio_summary(positions, account_info)

    def analyze_and_trade(self, stock_code: str):
        """用專業策略分析 + 落盤"""
        result = self.strategy.analyze(stock_code)
        score = result.get('score', 50)
        sig = result.get('signal', ProSignal.HOLD)
        price = result.get('price', 0)

        self.logger.info(
            f"📊 {stock_code:10s} | ${price:<8.2f} | "
            f"Score: {score}/100 | {sig.value}"
        )

        if sig in [ProSignal.STRONG_BUY, ProSignal.BUY] and score >= config.STRATEGY_SCORE_THRESHOLD:
            self._execute_buy(stock_code, price, result)
        elif sig in [ProSignal.STRONG_SELL, ProSignal.SELL]:
            self._execute_sell(stock_code, price, result)

    def _execute_buy(self, stock_code, price, analysis):
        if price <= 0:
            return
        positions = self.trader.get_positions()
        if not positions.empty and stock_code in positions['code'].values:
            return

        atr = analysis.get('atr', price * 0.02)
        quantity = min(
            config.MAX_POSITION_SIZE,
            int(config.MAX_TOTAL_INVESTMENT / price)
        )
        if quantity <= 0:
            return

        self.logger.info(f"🛒 BUY {quantity}x {stock_code} @ ${price:.2f}")
        result = self.trader.place_buy_order(stock_code, quantity, price)
        if result.get('success'):
            self.tracked_buys[stock_code] = price
            log_trade(stock_code, "BUY", price, quantity,
                      f"Score: {analysis.get('score')} | {analysis.get('reasons', [])}")

    def _execute_sell(self, stock_code, price, analysis):
        positions = self.trader.get_positions()
        if positions.empty or stock_code not in positions['code'].values:
            return
        pos_row = positions[positions['code'] == stock_code].iloc[0]
        quantity = int(safe_float(pos_row.get('qty', 0)))
        if quantity <= 0:
            return

        self.logger.info(f"💰 SELL {quantity}x {stock_code} @ ${price:.2f}")
        result = self.trader.place_sell_order(stock_code, quantity, price)
        if result.get('success'):
            self.tracked_buys.pop(stock_code, None)
            log_trade(stock_code, "SELL", price, quantity,
                      f"Score: {analysis.get('score')}")

    def run_loop(self):
        """Mode 1: 基本自動交易 Loop"""
        global running
        self.start()
        self.show_portfolio()
        try:
            while running:
                print(f"\n🔄 [{datetime.now().strftime('%H:%M:%S')}] 分析中...")
                for stock in config.WATCHLIST:
                    if not running:
                        break
                    try:
                        self.analyze_and_trade(stock)
                    except Exception as e:
                        self.logger.error(f"{stock} 錯誤: {e}")
                    time.sleep(0.5)
                for _ in range(config.FETCH_INTERVAL):
                    if not running:
                        break
                    time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            self.show_portfolio()
            self.stop()

    def run_247_pro(self):
        """Mode 9: 24/7 專業模式"""
        global running
        self.start()
        self.show_portfolio()

        scheduler = MarketScheduler()
        risk_mgr = RiskManager(self.trader)
        cycle = 0

        try:
            while running:
                cycle += 1
                interval = scheduler.get_scan_interval()

                print(f"\n{'='*65}")
                print(f"⚡ Cycle #{cycle}")
                print(scheduler.get_session_info())
                print(f"{'='*65}")

                # 風控檢查（任何時段）
                risk_mgr.check_all_positions(self.market_data)

                # 分析
                if scheduler.should_analyze():
                    for symbol in config.WATCHLIST:
                        if not running:
                            break
                        result = self.strategy.analyze(symbol)
                        self.strategy.print_analysis(result)

                        score = result.get('score', 50)
                        sig = result.get('signal', ProSignal.HOLD)

                        if scheduler.should_trade():
                            if sig in [ProSignal.STRONG_BUY, ProSignal.BUY]:
                                if score >= config.STRATEGY_SCORE_THRESHOLD:
                                    price = result.get('price', 0)
                                    atr = result.get('atr', 0)
                                    acc = self.trader.get_account_info()
                                    capital = safe_float(
                                        acc.get('cash', config.MAX_TOTAL_INVESTMENT)
                                    )
                                    qty = risk_mgr.calculate_position_size(
                                        price, atr, capital
                                    )
                                    if qty > 0:
                                        stop = risk_mgr.calculate_stop_loss(price, atr)
                                        print(f"\n🚀 BUY {qty}x {symbol} @ ${price:.2f}")
                                        print(f"   ATR 止蝕: ${stop:.2f}")
                                        self.trader.place_buy_order(symbol, qty, price)
                        time.sleep(1)
                else:
                    print(f"\n💤 智能休眠中...")

                print(f"\n⏳ 下次掃描: {interval} 秒後")
                for _ in range(interval):
                    if not running:
                        break
                    time.sleep(1)

        except KeyboardInterrupt:
            pass
        finally:
            self.show_portfolio()
            self.stop()


# ==================================================================
# Options Handlers
# ==================================================================

def handle_view_option_chain():
    if not OPTIONS_AVAILABLE:
        print("❌ 缺少 options_data.py")
        return
    underlying = getattr(config, 'UNDERLYING_STOCK', 'US.AAPL')
    user = input(f"正股代號 (預設 {underlying}): ").strip().upper()
    if user:
        underlying = user if "." in user else f"US.{user}"
    fetcher = OptionsDataFetcher()
    fetcher.connect()
    fetcher.display_option_chain_summary(underlying)
    fetcher.close()


def handle_options_trading():
    if not OPTIONS_AVAILABLE:
        print("❌ 缺少 options_trading.py")
        return
    underlying = getattr(config, 'UNDERLYING_STOCK', 'US.AAPL')
    user = input(f"正股代號 (預設 {underlying}): ").strip().upper()
    if user:
        underlying = user if "." in user else f"US.{user}"
    opt_type = input("[1. CALL / 2. PUT] (預設 1): ").strip()
    opt_type = "PUT" if opt_type == "2" else "CALL"

    fetcher = OptionsDataFetcher()
    trader = OptionsTrader()
    fetcher.connect()
    trader.connect()

    best = fetcher.find_best_option(underlying, option_type=opt_type, condition="ATM")
    if best:
        print(f"\n📌 {best['code']} | Strike: ${best['strike_price']} | "
              f"Expiry: {best.get('expiry_date', 'N/A')}")
        confirm = input("買入？(y/n): ").strip().lower()
        if confirm == 'y':
            try:
                price = float(input("期權金限價: "))
                contracts = min(int(input("張數: ")), config.MAX_CONTRACTS)
                trader.buy_option(best['code'], contracts, price)
            except ValueError:
                print("❌ 輸入錯誤")
    else:
        print("❌ 搵唔到合適合約")
    fetcher.close()
    trader.close()


# ==================================================================
# Main Menu
# ==================================================================

def main():
    print("\n" + "=" * 55)
    print("      🐮 Futu Auto Investor — Pro Edition")
    print("=" * 55)
    print("  --- 正股 ---")
    print("  1. 🤖 Auto Trading Loop (自動策略交易)")
    print("  2. 📊 Fetch Prices Only (純報價)")
    print("  3. 💼 Show Portfolio (查倉)")
    print("  4. 🔍 One-time Analysis (單次分析)")
    print("  --- 期權 ---")
    print("  5. 📋 View Option Chain (期權鏈)")
    print("  6. 🎯 Options Manual Trade (期權手動)")
    print("  --- 專業 ---")
    print("  9. ⚡ 24/7 Pro Mode (全天候專業交易)")
    print("  0. 🚪 Exit")
    print("=" * 55)

    choice = input("請選擇 (0-9): ").strip()

    if choice == "1":
        AutoInvestor().run_loop()

    elif choice == "2":
        fetcher = MarketDataFetcher()
        fetcher.connect()
        fetcher.subscribe_realtime(config.WATCHLIST)
        print(f"\n📡 監控 {len(config.WATCHLIST)} 隻股票 (Ctrl+C 退出)...")
        try:
            while running:
                snap = fetcher.get_stock_snapshot(config.WATCHLIST)
                if not snap.empty:
                    print(f"\n[{datetime.now().strftime('%H:%M:%S')}]")
                    cols = [c for c in ['code', 'name', 'last_price', 'volume'] if c in snap.columns]
                    print(snap[cols].to_string(index=False))
                time.sleep(config.FETCH_INTERVAL)
        except KeyboardInterrupt:
            pass
        finally:
            fetcher.close()

    elif choice == "3":
        trader = Trader()
        trader.connect()
        print_portfolio_summary(trader.get_positions(), trader.get_account_info())
        trader.close()

    elif choice == "4":
        strategy = ProfessionalStrategy()
        print("\n🔍 專業技術分析...")
        for stock in config.WATCHLIST:
            result = strategy.analyze(stock)
            strategy.print_analysis(result)
            time.sleep(0.5)

    elif choice == "5":
        handle_view_option_chain()

    elif choice == "6":
        handle_options_trading()

    elif choice == "9":
        AutoInvestor().run_247_pro()

    elif choice == "0":
        print("👋 再見！")
        sys.exit(0)

    else:
        print("❌ 無效選項")


if __name__ == "__main__":
    main()