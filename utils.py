"""
Utility Functions: Logging, Formatting, Trade Journal
"""

import logging
from datetime import datetime
import json
import os


def setup_logger(name="futu_investor", log_file="trading.log"):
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
    """Safely convert any value to float"""
    if val is None or val == 'N/A' or val == '':
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def format_currency(amount) -> str:
    """Safely format any value as currency string"""
    if amount is None or amount == 'N/A' or amount == '':
        return "$0.00"
    try:
        return f"${float(amount):,.2f}"
    except (ValueError, TypeError):
        return "$0.00"


def log_trade(stock_code, action, price, quantity, reason, file="trade_log.json"):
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


def summarize_trade_log(file="trade_log.json") -> dict:
    """Aggregate trade log into daily P/L and execution statistics."""
    if not os.path.exists(file):
        return {
            'total_trades': 0,
            'wins': 0,
            'losses': 0,
            'win_rate': 0.0,
            'net_pnl': 0.0,
            'gross_turnover': 0.0,
            'symbols': [],
        }

    try:
        with open(file, 'r') as f:
            trades = json.load(f)
    except Exception:
        return {
            'total_trades': 0,
            'wins': 0,
            'losses': 0,
            'win_rate': 0.0,
            'net_pnl': 0.0,
            'gross_turnover': 0.0,
            'symbols': [],
        }

    if not trades:
        return {
            'total_trades': 0,
            'wins': 0,
            'losses': 0,
            'win_rate': 0.0,
            'net_pnl': 0.0,
            'gross_turnover': 0.0,
            'symbols': [],
        }

    positions = {}
    net_pnl = 0.0
    gross_turnover = 0.0
    symbols = set()
    trade_count = 0

    for trade in sorted(trades, key=lambda x: x.get('timestamp', '')):
        stock = trade.get('stock', 'UNKNOWN')
        action = str(trade.get('action', '')).upper()
        quantity = int(trade.get('quantity', 0) or 0)
        price = safe_float(trade.get('price', 0), 0.0)
        symbols.add(stock)

        if action == 'BUY':
            positions.setdefault(stock, {'qty': 0, 'cost_basis': 0.0})
            positions[stock]['qty'] += quantity
            positions[stock]['cost_basis'] += quantity * price
            gross_turnover += quantity * price
            trade_count += 1
        elif action == 'SELL':
            if stock not in positions:
                continue
            pos = positions[stock]
            if pos['qty'] <= 0:
                continue
            sell_qty = min(quantity, pos['qty'])
            avg_cost = pos['cost_basis'] / pos['qty'] if pos['qty'] > 0 else 0.0
            pnl = (price - avg_cost) * sell_qty
            net_pnl += pnl
            if pnl > 0:
                pass
            gross_turnover += quantity * price
            trade_count += 1
            pos['qty'] -= sell_qty
            pos['cost_basis'] -= avg_cost * sell_qty

    total_sells = sum(1 for t in trades if str(t.get('action', '')).upper() == 'SELL')
    total_buys = sum(1 for t in trades if str(t.get('action', '')).upper() == 'BUY')
    wins = 0
    losses = 0
    realized_trades = []

    # Re-scan for realized P/L by matching buy/sell pairs per stock
    stock_positions = {}
    for trade in sorted(trades, key=lambda x: x.get('timestamp', '')):
        stock = trade.get('stock', 'UNKNOWN')
        action = str(trade.get('action', '')).upper()
        qty = int(trade.get('quantity', 0) or 0)
        price = safe_float(trade.get('price', 0), 0.0)

        if action == 'BUY':
            stock_positions.setdefault(stock, {'qty': 0, 'cost_basis': 0.0})
            stock_positions[stock]['qty'] += qty
            stock_positions[stock]['cost_basis'] += qty * price
        elif action == 'SELL':
            pos = stock_positions.get(stock)
            if not pos or pos['qty'] <= 0:
                continue
            sell_qty = min(qty, pos['qty'])
            avg_cost = (pos['cost_basis'] / pos['qty']) if pos['qty'] > 0 else 0.0
            pnl = (price - avg_cost) * sell_qty
            realized_trades.append(pnl)
            if pnl >= 0:
                wins += 1
            else:
                losses += 1
            pos['qty'] -= sell_qty
            pos['cost_basis'] -= avg_cost * sell_qty

    win_rate = (wins / max(1, wins + losses)) if (wins + losses) else 0.0
    return {
        'total_trades': trade_count,
        'wins': wins,
        'losses': losses,
        'win_rate': win_rate,
        'net_pnl': round(net_pnl, 2),
        'gross_turnover': round(gross_turnover, 2),
        'symbols': sorted(symbols),
        'buys': total_buys,
        'sells': total_sells,
    }


def print_daily_trade_summary(file="trade_log.json"):
    """Print a clean daily operating summary for the trading journal."""
    summary = summarize_trade_log(file)
    print("\n" + "=" * 70)
    print("📈 DAILY PERFORMANCE REPORT")
    print("=" * 70)
    print(f"  Total trades:      {summary['total_trades']}")
    print(f"  Buy orders:        {summary.get('buys', 0)}")
    print(f"  Sell orders:       {summary.get('sells', 0)}")
    print(f"  Win rate:          {summary['win_rate']:.1%}")
    print(f"  Net P/L:           {format_currency(summary['net_pnl'])}")
    print(f"  Gross turnover:    {format_currency(summary['gross_turnover'])}")
    if summary['symbols']:
        print(f"  Active symbols:    {', '.join(summary['symbols'])}")
    else:
        print("  Active symbols:    None")
    print("=" * 70)


def to_yahoo_symbol(ticker_symbol: str) -> str:
    """Convert internal ticker formats to Yahoo Finance symbols.

    Examples:
      - 'US.AAPL' -> 'AAPL'
      - 'HK.00700' -> '0700.HK' (Yahoo expects zero-padded 4-digit HK codes)
      - '0700.HK'  -> '0700.HK' (unchanged)
    """
    s = str(ticker_symbol or '').strip().upper()
    if not s:
        return ''
    if s.startswith('US.'):
        return s.replace('US.', '')
    if s.startswith('HK.'):
        cleaned = s.replace('HK.', '')
        try:
            num = int(cleaned)
            return f"{num:04d}.HK"
        except Exception:
            return f"{cleaned}.HK"
    # Already maybe in Yahoo or plain symbol
    if s.endswith('.HK') or s.endswith('.HKX'):
        return s
    if '.' in s:
        return s
    return s


def print_portfolio_summary(positions_df, account_info):
    print("\n" + "=" * 60)
    print("📊 PORTFOLIO SUMMARY")
    print("=" * 60)

    if account_info:
        total = account_info.get('total_assets', account_info.get('total_asset', 0))
        cash = account_info.get('cash', 0)
        mkt = account_info.get('market_val', 0)
        pl = account_info.get('unrealized_pl', account_info.get('pl_val', 0))
        print(f"  💰 Total Assets:   {format_currency(total)}")
        print(f"  💵 Cash:           {format_currency(cash)}")
        print(f"  📈 Market Value:   {format_currency(mkt)}")
        print(f"  📊 P/L:            {format_currency(pl)}")

    if positions_df is not None and not positions_df.empty:
        print(f"\n  📋 Positions ({len(positions_df)}):")
        print("-" * 60)
        for _, pos in positions_df.iterrows():
            code = str(pos.get('code', 'N/A'))
            qty = safe_float(pos.get('qty', 0))
            cost = safe_float(pos.get('cost_price', 0))
            price = safe_float(pos.get('nominal_price', pos.get('last_price', 0)))
            pl = safe_float(pos.get('pl_val', 0))
            print(f"    {code:20s} | Qty: {qty:>5.0f} | "
                  f"Cost: {format_currency(cost):>10s} | "
                  f"Now: {format_currency(price):>10s} | "
                  f"P/L: {format_currency(pl):>10s}")
    else:
        print("\n  No positions")
    print("=" * 60)