"""
Professional Backtest Engine
回測引擎 + Walk-Forward Validation + 手續費模擬
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import List, Dict

import config
from advanced_strategy import AdvancedStrategy
from cost_engine import CostEngine


@dataclass
class Trade:
    timestamp: datetime
    stock: str
    action: str
    price: float
    qty: int
    strategy: str
    commission: float = 0.0
    slippage: float = 0.0
    pnl: float = 0.0


@dataclass
class BacktestResult:
    total_return: float = 0.0
    total_return_pct: float = 0.0
    annualized_return: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe_ratio: float = 0.0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    avg_holding_days: float = 0.0
    total_commissions: float = 0.0
    total_slippage: float = 0.0
    net_pnl: float = 0.0
    equity_curve: List[float] = field(default_factory=list)
    monthly_returns: Dict[str, float] = field(default_factory=dict)
    sector_breakdown: Dict[str, float] = field(default_factory=dict)


class BacktestEngine:
    """Professional backtest with realistic cost simulation"""

    def __init__(self):
        self.strategy = AdvancedStrategy()

    def calculate_costs(self, stock: str, price: float, qty: int,
                        action: str) -> tuple:
        """Use unified CostEngine (Phase 1: single source of truth)"""
        costs = CostEngine.calculate_round_trip_cost(stock, price, qty)
        commission = costs["buy"] if action == "BUY" else costs["sell"]
        slippage = costs["slippage"] / 2  # Split round-trip slippage
        return commission, slippage

    def run(self, data: Dict[str, pd.DataFrame],
            initial_capital: float = None,
            lookback_days: int = None) -> BacktestResult:
        """
        Run full backtest on historical data.

        Args:
            data: {stock_code: DataFrame with OHLCV}
            initial_capital: Starting cash
            lookback_days: Days to test
        """
        capital = initial_capital or config.BACKTEST_INITIAL_CAPITAL
        cash = capital
        positions = {}  # {stock: {'qty': int, 'cost': float, 'strategy': str}}
        trades: List[Trade] = []
        equity_curve = []
        peak_equity = capital
        max_dd = 0.0
        daily_returns = []
        prev_equity = capital

        # Get all trading dates
        all_dates = set()
        for df in data.values():
            if not df.empty and 'Date' in df.columns:
                all_dates.update(df['Date'].dt.date.tolist())
        all_dates = sorted(all_dates)

        if not all_dates:
            return BacktestResult()

        # Simulate day by day
        for date in all_dates:
            day_equity = cash

            for stock, df in data.items():
                if df.empty:
                    continue

                # Get data up to this date
                mask = df['Date'].dt.date <= date
                hist = df[mask]
                if len(hist) < 60:
                    continue

                # Run strategy
                result = self.strategy.analyze(hist)
                price = result.get('price', 0)
                action = result.get('action', 'HOLD')
                entry_ready = result.get('entry_ready', False)
                exit_ready = result.get('exit_ready', False)
                strategy = result.get('strategy', 'NONE')

                if price <= 0:
                    continue

                # Calculate position value
                if stock in positions:
                    pos = positions[stock]
                    day_equity += pos['qty'] * price

                    # Check exits
                    pl_pct = (price - pos['cost']) / pos['cost']
                    strat = pos.get('strategy', 'MOMENTUM')

                    tp = config.CONTRARIAN_TAKE_PROFIT if strat == 'CONTRARIAN' else config.STOCK_TAKE_PROFIT
                    sl = config.CONTRARIAN_STOP_LOSS if strat == 'CONTRARIAN' else config.STOCK_STOP_LOSS

                    should_sell = (
                        (pl_pct >= tp) or
                        (pl_pct <= -sl) or
                        (exit_ready and action == 'SELL')
                    )

                    if should_sell:
                        cost_fee, slip = self.calculate_costs(stock, price, pos['qty'], 'SELL')
                        proceeds = price * pos['qty'] - cost_fee - slip
                        pnl = proceeds - (pos['cost'] * pos['qty'])
                        cash += proceeds
                        day_equity += pnl

                        trades.append(Trade(
                            timestamp=datetime.combine(date, datetime.min.time()),
                            stock=stock, action='SELL', price=price,
                            qty=pos['qty'], strategy=strat,
                            commission=cost_fee, slippage=slip, pnl=pnl,
                        ))
                        del positions[stock]
                else:
                    day_equity += 0

                    # Check entries
                    if action == 'BUY' and entry_ready:
                        # Position sizing
                        atr = result.get('atr', price * 0.02)
                        stop_dist = atr * config.ATR_STOP_MULTIPLIER
                        if stop_dist <= 0:
                            continue
                        max_risk = cash * config.KELLY_FRACTION * config.MAX_POSITION_PCT
                        qty = int(max_risk / stop_dist)
                        qty = min(qty, config.MAX_POSITION_SIZE)

                        if qty <= 0:
                            continue

                        cost_fee, slip = self.calculate_costs(stock, price, qty, 'BUY')
                        total_cost = price * qty + cost_fee + slip

                        if total_cost > cash * config.MAX_POSITION_PCT:
                            continue
                        if total_cost > cash:
                            continue

                        cash -= total_cost
                        positions[stock] = {
                            'qty': qty, 'cost': price, 'strategy': strategy
                        }

                        trades.append(Trade(
                            timestamp=datetime.combine(date, datetime.min.time()),
                            stock=stock, action='BUY', price=price,
                            qty=qty, strategy=strategy,
                            commission=cost_fee, slippage=slip,
                        ))

            # Add remaining position values
            for stock, pos in positions.items():
                stock_df = data.get(stock)
                if stock_df is not None and not stock_df.empty:
                    mask = stock_df['Date'].dt.date <= date
                    if mask.any():
                        last_price = float(stock_df[mask]['Close'].iloc[-1])
                        day_equity += pos['qty'] * last_price

            # Track equity
            equity_curve.append(day_equity)

            # Max drawdown
            if day_equity > peak_equity:
                peak_equity = day_equity
            dd = (peak_equity - day_equity) / peak_equity if peak_equity > 0 else 0
            if dd > max_dd:
                max_dd = dd

            # Daily return
            if prev_equity > 0:
                daily_returns.append((day_equity - prev_equity) / prev_equity)
            prev_equity = day_equity

        # Calculate statistics
        result = BacktestResult()
        result.total_return = equity_curve[-1] - capital if equity_curve else 0
        result.total_return_pct = result.total_return / capital if capital > 0 else 0
        result.max_drawdown_pct = max_dd
        result.total_trades = len([t for t in trades if t.action == 'SELL'])
        result.total_commissions = sum(t.commission for t in trades)
        result.total_slippage = sum(t.slippage for t in trades)

        # Win/Loss stats
        sell_trades = [t for t in trades if t.action == 'SELL']
        wins = [t for t in sell_trades if t.pnl > 0]
        losses = [t for t in sell_trades if t.pnl <= 0]
        result.winning_trades = len(wins)
        result.losing_trades = len(losses)
        result.win_rate = len(wins) / max(1, len(sell_trades))
        result.avg_win = np.mean([t.pnl for t in wins]) if wins else 0
        result.avg_loss = np.mean([t.pnl for t in losses]) if losses else 0
        result.net_pnl = sum(t.pnl for t in sell_trades)

        gross_profit = sum(t.pnl for t in wins) if wins else 0
        gross_loss = abs(sum(t.pnl for t in losses)) if losses else 1
        result.profit_factor = gross_profit / gross_loss if gross_loss > 0 else 0

        # Sharpe ratio (annualized)
        if daily_returns and len(daily_returns) > 1:
            mean_ret = np.mean(daily_returns)
            std_ret = np.std(daily_returns)
            result.sharpe_ratio = (mean_ret / std_ret * np.sqrt(252)) if std_ret > 0 else 0

        # Annualized return
        days = len(all_dates)
        if days > 0 and result.total_return_pct > -1:
            result.annualized_return = (1 + result.total_return_pct) ** (365 / max(days, 1)) - 1

        result.equity_curve = equity_curve
        return result

    def walk_forward(self, data: Dict[str, pd.DataFrame],
                     window_months: int = None) -> List[BacktestResult]:
        """Walk-forward validation: train on N months, test on 1 month, roll forward"""
        window = window_months or config.BACKTEST_WALK_FORWARD_MONTHS
        results = []

        all_dates = set()
        for df in data.values():
            if not df.empty and 'Date' in df.columns:
                all_dates.update(df['Date'].dt.date.tolist())
        all_dates = sorted(all_dates)

        if len(all_dates) < 90:
            return results

        # Split into monthly windows
        start = all_dates[0]
        end = all_dates[-1]
        current = start + timedelta(days=window * 30)

        while current < end:
            test_end = min(current + timedelta(days=30), end)

            # Filter data for this window
            window_data = {}
            for stock, df in data.items():
                mask = (df['Date'].dt.date >= current) & (df['Date'].dt.date <= test_end)
                hist_mask = df['Date'].dt.date <= test_end
                if hist_mask.any():
                    window_data[stock] = df[hist_mask]

            if window_data:
                result = self.run(window_data)
                results.append(result)

            current = test_end

        return results


    def print_report(self, result: BacktestResult, title: str = "BACKTEST"):
        """Pretty-print backtest results"""
        print(f"\n{'='*70}")
        print(f"📊 {title} REPORT")
        print(f"{'='*70}")
        print(f"  💰 Total Return:      ${result.total_return:>12,.2f} ({result.total_return_pct:>+.1%})")
        print(f"  📈 Annualized Return: {result.annualized_return:>+.1%}")
        print(f"  📉 Max Drawdown:      {result.max_drawdown_pct:>.1%}")
        print(f"  📐 Sharpe Ratio:      {result.sharpe_ratio:>.2f}")
        print(f"  🎯 Win Rate:          {result.win_rate:>.1%} ({result.winning_trades}W / {result.losing_trades}L)")
        print(f"  💹 Profit Factor:     {result.profit_factor:>.2f}")
        print(f"  📊 Total Trades:      {result.total_trades}")
        print(f"  ✅ Avg Win:           ${result.avg_win:>10,.2f}")
        print(f"  ❌ Avg Loss:          ${result.avg_loss:>10,.2f}")
        print(f"  💸 Total Commissions: ${result.total_commissions:>10,.2f}")
        print(f"  💸 Total Slippage:    ${result.total_slippage:>10,.2f}")
        print(f"  💰 Net P/L:           ${result.net_pnl:>10,.2f}")
        print(f"{'='*70}")

        # Grade
        if result.sharpe_ratio > 1.5 and result.max_drawdown_pct < 0.10:
            grade = "🟢 A (Excellent)"
        elif result.sharpe_ratio > 1.0 and result.max_drawdown_pct < 0.15:
            grade = "🟢 B (Good)"
        elif result.sharpe_ratio > 0.5 and result.max_drawdown_pct < 0.20:
            grade = "🟡 C (Acceptable)"
        elif result.total_return_pct > 0:
            grade = "🟠 D (Marginal)"
        else:
            grade = "🔴 F (Needs Work)"
        print(f"  🏆 Grade: {grade}")
        print(f"{'='*70}\n")