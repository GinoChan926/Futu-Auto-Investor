"""
Telegram Alert Manager — Phase 2
Real-time notifications for trades, stop-losses, circuit breakers.
"""

import json
import os
from datetime import datetime
from typing import Optional

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

import config


class AlertManager:
    """
    Sends alerts via Telegram bot.
    Falls back to console logging if Telegram is not configured.
    """

    def __init__(self):
        self.bot_token = getattr(config, 'TELEGRAM_BOT_TOKEN', '')
        self.chat_id = getattr(config, 'TELEGRAM_CHAT_ID', '')
        self.enabled = bool(self.bot_token and self.chat_id and REQUESTS_AVAILABLE)
        self.alert_log_file = "alert_log.json"
        self.daily_alert_count = 0
        self.max_daily_alerts = 100  # Prevent spam

    def _send_telegram(self, message: str, priority: str = "INFO") -> bool:
        """Send message via Telegram Bot API"""
        if not self.enabled or self.daily_alert_count >= self.max_daily_alerts:
            return False

        # Add priority emoji
        emoji_map = {
            "CRITICAL": "🚨", "WARNING": "⚠️", "TRADE": "💰",
            "INFO": "ℹ️", "SUCCESS": "✅", "DAILY": "📊",
        }
        emoji = emoji_map.get(priority, "ℹ️")
        full_msg = f"{emoji} [{priority}] {message}"

        try:
            url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": full_msg,
                "parse_mode": "HTML",
            }
            resp = requests.post(url, json=payload, timeout=5)
            if resp.status_code == 200:
                self.daily_alert_count += 1
                self._log_alert(message, priority)
                return True
        except Exception:
            pass

        return False

    def _log_alert(self, message: str, priority: str):
        """Persist alerts to local file"""
        entry = {
            "timestamp": datetime.now().isoformat(),
            "priority": priority,
            "message": message,
        }
        alerts = []
        if os.path.exists(self.alert_log_file):
            try:
                with open(self.alert_log_file, 'r') as f:
                    alerts = json.load(f)
            except Exception:
                pass
        alerts.append(entry)
        # Keep last 500
        with open(self.alert_log_file, 'w') as f:
            json.dump(alerts[-500:], f, indent=2)

    def alert(self, message: str, priority: str = "INFO"):
        """Send alert (Telegram + console)"""
        print(f"  {'🚨' if priority == 'CRITICAL' else '📢'} [{priority}] {message}")
        self._send_telegram(message, priority)

    def alert_trade(self, stock: str, action: str, qty: int,
                    price: float, strategy: str):
        """Alert on trade execution"""
        msg = (f"<b>{action}</b> {qty}x {stock} @ ${price:.2f}\n"
               f"Strategy: {strategy} | Value: ${qty*price:,.2f}")
        self.alert(msg, "TRADE")

    def alert_stop_loss(self, stock: str, pl_pct: float, reason: str):
        """Alert on stop-loss trigger"""
        msg = (f"STOP-LOSS triggered on <b>{stock}</b>\n"
               f"P/L: {pl_pct:+.1%} | Reason: {reason}")
        self.alert(msg, "CRITICAL")

    def alert_circuit_breaker(self, level: str, reason: str):
        """Alert on circuit breaker activation"""
        msg = f"CIRCUIT BREAKER [{level}]: {reason}\nALL TRADING HALTED"
        self.alert(msg, "CRITICAL")

    def alert_regime_change(self, market: str, old_regime: str, new_regime: str):
        """Alert on market regime change"""
        msg = f"Regime change {market}: {old_regime} → {new_regime}"
        self.alert(msg, "WARNING")

    def alert_daily_summary(self, total_trades: int, total_pnl: float,
                            win_rate: float, max_dd: float):
        """End-of-day summary"""
        msg = (f"<b>Daily Summary</b>\n"
               f"Trades: {total_trades} | P/L: ${total_pnl:+,.2f}\n"
               f"Win Rate: {win_rate:.1%} | Max DD: {max_dd:.1%}")
        self.alert(msg, "DAILY")