"""24/7 Dual-Market Scheduler — Updated with 2025-2026 Holidays"""

from datetime import datetime
from enum import Enum
import pytz
import config


class MarketSession(Enum):
    US_REGULAR = "🟢 US Regular (9:30-16:00 ET)"
    US_PREMARKET = "🌅 US Pre-Market (4:00-9:30 ET)"
    US_AFTERHOURS = "🌙 US After-Hours (16:00-20:00 ET)"
    HK_REGULAR = "🟢 HK Regular (9:30-12:00, 13:00-16:00 HKT)"
    HK_PREMARKET = "🌅 HK Pre-Market (8:00-9:30 HKT)"
    US_CLOSED = "🔴 US Closed"
    HK_CLOSED = "🔴 HK Closed"
    WEEKEND = "📅 Weekend"
    HOLIDAY = "🎉 Holiday"


class DualMarketScheduler:
    def __init__(self):
        self.et_tz = pytz.timezone('US/Eastern')
        self.hkt_tz = pytz.timezone('Asia/Hong_Kong')
        self.last_date = None  # Track date changes for daily reset

        # ✅ FIXED: Complete 2025-2026 US holidays
        self.us_holidays = [
            # 2025
            "2025-01-01", "2025-01-20", "2025-02-17", "2025-04-18",
            "2025-05-26", "2025-06-19", "2025-07-04", "2025-09-01",
            "2025-11-27", "2025-12-25",
            # 2026
            "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03",
            "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
            "2026-11-26", "2026-12-25",
        ]

        # HK holidays 2025-2026
        self.hk_holidays = [
            "2025-01-01", "2025-01-29", "2025-01-30", "2025-01-31",
            "2025-04-04", "2025-04-18", "2025-04-21", "2025-05-01",
            "2025-05-05", "2025-06-02", "2025-07-01", "2025-10-01",
            "2025-10-07", "2025-12-25", "2025-12-26",
            "2026-01-01", "2026-02-17", "2026-02-18", "2026-02-19",
            "2026-04-03", "2026-04-06", "2026-05-01", "2026-05-24",
            "2026-06-19", "2026-07-01", "2026-10-01", "2026-10-26",
            "2026-12-25", "2026-12-26",
        ]

    def get_us_session(self) -> MarketSession:
        now = datetime.now(self.et_tz)
        weekday = now.weekday()
        date_str = now.strftime('%Y-%m-%d')
        hour = now.hour + now.minute / 60.0

        if weekday >= 5:
            return MarketSession.WEEKEND
        if date_str in self.us_holidays:
            return MarketSession.HOLIDAY
        if 4.0 <= hour < 9.5:
            return MarketSession.US_PREMARKET
        if 9.5 <= hour < 16.0:
            return MarketSession.US_REGULAR
        if 16.0 <= hour < 20.0:
            return MarketSession.US_AFTERHOURS
        return MarketSession.US_CLOSED

    def get_hk_session(self) -> MarketSession:
        now = datetime.now(self.hkt_tz)
        weekday = now.weekday()
        date_str = now.strftime('%Y-%m-%d')
        hour = now.hour + now.minute / 60.0

        if weekday >= 5:
            return MarketSession.WEEKEND
        if date_str in self.hk_holidays:
            return MarketSession.HOLIDAY
        if 8.0 <= hour < 9.5:
            return MarketSession.HK_PREMARKET
        if (9.5 <= hour < 12.0) or (13.0 <= hour < 16.0):
            return MarketSession.HK_REGULAR
        return MarketSession.HK_CLOSED

    def get_active_markets(self) -> list:
        markets = []
        us = self.get_us_session()
        hk = self.get_hk_session()

        if config.ENABLE_US_MARKET and us in [
            MarketSession.US_REGULAR, MarketSession.US_PREMARKET,
            MarketSession.US_AFTERHOURS
        ]:
            markets.append('US')
        if config.ENABLE_HK_MARKET and hk in [
            MarketSession.HK_REGULAR, MarketSession.HK_PREMARKET
        ]:
            markets.append('HK')
        return markets

    def get_active_watchlist(self) -> list:
        active = self.get_active_markets()
        wl = []
        if 'US' in active:
            wl.extend(config.US_WATCHLIST)
        if 'HK' in active:
            wl.extend(config.HK_WATCHLIST)
        return wl

    def should_trade(self) -> bool:
        return len(self.get_active_markets()) > 0

    def is_afterhours(self) -> bool:
        """Check if currently in thin-liquidity after-hours"""
        return self.get_us_session() == MarketSession.US_AFTERHOURS

    def get_scan_interval(self) -> int:
        if self.should_trade():
            return config.SCAN_INTERVAL_ACTIVE
        return config.SCAN_INTERVAL_CLOSED

    def check_date_reset(self) -> bool:
        """
        ✅ FIX #3: Detect date change and trigger daily reset.
        Returns True if a new trading day has started.
        """
        now_hkt = datetime.now(self.hkt_tz)
        today = now_hkt.date()
        if self.last_date is None:
            self.last_date = today
            return True  # First run
        if today != self.last_date:
            self.last_date = today
            return True  # New day detected
        return False

    def get_session_summary(self) -> str:
        now_et = datetime.now(self.et_tz)
        now_hkt = datetime.now(self.hkt_tz)
        us = self.get_us_session()
        hk = self.get_hk_session()
        active = self.get_active_markets()
        return (
            f"🗽 US: {us.value:35s} ({now_et.strftime('%H:%M ET')}) | "
            f"🇭🇰 HK: {hk.value:45s} ({now_hkt.strftime('%H:%M HKT')}) | "
            f"📊 Active: {', '.join(active) if active else 'NONE':15s}"
        )