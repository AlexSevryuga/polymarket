"""
news_feed.py — новостной фид для S3 Signal Trading.
Twitter/X, RSS, sport API.
"""
import asyncio
import logging
from typing import List, Dict, Optional
from dataclasses import dataclass
from datetime import datetime, timedelta
from abc import ABC, abstractmethod

logger = logging.getLogger(__name__)


@dataclass
class Signal:
    """Сигнал от новостного источника."""
    id: str
    source: str                    # "twitter", "rss", "sport_api"
    timestamp: datetime
    headline: str
    sentiment_score: float         # 0..1, где 1 = очень позитивно
    market_id: Optional[str]       # связанный рынок если определён
    current_price: float = 0.5
    pre_signal_price: float = 0.5
    hours_until_resolution: float = 24
    raw_data: dict = None          # оригинальные данные


class NewsFeed(ABC):
    """Базовый класс для новостных источников."""

    @abstractmethod
    async def fetch_recent(self, lookback_min: int) -> List[Signal]:
        """Получает недавние сигналы."""
        pass


class TwitterFeed(NewsFeed):
    """
    Twitter/X feed для поиска сигналов.
    """
    # API стоит денег, используем filtered stream или search API
    pass


class RSSFeed(NewsFeed):
    """
    RSS лента для новостных сигналов.
    """
    def __init__(self, feeds: List[str]):
        self.feeds = feeds
        self._cache = []
        self._last_fetch = datetime.min

    async def fetch_recent(self, lookback_min: int) -> List[Signal]:
        """Получает недавние записи из RSS."""
        # TODO: implement RSS parsing
        return []


class SportDataFeed(NewsFeed):
    """
    Sport data API для сигналов.
    Используется для предматчевых ставок.
    """
    def __init__(self, api_key: str):
        self.api_key = api_key

    async def fetch_recent(self, lookback_min: int) -> List[Signal]:
        """Получает свежие спортивные события."""
        # TODO: implement sport API
        return []


class AggregatedNewsFeed:
    """
    Агрегирует все новостные источники.
    """

    def __init__(self):
        self._feeds: List[NewsFeed] = []
        self._signals: List[Signal] = []
        self._signal_max_age = timedelta(minutes=30)

    def add_feed(self, feed: NewsFeed) -> None:
        self._feeds.append(feed)

    async def refresh(self) -> None:
        """Обновляет сигналы со всех источников."""
        all_signals = []

        for feed in self._feeds:
            try:
                signals = await feed.fetch_recent(lookback_min=60)
                all_signals.extend(signals)
            except Exception as e:
                logger.warning(f"Feed {feed.__class__.__name__} error: {e}")

        # Фильтруем старые
        now = datetime.now()
        self._signals = [
            s for s in all_signals
            if now - s.timestamp < self._signal_max_age
        ]

        logger.info(f"Fetched {len(self._signals)} signals from {len(self._feeds)} sources")

    async def get_recent_signals(self) -> List[Signal]:
        """Возвращает свежие сигналы."""
        await self.refresh()
        return self._signals

    async def get_signals_for_market(self, market_id: str) -> List[Signal]:
        """Возвращает сигналы для конкретного рынка."""
        return [s for s in self._signals if s.market_id == market_id]