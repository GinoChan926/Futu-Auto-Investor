"""Utility functions"""

import logging
from datetime import datetime
import json
import os


def setup_logger(name="futu_investor", log_file="trading.log"):
    """Set up logging"""
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)

    # 避免重複 addHandler 導致重覆印 log
    if not logger.handlers:
        # File handler
        fh = logging.FileHandler(log_file)
        fh.setLevel(logging.DEBUG)

        # Console handler
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO)

        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )
        fh.setFormatter(formatter)
        ch.setFormatter(formatter)

        logger.addHandler(fh)
        logger.addHandler(ch)

    return logger


def log_trade(stock_code, action, price, quantity, reason, file="trade_log.json"):
    """Log a trade to a JSON file"""
    trade = {
        'timestamp': datetime.now().isoformat(),
        'stock': stock_code,
        'action': action,
        'price': price,
        'quantity': quantity,
        'total_value': price * quantity,
        'reason': reason,
    }

    trades = []
    if os.path.exists(file):
        try:
            with open(file, 'r') as f:
                trades = json.load(f)
        except Exception:
            trades = []

    trades.append(trade)

    with open(file, 'w') as f:
        json.dump(trades, f, indent=2)

    return trade


def format_currency(amount) -> str:
    """Safely format any number/string as currency"""
    if amount is None or amount == 'N/A' or amount == '':
        return "$0.00"
    try:
        val = float(amount)
        return f"${val:,.2f}"
    except (ValueError, TypeError):
        return f"${0.00:,.2f}"


def safe_float(val, default=0.0) -> float:
    """Safely convert value to float"""
    if val is None or val == 'N/A' or val == '':
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def print_portfolio_summary(positions_df, account_info):
    """Pretty print portfolio summary"""
    print("\n" + "=" * 60)
    print("📊 PORTFOLIO SUMMARY")
    print("=" * 60)

    if account_info:
        # 富途模擬盤/真實盤嘅欄位名稱兼容處理
        total_assets = account_info.get('total_assets', account_info.get('total_asset', 0))
        cash = account_info.get('cash', 0)
        market_val = account_info.get('market_val', 0)
        unrealized_pl = account_info.get('unrealized_pl', account_info.get('pl_val', 0))

        print(f"  💰 Total Assets:   {format_currency(total_assets)}")
        print(f"  💵 Cash:           {format_currency(cash)}")
        print(f"  📈 Market Value:   {format_currency(market_val)}")
        print(f"  📊 P/L:            {format_currency(unrealized_pl)}")

    if positions_df is not None and not positions_df.empty:
        print(f"\n  📋 Positions ({len(positions_df)}):")
        print("-" * 60)
        for _, pos in positions_df.iterrows():
            code = str(pos.get('code', 'N/A'))
            qty = safe_float(pos.get('qty', 0))
            cost = safe_float(pos.get('cost_price', 0))
            price = safe_float(pos.get('nominal_price', pos.get('last_price', 0)))
            pl = safe_float(pos.get('pl_val', 0))

            print(f"    {code:12s} | "
                  f"Qty: {qty:>6.0f} | "
                  f"Cost: {format_currency(cost):>10s} | "
                  f"Current: {format_currency(price):>10s} | "
                  f"P/L: {format_currency(pl):>10s}")
    else:
        print("\n  No positions (現時沒有持倉)")
    print("=" * 60)