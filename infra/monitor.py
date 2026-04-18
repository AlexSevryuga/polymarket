"""
monitor.py — уведомления в Telegram/Discord.
"""
import asyncio
import logging
from typing import Optional
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class Notification:
    """Уведомление для отправки."""
    message: str
    level: str  # "info", "warning", "error", "critical"
    strategy: Optional[str] = None
    market_id: Optional[str] = None


class TelegramMonitor:
    """
    Отправляет уведомления в Telegram.
    """

    def __init__(self, bot_token: str, chat_id: str):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self._api_url = f"https://api.telegram.org/bot{bot_token}"

    async def send(self, message: str) -> bool:
        """Отправляет сообщение."""
        import aiohttp

        url = f"{self._api_url}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": message,
            "parse_mode": "HTML"
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload) as resp:
                    return resp.status == 200
        except Exception as e:
            logger.error(f"Telegram send failed: {e}")
            return False

    async def notify(self, notification: Notification) -> None:
        """Отправляет уведомление."""
        # Форматируем сообщение
        level_emoji = {
            "info": "ℹ️",
            "warning": "⚠️",
            "error": "❌",
            "critical": "🚨"
        }

        emoji = level_emoji.get(notification.level, "ℹ️")
        parts = [f"{emoji} <b>{notification.level.upper()}</b>"]

        if notification.strategy:
            parts.append(f"[{notification.strategy}]")
        if notification.market_id:
            parts.append(f"Market: {notification.market_id}")

        parts.append(f"\n{notification.message}")

        message = " ".join(parts)
        await self.send(message)


class DiscordMonitor:
    """
    Отправляет уведомления в Discord webhook.
    """

    def __init__(self, webhook_url: str):
        self.webhook_url = webhook_url

    async def send(self, message: str, level: str = "info") -> bool:
        """Отправляет сообщение в Discord webhook."""
        import aiohttp

        color_map = {
            "info": 3447003,      # синий
            "warning": 16776960,  # жёлтый
            "error": 15158332,    # красный
            "critical": 10038562  # тёмно-красный
        }

        payload = {
            "embeds": [{
                "title": level.upper(),
                "description": message,
                "color": color_map.get(level, 3447003)
            }]
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(self.webhook_url, json=payload) as resp:
                    return resp.status in (200, 204)
        except Exception as e:
            logger.error(f"Discord send failed: {e}")
            return False


class Monitor:
    """
    Агрегирует все системы мониторинга.
    """

    def __init__(self):
        self._telegram: Optional[TelegramMonitor] = None
        self._discord: Optional[DiscordMonitor] = None

    def setup_telegram(self, bot_token: str, chat_id: str) -> None:
        self._telegram = TelegramMonitor(bot_token, chat_id)
        logger.info("Telegram monitor configured")

    def setup_discord(self, webhook_url: str) -> None:
        self._discord = DiscordMonitor(webhook_url)
        logger.info("Discord monitor configured")

    async def notify(self, notification: Notification) -> None:
        """Отправляет во все каналы."""
        if self._telegram:
            try:
                await self._telegram.notify(notification)
            except Exception as e:
                logger.error(f"Telegram notify failed: {e}")

        if self._discord:
            try:
                await self._discord.send(notification.message, notification.level)
            except Exception as e:
                logger.error(f"Discord notify failed: {e}")

    async def notify_trade(self, strategy: str, market_id: str, message: str) -> None:
        await self.notify(Notification(
            message=message,
            level="info",
            strategy=strategy,
            market_id=market_id
        ))

    async def notify_error(self, message: str, strategy: Optional[str] = None) -> None:
        await self.notify(Notification(
            message=message,
            level="error",
            strategy=strategy
        ))

    async def notify_kill_switch(self, reason: str) -> None:
        await self.notify(Notification(
            message=f"KILL-SWITCH ACTIVATED: {reason}",
            level="critical"
        ))

    async def notify_regime_change(self, old_regime: str, new_regime: str) -> None:
        await self.notify(Notification(
            message=f"Regime change: {old_regime} → {new_regime}",
            level="warning"
        ))