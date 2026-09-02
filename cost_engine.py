"""
Unified Cost Engine — Phase 1
Single source of truth for ALL trading cost calculations.
Used by both backtest_engine.py AND risk_manager.py to prevent
the "backtest says profit, live says loss" disaster.
"""

import config


class CostEngine:
    """
    Centralized trading cost calculator.
    Every module MUST use this — no duplicate cost logic anywhere.
    """

    @staticmethod
    def calculate_round_trip_cost(stock: str, price: float, qty: int) -> dict:
        """
        Calculate full round-trip cost (buy + sell) for a position.
        Returns detailed breakdown.
        """
        if price <= 0 or qty <= 0:
            return {"total": 0, "buy": 0, "sell": 0, "slippage": 0, "detail": {}}

        if stock.startswith("HK."):
            return CostEngine._hk_cost(price, qty)
        else:
            return CostEngine._us_cost(price, qty)

    @staticmethod
    def _hk_cost(price: float, qty: int) -> dict:
        """Hong Kong stock costs (round-trip)"""
        value = price * qty

        # Buy-side
        buy_stamp = value * config.HK_STAMP_DUTY
        buy_comm = max(value * config.HK_COMMISSION, 3.0)  # Min HK$3
        buy_platform = config.HK_PLATFORM_FEE
        buy_exchange = value * config.HK_EXCHANGE_FEE
        buy_settlement = value * config.HK_SETTLEMENT_FEE
        buy_slippage = value * config.SLIPPAGE_PCT_HK
        buy_total = buy_stamp + buy_comm + buy_platform + buy_exchange + buy_settlement + buy_slippage

        # Sell-side (same structure)
        sell_stamp = value * config.HK_STAMP_DUTY
        sell_comm = max(value * config.HK_COMMISSION, 3.0)
        sell_platform = config.HK_PLATFORM_FEE
        sell_exchange = value * config.HK_EXCHANGE_FEE
        sell_settlement = value * config.HK_SETTLEMENT_FEE
        sell_slippage = value * config.SLIPPAGE_PCT_HK
        sell_total = sell_stamp + sell_comm + sell_platform + sell_exchange + sell_settlement + sell_slippage

        total = buy_total + sell_total

        return {
            "total": round(total, 2),
            "buy": round(buy_total, 2),
            "sell": round(sell_total, 2),
            "slippage": round(buy_slippage + sell_slippage, 2),
            "pct_of_value": round(total / value * 100, 3) if value > 0 else 0,
            "detail": {
                "stamp_duty": round(buy_stamp + sell_stamp, 2),
                "commission": round(buy_comm + sell_comm, 2),
                "platform": round(buy_platform + sell_platform, 2),
                "exchange": round(buy_exchange + sell_exchange, 2),
                "settlement": round(buy_settlement + sell_settlement, 2),
                "slippage": round(buy_slippage + sell_slippage, 2),
            }
        }

    @staticmethod
    def _us_cost(price: float, qty: int) -> dict:
        """US stock costs (round-trip)"""
        value = price * qty

        # Buy-side
        buy_comm = config.US_COMMISSION * qty
        buy_platform = config.US_PLATFORM_FEE
        buy_slippage = value * config.SLIPPAGE_PCT_US
        buy_total = buy_comm + buy_platform + buy_slippage

        # Sell-side
        sell_comm = config.US_COMMISSION * qty
        sell_platform = config.US_PLATFORM_FEE
        sell_sec = value * config.US_SEC_FEE
        sell_taf = min(qty * config.US_TAF_FEE, 7.27) if hasattr(config, 'US_TAF_FEE') else 0
        sell_slippage = value * config.SLIPPAGE_PCT_US
        sell_total = sell_comm + sell_platform + sell_sec + sell_taf + sell_slippage

        total = buy_total + sell_total

        return {
            "total": round(total, 2),
            "buy": round(buy_total, 2),
            "sell": round(sell_total, 2),
            "slippage": round(buy_slippage + sell_slippage, 2),
            "pct_of_value": round(total / value * 100, 3) if value > 0 else 0,
            "detail": {
                "commission": round(buy_comm + sell_comm, 2),
                "platform": round(buy_platform + sell_platform, 2),
                "sec_fee": round(sell_sec, 2),
                "slippage": round(buy_slippage + sell_slippage, 2),
            }
        }

    @staticmethod
    def get_min_profit_threshold(stock: str, price: float, qty: int) -> float:
        """
        Minimum price increase needed just to break even after costs.
        If stock doesn't move at least this much, you LOSE money.
        """
        costs = CostEngine.calculate_round_trip_cost(stock, price, qty)
        if qty <= 0:
            return 0
        return round(costs["total"] / qty, 4)

    @staticmethod
    def net_pnl(stock: str, entry_price: float, exit_price: float, qty: int) -> float:
        """Calculate true P/L after ALL costs"""
        gross = (exit_price - entry_price) * qty
        costs = CostEngine.calculate_round_trip_cost(stock, entry_price, qty)
        return round(gross - costs["total"], 2)