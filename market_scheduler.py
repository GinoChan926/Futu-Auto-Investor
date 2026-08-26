"""
24/7 Market Session Scheduler
智能市場時段偵測 — 自動判斷而家係開市/收市/盤前/週末
"""

import time
from datetime import datetime, timedelta
from enum import Enum
import pytz
import config


class MarketSession(Enum):
    PREMARKET = "🌅 盤前交易 (Pre-Market)"
    REGULAR = "🟢 正常交易 (Regular Hours)"
    AFTERHOURS = "🌙 盤後交易 (After-Hours)"
    CLOSED = "🔴 休市 (Market Closed)"
    WEEKEND = "📅 週末 (Weekend)"
    HOLIDAY = "🎉 假期 (Holiday)"


class MarketScheduler:
    def __init__(self):
        # 美股時區 (Eastern Time)
        self.et_tz = pytz.timezone('US/Eastern')
        self.hkt_tz = pytz.timezone('Asia/Hong_Kong')

        # 2025-2026 美股假期 (簡化版)
        self.us_holidays = [
            "2025-01-01", "2025-01-20", "2025-02-17",
            "2025-04-18", "2025-05-26", "2025-06-19",
            "2025-07-04", "2025-09-01", "2025-11-27",
            "2025-12-25",
            "2026-01-01", "2026-01-19", "2026-02-16",
            "2026-04-03", "2026-05-25", "2026-06-19",
            "2026-07-03", "2026-09-07", "2026-11-26",
            "2026-12-25",
        ]

    def get_current_session(self) -> MarketSession:
        """判斷而家美股處於咩時段"""
        now_et = datetime.now(self.et_tz)
        weekday = now_et.weekday()  # 0=Mon, 6=Sun
        date_str = now_et.strftime('%Y-%m-%d')
        hour = now_et.hour + now_et.minute / 60.0

        # 週末
        if weekday >= 5:
            return MarketSession.WEEKEND

        # 假期
        if date_str in self.us_holidays:
            return MarketSession.HOLIDAY

        # 美股時段 (Eastern Time)
        # Pre-market: 4:00 - 9:30 ET
        # Regular:    9:30 - 16:00 ET
        # After-hours: 16:00 - 20:00 ET
        if 4.0 <= hour < 9.5:
            return MarketSession.PREMARKET
        elif 9.5 <= hour < 16.0:
            return MarketSession.REGULAR
        elif 16.0 <= hour < 20.0:
            return MarketSession.AFTERHOURS
        else:
            return MarketSession.CLOSED

    def get_scan_interval(self) -> int:
        """根據時段返回掃描間隔"""
        session = self.get_current_session()
        if session == MarketSession.REGULAR:
            return config.SCAN_INTERVAL_ACTIVE
        elif session in [MarketSession.PREMARKET, MarketSession.AFTERHOURS]:
            return config.SCAN_INTERVAL_PREMARKET
        else:
            return config.SCAN_INTERVAL_CLOSED

    def should_trade(self) -> bool:
        """判斷而家應唔應該落盤"""
        session = self.get_current_session()
        # 只有正常交易時段先落盤（盤前盤後流動性差，新手唔好掂）
        return session == MarketSession.REGULAR

    def should_analyze(self) -> bool:
        """判斷而家應唔應該分析（盤前都可以分析）"""
        session = self.get_current_session()
        return session in [
            MarketSession.REGULAR,
            MarketSession.PREMARKET,
            MarketSession.AFTERHOURS,
        ]

    def get_session_info(self) -> str:
        """返回當前時段資訊"""
        session = self.get_current_session()
        now_et = datetime.now(self.et_tz)
        now_hkt = datetime.now(self.hkt_tz)

        return (
            f"{session.value}\n"
            f"  🕐 紐約時間: {now_et.strftime('%Y-%m-%d %H:%M:%S')} ET\n"
            f"  🕐 香港時間: {now_hkt.strftime('%Y-%m-%d %H:%M:%S')} HKT\n"
            f"  ⏱️  掃描間隔: {self.get_scan_interval()} 秒\n"
            f"  📊 可以分析: {'✅' if self.should_analyze() else '❌'}\n"
            f"  💰 可以落盤: {'✅' if self.should_trade() else '❌'}"
        )

    def wait_until_next_session(self):
        """等到下一個交易時段（智能休眠）"""
        session = self.get_current_session()
        if session in [MarketSession.WEEKEND, MarketSession.HOLIDAY, MarketSession.CLOSED]:
            print(f"\n💤 {session.value} — 進入智能休眠模式")
            print(f"   程式會每 {config.SCAN_INTERVAL_CLOSED} 秒檢查一次")