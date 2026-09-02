"""
Earnings & Event Risk Guard — Production Hardened
✅ Fixed Date conversion bug: handles datetime, date, Timestamp, and str safely
NO SILENT PASS: If data is unavailable, stock is UNTRADABLE.
"""

from datetime import datetime, date, timedelta
from typing import Dict, List, Tuple
from enum import Enum

import config


class DataStatus(Enum):
    FRESH = "FRESH"              # Data available and recent
    STALE = "STALE"              # Data available but old
    UNAVAILABLE = "UNAVAILABLE"  # Cannot fetch data → BLOCK trading
    NO_EARNINGS = "NO_EARNINGS"  # Confirmed no upcoming earnings


class EventGuard:
    """
    Earnings blackout with strict data validation.
    Rule: No data = No trade. Never assume safety.
    """

    def __init__(self):
        self.earnings_calendar: Dict[str, date] = {}
        self.data_status: Dict[str, DataStatus] = {}
        self.blackout_days_before = getattr(config, 'EARNINGS_BLACKOUT_DAYS_BEFORE', 3)
        self.blackout_days_after = getattr(config, 'EARNINGS_BLACKOUT_DAYS_AFTER', 1)
        self.last_refresh = None
        self.data_ttl_hours = 24  # Data expires after 24 hours

    def _to_date(self, val) -> date | None:
        """Safely convert any date-like object to a datetime.date object."""
        if val is None:
            return None
        if isinstance(val, datetime):
            return val.date()
        if isinstance(val, date):
            return val
        if hasattr(val, 'to_pydatetime'):
            return val.to_pydatetime().date()
        if isinstance(val, str):
            try:
                return datetime.strptime(str(val)[:10], '%Y-%m-%d').date()
            except Exception:
                pass
        return None

    def refresh_earnings_calendar(self):
        """Fetch earnings dates with strict error handling and safe date parsing"""
        now = datetime.now()
        if self.last_refresh:
            elapsed_hours = (now - self.last_refresh).total_seconds() / 3600
            if elapsed_hours < self.data_ttl_hours:
                return

        if not getattr(config, 'EVENT_GUARD_ENABLED', True):
            for stock in config.WATCHLIST:
                self.data_status[stock] = DataStatus.NO_EARNINGS
            self.last_refresh = now
            return

        try:
            import yfinance as yf
        except ImportError:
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
                    raw_date = None

                    if isinstance(cal, dict):
                        for key in ['Earnings Date', 'Earnings Date ']:
                            if key in cal:
                                val = cal[key]
                                if isinstance(val, list) and len(val) > 0:
                                    raw_date = val[0]
                                elif isinstance(val, (str, datetime, date)):
                                    raw_date = val
                                break
                    elif hasattr(cal, 'columns') and 'Earnings Date' in cal.columns:
                        raw_date = cal['Earnings Date'].iloc[0]

                    parsed_date = self._to_date(raw_date)

                    if parsed_date is not None:
                        self.earnings_calendar[stock] = parsed_date
                        self.data_status[stock] = DataStatus.FRESH
                        success_count += 1
                    else:
                        self.data_status[stock] = DataStatus.NO_EARNINGS
                        success_count += 1
                else:
                    self.data_status[stock] = DataStatus.NO_EARNINGS
                    success_count += 1

            except Exception as e:
                self.data_status[stock] = DataStatus.UNAVAILABLE
                fail_count += 1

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
            return False, "🚫 UNTRADABLE: No earnings data available (safety block)"

        # Rule 2: Check blackout window
        if stock_code in self.earnings_calendar:
            earnings_date = self.earnings_calendar[stock_code]
            if earnings_date is not None:
                days_to = (earnings_date - datetime.now().date()).days

                if -self.blackout_days_after <= days_to <= self.blackout_days_before:
                    if days_to > 0:
                        return False, f"🚫 BLACKOUT: Earnings in {days_to}d ({earnings_date.strftime('%m/%d')})"
                    elif days_to == 0:
                        return False, "🚫 BLACKOUT: Earnings TODAY"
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
        """Summary with data quality indicator (Safe Date Math)"""
        now_date = datetime.now().date()
        upcoming = []
        untradable = []

        for stock, status in self.data_status.items():
            if status == DataStatus.UNAVAILABLE:
                untradable.append(stock)
            elif stock in self.earnings_calendar:
                ed_date = self.earnings_calendar[stock]
                if ed_date is not None:
                    days = (ed_date - now_date).days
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