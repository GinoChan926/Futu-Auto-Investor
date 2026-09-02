"""
Self-Optimizing Strategy Engine
定期回測 + Walk-Forward + 自動調整參數
"""

import json
import os
import copy
import random
from datetime import datetime
from typing import Dict, List, Tuple

import config
from backtest_engine import BacktestEngine
from futu_market_data import FutuMarketDataFetcher
from advanced_strategy import AdvancedStrategy


class StrategyOptimizer:
    """Auto-tunes strategy parameters based on recent performance"""

    def __init__(self, market_data: FutuMarketDataFetcher = None):
        self.engine = BacktestEngine()
        self.market_data = market_data or FutuMarketDataFetcher()
        self.strategy = AdvancedStrategy()
        self.param_log = self._load_param_log()

    def _load_param_log(self) -> list:
        """Load parameter change history"""
        if os.path.exists(config.PARAM_LOG_FILE):
            try:
                with open(config.PARAM_LOG_FILE, 'r') as f:
                    return json.load(f)
            except Exception:
                pass
        return []

    def _save_param_log(self):
        """Save parameter change history"""
        with open(config.PARAM_LOG_FILE, 'w') as f:
            json.dump(self.param_log[-100:], f, indent=2)  # Keep last 100 entries

    def _get_current_params(self) -> dict:
        """Snapshot current strategy parameters"""
        return {
            "ENTRY_CONFIRMATION_SCORE": config.ENTRY_CONFIRMATION_SCORE,
            "EXIT_CONFIRMATION_SCORE": config.EXIT_CONFIRMATION_SCORE,
            "MOMENTUM_ENTRY_SCORE": config.MOMENTUM_ENTRY_SCORE,
            "MOMENTUM_EXIT_SCORE": config.MOMENTUM_EXIT_SCORE,
            "MIN_CONFIDENCE_MOMENTUM": config.MIN_CONFIDENCE_MOMENTUM,
            "MIN_CONFIDENCE_CONTRARIAN": config.MIN_CONFIDENCE_CONTRARIAN,
            "MIN_CONFIDENCE_BREAKOUT": config.MIN_CONFIDENCE_BREAKOUT,
            "STOCK_TAKE_PROFIT": config.STOCK_TAKE_PROFIT,
            "STOCK_STOP_LOSS": config.STOCK_STOP_LOSS,
            "CONTRARIAN_TAKE_PROFIT": config.CONTRARIAN_TAKE_PROFIT,
            "CONTRARIAN_STOP_LOSS": config.CONTRARIAN_STOP_LOSS,
            "TRAILING_STOP_ACTIVATION": config.TRAILING_STOP_ACTIVATION,
            "TRAILING_STOP_DISTANCE": config.TRAILING_STOP_DISTANCE,
            "KELLY_FRACTION": config.KELLY_FRACTION,
            "RSI_OVERSOLD": config.RSI_OVERSOLD,
            "RSI_OVERBOUGHT": config.RSI_OVERBOUGHT,
        }

    def _apply_params(self, params: dict):
        """Apply parameter set to config module"""
        for key, value in params.items():
            if hasattr(config, key):
                setattr(config, key, value)

    def _generate_candidate(self, base_params: dict, mutation_rate: float = 0.15) -> dict:
        """Generate a mutated parameter candidate within safe bounds"""
        candidate = copy.deepcopy(base_params)
        bounds = config.PARAM_BOUNDS

        for key in candidate:
            if key not in bounds:
                continue
            if random.random() < mutation_rate:
                lo, hi = bounds[key]
                current = candidate[key]
                # Random walk within bounds
                step = (hi - lo) * 0.1 * random.gauss(0, 1)
                new_val = current + step
                new_val = max(lo, min(hi, new_val))
                # Round appropriately
                if isinstance(current, int):
                    candidate[key] = int(round(new_val))
                else:
                    candidate[key] = round(new_val, 3)

        return candidate

    def _evaluate_params(self, params: dict, data: dict) -> dict:
        """Run backtest + walk-forward with given parameters"""
        # Apply candidate params
        self._apply_params(params)
        self.strategy.reload_params()

        # Run backtest
        result = self.engine.run(data)

        # Run walk-forward
        wf_results = self.engine.walk_forward(data)
        if wf_results:
            wf_return = sum(r.total_return_pct for r in wf_results) / len(wf_results)
            wf_sharpe = sum(r.sharpe_ratio for r in wf_results) / len(wf_results)
            wf_dd = sum(r.max_drawdown_pct for r in wf_results) / len(wf_results)
        else:
            wf_return = result.total_return_pct
            wf_sharpe = result.sharpe_ratio
            wf_dd = result.max_drawdown_pct

        # Composite fitness score (higher = better)
        # Penalize drawdown heavily, reward Sharpe and win rate
        fitness = (
            wf_sharpe * 40 +
            result.win_rate * 30 +
            (result.total_return_pct * 100) * 20 -
            wf_dd * 100 * 10
        )

        return {
            "fitness": round(fitness, 2),
            "sharpe": round(wf_sharpe, 2),
            "win_rate": round(result.win_rate, 3),
            "return_pct": round(result.total_return_pct, 4),
            "max_dd": round(wf_dd, 4),
            "trades": result.total_trades,
            "net_pnl": round(result.net_pnl, 2),
            "commissions": round(result.total_commissions, 2),
        }

    def optimize(self, data: dict = None, iterations: int = 15) -> dict:
        """
        Run evolutionary optimization on strategy parameters.

        1. Evaluate current parameters
        2. Generate random mutations within safe bounds
        3. Walk-forward validate each candidate
        4. Keep the best performer
        5. Log all changes
        """
        print(f"\n{'='*70}")
        print(f"🧠 AUTO-OPTIMIZER | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"{'='*70}")

        # Fetch data if not provided
        if data is None:
            data = self._fetch_optimization_data()
        if not data:
            print("⚠️  No data available for optimization")
            return {}

        # Step 1: Evaluate current parameters
        current_params = self._get_current_params()
        print("\n📊 Evaluating CURRENT parameters...")
        current_result = self._evaluate_params(current_params, data)
        print(f"   Sharpe: {current_result['sharpe']:.2f} | "
              f"Win: {current_result['win_rate']:.1%} | "
              f"Return: {current_result['return_pct']:+.1%} | "
              f"MaxDD: {current_result['max_dd']:.1%} | "
              f"Fitness: {current_result['fitness']}")

        best_params = copy.deepcopy(current_params)
        best_result = current_result

        # Step 2: Generate and evaluate mutations
        print(f"\n🔬 Testing {iterations} parameter variations...")
        for i in range(iterations):
            candidate = self._generate_candidate(current_params)
            result = self._evaluate_params(candidate, data)

            if result['fitness'] > best_result['fitness']:
                # Only accept if it meets minimum quality standards
                if (result['sharpe'] >= config.MIN_ACCEPTABLE_SHARPE and
                    result['win_rate'] >= config.MIN_ACCEPTABLE_WIN_RATE and
                    result['max_dd'] <= config.MAX_ACCEPTABLE_DRAWDOWN and
                    result['trades'] >= config.OPTIMIZE_MIN_TRADES):
                    best_params = candidate
                    best_result = result
                    print(f"   ✅ #{i+1}: NEW BEST | Fitness {result['fitness']} | "
                          f"Sharpe {result['sharpe']:.2f} | Win {result['win_rate']:.1%}")

        # Step 3: Restore best parameters
        self._apply_params(best_params)
        self.strategy.reload_params()

        # Step 4: Log changes
        changes = {}
        for key in current_params:
            if current_params[key] != best_params[key]:
                changes[key] = {
                    "old": current_params[key],
                    "new": best_params[key]
                }

        log_entry = {
            "timestamp": datetime.now().isoformat(),
            "changes": changes,
            "before": current_result,
            "after": best_result,
        }
        self.param_log.append(log_entry)
        self._save_param_log()

        # Step 5: Report
        print(f"\n{'='*70}")
        print(f"🏆 OPTIMIZATION COMPLETE")
        print(f"{'='*70}")
        print(f"  Before → After:")
        print(f"    Sharpe:    {current_result['sharpe']:.2f} → {best_result['sharpe']:.2f}")
        print(f"    Win Rate:  {current_result['win_rate']:.1%} → {best_result['win_rate']:.1%}")
        print(f"    Return:    {current_result['return_pct']:+.1%} → {best_result['return_pct']:+.1%}")
        print(f"    Max DD:    {current_result['max_dd']:.1%} → {best_result['max_dd']:.1%}")
        print(f"    Fitness:   {current_result['fitness']} → {best_result['fitness']}")

        if changes:
            print(f"\n  📝 Parameters Changed ({len(changes)}):")
            for key, diff in changes.items():
                print(f"    • {key}: {diff['old']} → {diff['new']}")
        else:
            print(f"\n  ✅ Current parameters are already optimal. No changes needed.")

        print(f"{'='*70}\n")
        return best_result

    def _fetch_optimization_data(self) -> dict:
        """Fetch historical data for optimization"""
        print(f"  📥 Fetching {config.OPTIMIZE_LOOKBACK_DAYS} days of data for optimization...")
        data = {}
        # Use a subset of most liquid stocks for speed
        opt_stocks = config.WATCHLIST[:15]
        for stock in opt_stocks:
            df = self.market_data.get_historical_kline(
                stock, num_days=config.OPTIMIZE_LOOKBACK_DAYS
            )
            if not df.empty and len(df) >= 60:
                data[stock] = df
        print(f"  ✅ Loaded {len(data)} stocks")
        return data

    def check_and_optimize(self, hours_since_last: float) -> bool:
        """Check if optimization is due and run it"""
        if not config.AUTO_OPTIMIZE_ENABLED:
            return False

        if hours_since_last < config.OPTIMIZE_INTERVAL_HOURS:
            return False

        print("\n⏰ Scheduled optimization triggered!")
        self.optimize()
        return True

    def print_history(self):
        """Print parameter change history"""
        if not self.param_log:
            print("📭 No optimization history yet.")
            return

        print(f"\n📜 PARAMETER CHANGE HISTORY (Last {min(5, len(self.param_log))} runs):")
        print("-" * 70)
        for entry in self.param_log[-5:]:
            ts = entry['timestamp'][:16]
            after = entry.get('after', {})
            changes = entry.get('changes', {})
            print(f"  {ts} | Sharpe {after.get('sharpe', 0):.2f} | "
                  f"Win {after.get('win_rate', 0):.1%} | "
                  f"Changes: {len(changes)}")
        print("-" * 70)