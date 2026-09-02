"""
Performance Tracker — Production Hardened
✅ FIX: daily_pnl now properly populated via update_equity()
✅ Sharpe ratio calculated from real equity curve
✅ Consecutive loss tracking
✅ Drawdown monitoring
✅ Health warnings
"""

import json
import os
from datetime import datetime, date
from typing import List, Dict

import numpy as np

import config
from utils import safe_float


class PerformanceTracker:
    """Real-time performance monitoring with proper daily PnL tracking"""

    def __init__(self):
        self.trades: List[Dict] = []
        self.daily_pnl: List[float] = []       # Daily equity snapshots
        self.consecutive_losses = 0
        self.max_consecutive_losses = 0
        self.peak_equity = 0
        self.current_max_dd = 0
        self.log_file = "performance_log.json"
        self._last_recorded_date = None         # ✅ Track date to avoid intraday duplicates
        self._load_history()

    def _load_history(self):
        if os.path.exists(self.log_file):
            try:
                with open(self.log_file, 'r') as f:
                    data = json.load(f)
                    self.trades = data.get('trades', [])
                    self.daily_pnl = data.get('daily_pnl', [])
                    self.consecutive_losses = data.get('consecutive_losses', 0)
                    self.peak_equity = data.get('peak_equity', 0)
                    self.max_consecutive_losses = data.get('max_consecutive_losses', 0)
            except Exception:
                pass

    def _save_history(self):
        try:
            with open(self.log_file, 'w') as f:
                json.dump({
                    'trades': self.trades[-500:],
                    'daily_pnl': self.daily_pnl[-365:],  # Keep 1 year
                    'consecutive_losses': self.consecutive_losses,
                    'max_consecutive_losses': self.max_consecutive_losses,
                    'peak_equity': self.peak_equity,
                }, f, indent=2)
        except Exception:
            pass

    def record_trade(self, stock: str, action: str, price: float,
                     qty: int, pnl: float, strategy: str):
        """Record a completed trade (BUY or SELL with net PnL)"""
        trade = {
            'timestamp': datetime.now().isoformat(),
            'stock': stock,
            'action': action,
            'price': price,
            'qty': qty,
            'pnl': round(pnl, 2),
            'strategy': strategy,
        }
        self.trades.append(trade)

        # Track consecutive losses on SELL trades only
        if action == 'SELL':
            if pnl < 0:
                self.consecutive_losses += 1
                self.max_consecutive_losses = max(
                    self.max_consecutive_losses, self.consecutive_losses
                )
            else:
                self.consecutive_losses = 0

        self._save_history()

    def update_equity(self, total_equity: float):
        """
        Track equity for drawdown + daily PnL series.
        ✅ FIX: Appends to daily_pnl once per day so Sharpe is real.
        """
        if total_equity <= 0:
            return

        # Update peak and drawdown (every call, real-time)
        if total_equity > self.peak_equity:
            self.peak_equity = total_equity

        if self.peak_equity > 0:
            dd = (self.peak_equity - total_equity) / self.peak_equity
            self.current_max_dd = max(self.current_max_dd, dd)

        # ✅ FIX: Append to daily_pnl ONCE per day (not every scan)
        today = date.today()
        if self._last_recorded_date != today:
            self.daily_pnl.append(round(total_equity, 2))
            self._last_recorded_date = today
            self._save_history()

    def get_stats(self) -> dict:
        """Calculate current performance statistics from real data"""
        sell_trades = [t for t in self.trades if t['action'] == 'SELL']

        if not sell_trades:
            return {
                'total_trades': 0, 'wins': 0, 'losses': 0,
                'win_rate': 0, 'total_pnl': 0, 'avg_win': 0,
                'avg_loss': 0, 'profit_factor': 0,
                'consecutive_losses': self.consecutive_losses,
                'max_consecutive_losses': self.max_consecutive_losses,
                'max_drawdown': self.current_max_dd,
                'sharpe': 0,
                'daily_pnl_points': len(self.daily_pnl),
            }

        pnls = [t['pnl'] for t in sell_trades]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p <= 0]

        # ✅ Sharpe from REAL daily equity curve
        sharpe = 0.0
        if len(self.daily_pnl) > 2:
            equity = np.array(self.daily_pnl, dtype=float)
            daily_returns = np.diff(equity) / equity[:-1]
            daily_returns = daily_returns[np.isfinite(daily_returns)]

            if len(daily_returns) > 1:
                mean_r = float(np.mean(daily_returns))
                std_r = float(np.std(daily_returns))
                if std_r > 0:
                    sharpe = round(mean_r / std_r * np.sqrt(252), 2)

        gross_profit = sum(wins) if wins else 0
        gross_loss = abs(sum(losses)) if losses else 1

        return {
            'total_trades': len(sell_trades),
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': len(wins) / max(1, len(sell_trades)),
            'total_pnl': round(sum(pnls), 2),
            'avg_win': round(sum(wins) / max(1, len(wins)), 2),
            'avg_loss': round(sum(losses) / max(1, len(losses)), 2),
            'profit_factor': round(gross_profit / gross_loss, 2) if gross_loss > 0 else 0,
            'consecutive_losses': self.consecutive_losses,
            'max_consecutive_losses': self.max_consecutive_losses,
            'max_drawdown': round(self.current_max_dd, 4),
            'sharpe': sharpe,
            'daily_pnl_points': len(self.daily_pnl),
        }

    def print_report(self):
        """Print performance dashboard"""
        s = self.get_stats()
        print(f"\n{'='*70}")
        print(f"📈 PERFORMANCE DASHBOARD")
        print(f"{'='*70}")
        print(f"  Trades:        {s['total_trades']} ({s['wins']}W / {s['losses']}L)")
        print(f"  Win Rate:      {s['win_rate']:.1%}")
        print(f"  Total P/L:     ${s['total_pnl']:>+10,.2f}")
        print(f"  Avg Win:       ${s['avg_win']:>+10,.2f}")
        print(f"  Avg Loss:      ${s['avg_loss']:>+10,.2f}")
        print(f"  Profit Factor: {s['profit_factor']:.2f}")
        print(f"  Sharpe Ratio:  {s['sharpe']:.2f}  (from {s['daily_pnl_points']} daily points)")
        print(f"  Max Drawdown:  {s['max_drawdown']:.1%}")
        print(f"  Consec Losses: {s['consecutive_losses']} (max {s['max_consecutive_losses']})")

        # Health check
        issues = []
        if s['consecutive_losses'] >= 3:
            issues.append(f"🔴 {s['consecutive_losses']} consecutive losses")
        if s['max_drawdown'] > 0.10:
            issues.append(f"🔴 Max drawdown {s['max_drawdown']:.1%} > 10%")
        if s['win_rate'] < 0.40 and s['total_trades'] > 10:
            issues.append(f"🟡 Win rate {s['win_rate']:.1%} < 40%")
        if s['daily_pnl_points'] < 5:
            issues.append(f"🟡 Only {s['daily_pnl_points']} daily data points (need 30+ for reliable Sharpe)")

        if issues:
            print(f"\n  ⚠️  Health Warnings:")
            for issue in issues:
                print(f"    {issue}")
        else:
            print(f"\n  ✅ System healthy")
        print(f"{'='*70}")