"""Utility functions"""

import logging
import json
import os
from datetime import datetime


def setup_logger(name="auto_investor", log_file="trading.log"):
    """Setup logging"""
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)
    if not logger.handlers:
        fh = logging.FileHandler(log_file)
        fh.setLevel(logging.DEBUG)
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO)
        fmt = logging.Formatter('%(asctime)s | %(message)s', datefmt='%H:%M:%S')
        fh.setFormatter(fmt)
        ch.setFormatter(fmt)
        logger.addHandler(fh)
        logger.addHandler(ch)
    return logger


def safe_float(val, default=0.0) -> float:
    """Safe float conversion"""
    if val is None or val == 'N/A' or val == '':
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def format_currency(amount) -> str:
    """Format currency"""
    try:
        return f"${float(amount):,.2f}"
    except:
        return "$0.00"


def log_trade(stock_code, action, price, quantity, reason, file="trade_log.json"):
    """Log trade to JSON file"""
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
        except:
            trades = []
    trades.append(trade)
    with open(file, 'w') as f:
        json.dump(trades, f, indent=2)


def print_portfolio_summary(positions_df, account_info):
    """Print portfolio summary"""
    print("\n" + "="*60)
    print("📊 PORTFOLIO")
    print("="*60)

    if account_info:
        total = safe_float(account_info.get('total_assets', 0))
        cash = safe_float(account_info.get('cash', 0))
        mkt = safe_float(account_info.get('market_val', 0))
        print(f"  💰 Total: {format_currency(total)}")
        print(f"  💵 Cash:  {format_currency(cash)}")
        print(f"  📈 Value: {format_currency(mkt)}")

    if positions_df is not None and not positions_df.empty:
        print(f"\n  📋 Positions ({len(positions_df)}):")
        for _, pos in positions_df.iterrows():
            code = str(pos.get('code', 'N/A'))
            qty = safe_float(pos.get('qty', 0))
            price = safe_float(pos.get('nominal_price', 0))
            pl = (price - safe_float(pos.get('cost_price', 0))) * qty
            print(f"    {code:15s} x{qty:5.0f} @ {format_currency(price):10s} | P/L: {format_currency(pl)}")
    print("="*60)