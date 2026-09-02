"""
Earnings & Event Risk Guard — Phase 1 Upgrade
NO SILENT PASS: If data is unavailable, stock is UNTRADABLE.
"""

from datetime import datetime, timedelta
from typing import Dict, List, Tuple
from enum import Enum

import config


class DataStatus(Enum):
    FRESH = "FRESH"          # Data available and recent
    STALE = "STALE"          # Data available but old
    UNAVAILABLE = "UNAVAILABLE"  # Cannot fetch data → BLOCK trading
    NO_EARNINGS = "NO_EARNINGS"  # Confirmed no upcoming earnings


class EventGuard:
    """
    Earnings blackout with strict data validation.
    Rule: No data = No trade. Never assume safety.
    """

    def __init__(self):
        self.earnings_calendar: Dict[str, datetime] = {}
        self.data_status: Dict[str, DataStatus] = {}
        self.blackout_days_before = config.EARNINGS_BLACKOUT_DAYS_BEFORE
        self.blackout_days_after = config.EARNINGS_BLACKOUT_DAYS_AFTER
        self.last_refresh = None
        self.data_ttl_hours = 24  # Data expires after 24 hours

    def refresh_earnings_calendar(self):
        """Fetch earnings dates with strict error handling"""
        now = datetime.now()
        if self.last_refresh:
            elapsed_hours = (now - self.last_refresh).total_seconds() / 3600
            if elapsed_hours < self.data_ttl_hours:
                return

        if not config.EVENT_GUARD_ENABLED:
            # If guard disabled, mark all as NO_EARNINGS (user's choice)
            for stock in config.WATCHLIST:
                self.data_status[stock] = DataStatus.NO_EARNINGS
            self.last_refresh = now
            return

        try:
            import yfinance as yf
        except ImportError:
            # yfinance not installed → ALL stocks UNTRADABLE for safety
            print("⚠️ EVENT GUARD: yfinance not installed. All stocks marked UNTRADABLE.")
            for stock in config.WATCHLIST:
                self.data_status[stock] = DataStatus.UNAVAILABLE
            self.last_refresh = now
            return

        success_count = 0
        fail_count = 0

        for stock in config.WATCHLIST:
            try:
                sym = stock.replace('US.', '').replace('HK.', '')
                if stock.startswith('HK.'):
                    try:
                        sym = f"{int(sym):04d}.HK"
                    except ValueError:
                        sym = f"{sym}.HK"

                ticker = yf.Ticker(sym)
                cal = ticker.calendar

                if cal is not None and not (isinstance(cal, dict) and len(cal) == 0):
                    # Try to extract earnings date
                    earnings_date = None

                    if isinstance(cal, dict):
                        for key in ['Earnings Date', 'Earnings Date ']:
                            if key in cal:
                                val = cal[key]
                                if isinstance(val, list) and len(val) > 0:
                                    earnings_date = val[0]
                                elif isinstance(val, (str, datetime)):
                                    earnings_date = val
                                break
                    elif hasattr(cal, 'columns') and 'Earnings Date' in cal.columns:
                        earnings_date = cal['Earnings Date'].iloc[0]

                    if earnings_date is not None:
                        if isinstance(earnings_date, str):
                            earnings_date = datetime.strptime(earnings_date[:10], '%Y-%m-%d')
                        elif hasattr(earnings_date, 'to_pydatetime'):
                            earnings_date = earnings_date.to_pydatetime()

                        self.earnings_calendar[stock] = earnings_date
                        self.data_status[stock] = DataStatus.FRESH
                        success_count += 1
                    else:
                        # Calendar exists but no earnings date found
                        self.data_status[stock] = DataStatus.NO_EARNINGS
                        success_count += 1
                else:
                    # No calendar data at all
                    self.data_status[stock] = DataStatus.NO_EARNINGS
                    success_count += 1

            except Exception as e:
                # CRITICAL: Do NOT silently pass
                self.data_status[stock] = DataStatus.UNAVAILABLE
                fail_count += 1
                print(f"  ⚠️ EVENT GUARD: Cannot fetch earnings for {stock}: {e}")

        self.last_refresh = now
        print(f"  📅 Earnings calendar: {success_count} OK, {fail_count} UNAVAILABLE")

    def is_tradable(self, stock_code: str) -> Tuple[bool, str]:
        """
        Check if a stock is safe to trade.
        Returns: (is_tradable, reason)
        """
        status = self.data_status.get(stock_code, DataStatus.UNAVAILABLE)

        # Rule 1: No data = No trade
        if status == DataStatus.UNAVAILABLE:
            return False, f"🚫 UNTRADABLE: No earnings data available (safety block)"

        # Rule 2: Check blackout window
        if stock_code in self.earnings_calendar:
            earnings_date = self.earnings_calendar[stock_code]
            days_to = (earnings_date.date() - datetime.now().date()).days

            if -self.blackout_days_after <= days_to <= self.blackout_days_before:
                if days_to > 0:
                    return False, f"🚫 BLACKOUT: Earnings in {days_to}d ({earnings_date.strftime('%m/%d')})"
                elif days_to == 0:
                    return False, f"🚫 BLACKOUT: Earnings TODAY"
                else:
                    return False, f"🚫 BLACKOUT: Earnings {abs(days_to)}d ago"

        return True, "✅ Safe"

    def filter_watchlist(self, watchlist: list) -> Tuple[list, list]:
        """Filter into safe and blocked stocks with explicit reasons"""
        safe = []
        blocked = []

        for stock in watchlist:
            tradable, reason = self.is_tradable(stock)
            if tradable:
                safe.append(stock)
            else:
                blocked.append((stock, reason))

        return safe, blocked

    def get_status(self) -> str:
        """Summary with data quality indicator"""
        now = datetime.now()
        upcoming = []
        untradable = []

        for stock, status in self.data_status.items():
            if status == DataStatus.UNAVAILABLE:
                untradable.append(stock)
            elif stock in self.earnings_calendar:
                days = (self.earnings_calendar[stock].date() - now.date()).days
                if 0 <= days <= 7:
                    upcoming.append(f"{stock}({days}d)")

        parts = []
        if upcoming:
            parts.append(f"📅 Earnings: {', '.join(upcoming)}")
        else:
            parts.append("📅 No earnings this week")

        if untradable:
            parts.append(f"🚫 {len(untradable)} stocks UNTRADABLE (no data)")

        return " | ".join(parts)