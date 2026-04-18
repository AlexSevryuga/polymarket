"""
signal_trading.py — S3: Signal Trading.
Математическое обоснование: edge на неотреагировавшем новостном сигнале.
"""
import asyncio
import logging
from typing import List, Optional
from datetime import datetime, timedelta

from core.base_strategy import BaseStrategy, StrategyConfig, Opportunity
from core.portfolio import Portfolio

logger = logging.getLogger(__name__)


class SignalTradingStrategy(BaseStrategy):
    """
    S3: Торговля на сигналах.

    Источник edge:
        Edge = |sentiment - 0.5| * sentiment_strength

    Где:
    - sentiment ∈ [0, 1] (0.5 = нейтральный)
    - sentiment_strength ∈ [0, 1] (уверенность в сигнале)

    Условия активации:
    1. |sentiment - 0.5| > threshold (сигнал достаточно сильный)
    2. signal_age < 5 минут (цена не успела отреагировать)
    3. price_in_range ±5% от pre_signal_price (не сдвинулась)

    Риски:
    - Ложный сигнал
    - Проскальзывание
    - Latency (сигнал уже отработал)
    """

    def __init__(
        self,
        config: StrategyConfig,
        portfolio: Portfolio,
        signal_max_age_min: int = 5,
        max_false_signals_per_day: int = 3,
        min_sentiment_threshold: float = 0.6,  # sentiment > 0.6 или < 0.4
        price_range_tolerance: float = 0.05    # ±5% от pre-signal
    ):
        super().__init__(config, portfolio)
        self.signal_max_age_min = signal_max_age_min
        self.max_false_signals_per_day = max_false_signals_per_day
        self.min_sentiment_threshold = min_sentiment_threshold
        self.price_range_tolerance = price_range_tolerance

        self._news_feed = None
        self._false_signals_today = 0
        self._last_signal_time = datetime.min
        self._daily_signals_history: List[datetime] = []

    def set_news_feed(self, news_feed) -> None:
        self._news_feed = news_feed

    async def scan(self) -> List[Opportunity]:
        """Сканирует свежие сигналы."""
        if not self.is_active():
            return []

        # Проверяем лимит ложных сигналов
        if self._false_signals_today >= self.max_false_signals_per_day:
            logger.warning(f"S3 disabled: {self._false_signals_today} false signals today")
            return []

        opportunities = []

        try:
            signals = await self._get_recent_signals()

            for signal in signals:
                opp = await self._evaluate_signal(signal)
                if opp:
                    opportunities.append(opp)

        except Exception as e:
            logger.error(f"S3 scan error: {e}")

        return opportunities

    async def _get_recent_signals(self) -> List[dict]:
        """Получает свежие сигналы из новостного feed."""
        if not self._news_feed:
            return []
        return await self._news_feed.get_recent_signals()

    async def _evaluate_signal(self, signal: dict) -> Optional[Opportunity]:
        """
        Оценивает сигнал.

        Математика:
        1. confidence = sentiment * signal_strength
        2. edge = |sentiment - 0.5| * confidence
        3. size = base * confidence (больше уверенность = больше ставка)
        """
        try:
            sentiment = signal.get("sentiment_score", 0.5)
            signal_id = signal.get("id", "")
            market_id = signal.get("market_id", "")
            age_min = (datetime.now() - signal.get("timestamp", datetime.now())).total_seconds() / 60

            # Проверяем возраст сигнала
            if age_min > self.signal_max_age_min:
                return None

            # Проверяем силу сигнала
            if sentiment < self.min_sentiment_threshold and sentiment > (1 - self.min_sentiment_threshold):
                return None

            # Проверяем что рынок не отреагировал
            current_price = signal.get("current_price", 0.5)
            pre_signal_price = signal.get("pre_signal_price", current_price)

            price_moved = abs(current_price - pre_signal_price) / pre_signal_price
            if price_moved > self.price_range_tolerance:
                logger.debug(f"S3 skipped: price moved {price_moved:.2%}")
                return None

            # Определяем сторону и edge
            if sentiment > 0.5:
                side = "YES"
                edge_magnitude = sentiment - 0.5
            else:
                side = "NO"
                edge_magnitude = 0.5 - sentiment

            # confidence = насколько мы уверены в сигнале
            # Используем как сам sentiment (0.5-1.0)
            confidence = edge_magnitude * 2  # нормализуем в диапазон 0-1

            # Expected edge
            # edge = |sentiment - 0.5| * confidence * sentiment_strength
            # sentiment_strength примерно равно confidence здесь
            expected_edge = edge_magnitude * confidence * 0.5  # 0.5 как базовая сила

            # Размер позиции
            size = self._calc_size(sentiment, confidence)

            # Risk score
            risk_score = self._calc_risk_score(sentiment, age_min, confidence)

            return Opportunity(
                strategy="S3_SIGNAL_TRADING",
                market_id=market_id,
                side=side,
                expected_edge=expected_edge,
                confidence=confidence,
                capital_required=size,
                time_to_resolution=signal.get("hours_until_resolution", 24),
                risk_score=risk_score,
                metadata={
                    "signal_id": signal_id,
                    "sentiment": sentiment,
                    "age_min": age_min,
                    "pre_signal_price": pre_signal_price,
                    "current_price": current_price,
                    "price_moved": price_moved,
                    "source": signal.get("source", "unknown")
                }
            )

        except Exception as e:
            logger.debug(f"Signal eval failed: {e}")

        return None

    def _calc_size(self, sentiment: float, confidence: float) -> float:
        """
        Рассчитывает размер позиции.

        Формула: size = base * (0.5 + confidence * 0.5)

        Где base = 1% от капитала.

        При высокой уверенности (0.9+) увеличиваем до 1.5%.
        """
        base_size = self.portfolio.initial_capital * self.config.max_position_pct

        # При высокой уверенности увеличиваем
        if confidence > 0.8:
            multiplier = 1.5
        elif confidence > 0.6:
            multiplier = 1.2
        else:
            multiplier = 1.0

        return base_size * (0.5 + confidence * 0.5) * multiplier

    def _calc_risk_score(self, sentiment: float, age_min: float, confidence: float) -> float:
        """
        Рассчитывает risk_score.

        Формула:
        risk_score = 0.3 + 0.2 * (1 - confidence) + 0.1 * age_min

        Базовый риск 0.3 (выше чем у арбитража).
        Штраф за возраст сигнала и низкую уверенность.
        """
        base = 0.3

        # Штраф за низкую уверенность
        conf_penalty = (1 - confidence) * 0.2

        # Штраф за возраст сигнала
        age_penalty = min(age_min / 30, 0.2)  # макс 0.2 за 30 минут

        risk = base + conf_penalty + age_penalty
        return min(risk, 0.7)

    def score(self, opportunity: Opportunity) -> float:
        """
        Скоринг для signal trading.

        score = expected_edge * confidence - age_penalty

        Важно: штраф за возраст сигнала (быстро теряет ценность).
        """
        base = opportunity.expected_edge * opportunity.confidence

        # Штраф за возраст
        age_min = opportunity.metadata.get("age_min", 0)
        age_penalty = min(age_min / 20, 0.15)  # макс 0.15 за 20 минут

        # Штраф за низкую уверенность
        conf_penalty = (1 - opportunity.confidence) * 0.1

        return base - age_penalty - conf_penalty

    def size_position(self, opportunity: Opportunity) -> float:
        """
        Размер для signal trading.

        Формула: size = base * confidence * (1 - risk_penalty)
        """
        base_size = self.config.max_position_pct * self.portfolio.initial_capital

        confidence = opportunity.confidence
        risk_penalty = opportunity.risk_score * 0.3

        return base_size * confidence * (1 - risk_penalty)

    async def execute(self, opportunity: Opportunity, size: float) -> bool:
        """
        Исполняет сделку по сигналу.

        При confidence > 0.8 можно использовать MARKET order.
        Иначе LIMIT order.
        """
        use_market = opportunity.confidence > 0.8
        order_type = "MARKET" if use_market else "LIMIT"

        logger.info(
            f"S3 Signal executing: {opportunity.market_id}, "
            f"sentiment={opportunity.metadata.get('sentiment'):.2f}, "
            f"size=${size:.2f}, order_type={order_type}"
        )

        self._last_signal_time = datetime.now()
        self._daily_signals_history.append(datetime.now())

        raise NotImplementedError("Executor integration pending")

    def record_false_signal(self) -> None:
        """
        Записывает ложный сигнал.
        При превышении лимита — стратегия отключается на день.
        """
        self._false_signals_today += 1
        logger.warning(f"False signal recorded: {self._false_signals_today}/{self.max_false_signals_per_day}")

        if self._false_signals_today >= self.max_false_signals_per_day:
            self.pause()
            logger.warning("S3 paused: max false signals reached")

    def reset_daily(self) -> None:
        """Сбрасывает счётчик ложных сигналов."""
        self._false_signals_today = 0
        self._daily_signals_history.clear()
        super().reset_daily()