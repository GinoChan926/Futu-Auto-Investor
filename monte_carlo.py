"""
Monte Carlo Stress Test Engine — Layer 3 Defense
Simulates 1,000+ random market scenarios to find worst-case drawdowns.
Answers: "What is the probability of losing more than X%?"
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import List

import config


@dataclass
class StressResult:
    simulations: int = 0
    median_return: float = 0.0
    mean_return: float = 0.0
    worst_5pct_return: float = 0.0
    worst_1pct_return: float = 0.0
    median_max_dd: float = 0.0
    worst_5pct_dd: float = 0.0
    worst_1pct_dd: float = 0.0
    prob_lose_10pct: float = 0.0
    prob_lose_20pct: float = 0.0
    prob_lose_30pct: float = 0.0
    prob_positive: float = 0.0
    var_95: float = 0.0       # Value at Risk 95%
    cvar_95: float = 0.0      # Conditional VaR (Expected Shortfall)


class MonteCarloEngine:
    """
    Resamples historical trade returns to simulate thousands of
    possible future outcomes. Reveals tail risks that backtests hide.
    """

    def __init__(self, n_simulations: int = 1000, n_days: int = 252):
        self.n_simulations = n_simulations
        self.n_days = n_days  # Simulate 1 year forward

    def run_from_equity_curve(self, equity_curve: List[float],
                              initial_capital: float = None) -> StressResult:
        """
        Run Monte Carlo from a historical equity curve.
        Resamples daily returns with replacement.
        """
        if len(equity_curve) < 30:
            return StressResult()

        capital = initial_capital or equity_curve[0]
        equity = np.array(equity_curve, dtype=float)
        daily_returns = np.diff(equity) / equity[:-1]
        daily_returns = daily_returns[np.isfinite(daily_returns)]

        if len(daily_returns) < 10:
            return StressResult()

        result = StressResult(simulations=self.n_simulations)
        final_values = []
        max_drawdowns = []

        np.random.seed(42)  # Reproducible

        for _ in range(self.n_simulations):
            # Resample daily returns with replacement
            sim_returns = np.random.choice(daily_returns, size=self.n_days, replace=True)

            # Build simulated equity curve
            sim_equity = capital * np.cumprod(1 + sim_returns)

            final_values.append(sim_equity[-1])

            # Max drawdown in this simulation
            peak = np.maximum.accumulate(sim_equity)
            drawdowns = (peak - sim_equity) / peak
            max_drawdowns.append(np.max(drawdowns))

        final_values = np.array(final_values)
        max_drawdowns = np.array(max_drawdowns)
        final_returns = (final_values - capital) / capital

        # Statistics
        result.median_return = float(np.median(final_returns))
        result.mean_return = float(np.mean(final_returns))
        result.worst_5pct_return = float(np.percentile(final_returns, 5))
        result.worst_1pct_return = float(np.percentile(final_returns, 1))

        result.median_max_dd = float(np.median(max_drawdowns))
        result.worst_5pct_dd = float(np.percentile(max_drawdowns, 95))
        result.worst_1pct_dd = float(np.percentile(max_drawdowns, 99))

        result.prob_lose_10pct = float(np.mean(final_returns < -0.10))
        result.prob_lose_20pct = float(np.mean(final_returns < -0.20))
        result.prob_lose_30pct = float(np.mean(final_returns < -0.30))
        result.prob_positive = float(np.mean(final_returns > 0))

        # Value at Risk
        result.var_95 = float(np.percentile(final_returns, 5))
        result.cvar_95 = float(np.mean(final_returns[final_returns <= result.var_95]))

        return result

    def run_from_trade_returns(self, trade_pnls: List[float],
                               capital: float = None) -> StressResult:
        """
        Run Monte Carlo from individual trade P/L values.
        Randomizes trade order and frequency.
        """
        if len(trade_pnls) < 10:
            return StressResult()

        capital = capital or config.BACKTEST_INITIAL_CAPITAL
        returns = np.array(trade_pnls) / capital
        returns = returns[np.isfinite(returns)]

        result = StressResult(simulations=self.n_simulations)
        final_values = []
        max_drawdowns = []

        np.random.seed(42)

        trades_per_year = max(len(trade_pnls), 50)

        for _ in range(self.n_simulations):
            sim_returns = np.random.choice(returns, size=trades_per_year, replace=True)
            sim_equity = capital * np.cumprod(1 + sim_returns)
            final_values.append(sim_equity[-1])

            peak = np.maximum.accumulate(sim_equity)
            drawdowns = (peak - sim_equity) / peak
            max_drawdowns.append(np.max(drawdowns))

        final_values = np.array(final_values)
        max_drawdowns = np.array(max_drawdowns)
        final_returns = (final_values - capital) / capital

        result.median_return = float(np.median(final_returns))
        result.mean_return = float(np.mean(final_returns))
        result.worst_5pct_return = float(np.percentile(final_returns, 5))
        result.worst_1pct_return = float(np.percentile(final_returns, 1))
        result.median_max_dd = float(np.median(max_drawdowns))
        result.worst_5pct_dd = float(np.percentile(max_drawdowns, 95))
        result.worst_1pct_dd = float(np.percentile(max_drawdowns, 99))
        result.prob_lose_10pct = float(np.mean(final_returns < -0.10))
        result.prob_lose_20pct = float(np.mean(final_returns < -0.20))
        result.prob_lose_30pct = float(np.mean(final_returns < -0.30))
        result.prob_positive = float(np.mean(final_returns > 0))
        result.var_95 = float(np.percentile(final_returns, 5))
        result.cvar_95 = float(np.mean(final_returns[final_returns <= result.var_95]))

        return result

    def print_report(self, result: StressResult, title: str = "MONTE CARLO STRESS TEST"):
        """Pretty-print stress test results"""
        print(f"\n{'='*70}")
        print(f"🎲 {title}")
        print(f"   {result.simulations} simulations × {self.n_days} trading days")
        print(f"{'='*70}")
        print(f"  📈 Return Projections:")
        print(f"     Median:    {result.median_return:>+8.1%}")
        print(f"     Mean:      {result.mean_return:>+8.1%}")
        print(f"     Worst 5%:  {result.worst_5pct_return:>+8.1%}")
        print(f"     Worst 1%:  {result.worst_1pct_return:>+8.1%}")
        print(f"  📉 Drawdown Projections:")
        print(f"     Median Max DD:   {result.median_max_dd:>8.1%}")
        print(f"     Worst 5% DD:     {result.worst_5pct_dd:>8.1%}")
        print(f"     Worst 1% DD:     {result.worst_1pct_dd:>8.1%}")
        print(f"  ⚠️  Ruin Probabilities:")
        print(f"     P(lose >10%):    {result.prob_lose_10pct:>8.1%}")
        print(f"     P(lose >20%):    {result.prob_lose_20pct:>8.1%}")
        print(f"     P(lose >30%):    {result.prob_lose_30pct:>8.1%}")
        print(f"     P(positive):     {result.prob_positive:>8.1%}")
        print(f"  💀 Tail Risk:")
        print(f"     VaR 95%:         {result.var_95:>+8.1%}")
        print(f"     CVaR 95%:        {result.cvar_95:>+8.1%}")

        # Safety grade
        if result.worst_5pct_dd < 0.15 and result.prob_lose_20pct < 0.05:
            grade = "🟢 SAFE for live trading"
        elif result.worst_5pct_dd < 0.25 and result.prob_lose_20pct < 0.15:
            grade = "🟡 CAUTION — reduce position sizes"
        elif result.worst_5pct_dd < 0.35:
            grade = "🟠 RISKY — paper trade only"
        else:
            grade = "🔴 DANGEROUS — do NOT use live"
        print(f"\n  🏆 Safety Grade: {grade}")
        print(f"{'='*70}\n")