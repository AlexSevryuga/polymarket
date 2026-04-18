"""
mean_reversion.py — S4: Mean Reversion.
Математическое обоснование: контртренд на экстремальных ценах.
"""
import asyncio
import logging
from typing import List, Optional

from core.base_strategy import BaseStrategy, StrategyConfig, Opportunity
from core.portfolio import Portfolio

logger = logging.getLogger(__name__)


class MeanReversionStrategy(BaseStrategy):
    """
    S4: Mean Reversion для низколиквидных рынков.

    Источник edge:
        Edge = |price - 0.5| * mean_reversion_probability

    При цене 0.95: ожидаемое движение = 0.45
    mean_reversion_probability зависит от T и фундаментальных факторов.

    Условия активации:
    1. price <= 0.05 или price >= 0.95 (экстремум)
    2. volume < threshold (иллюквидный рынок)
    3. T > 3 дня (есть время для реверта)
    4. нет фундаментального объяснения (нет активных новостей)

    Риски:
    - "Low can go lower" — экстремум обоснован
    - Заморозка капитала надолго
    - Нет ликвидности для выхода

    Важно: не более 3 одновременных позиций, свободный капитал > 30%.
    """

    def __init__(
        self,
        config: StrategyConfig,
        portfolio: Portfolio,
        volume_threshold: float = 10000,          # макс объём для "иллюквидного"
        price_extreme_threshold: float = 0.05,    # <= 0.05 или >= 0.95
        min_days_to_resolution: int = 3,          # мин дней до резолюции
        max_positions: int = 3,                  # макс позиций
        min_free_capital_pct: float = 0.30        # мин свободный капитал
    ):
        super().__init__(config, portfolio)
        self.volume_threshold = volume_threshold
        self.price_extreme_threshold = price_extreme_threshold
        self.min_days_to_resolution = min_days_to_resolution
        self.max_positions = max_positions
        self.min_free_capital_pct = min_free_capital_pct

        self._open_positions = 0
        self._clob_feed = None

    def set_clob_feed(self, clob_feed) -> None:
        self._clob_feed = clob_feed

    async def scan(self) -> List[Opportunity]:
        """Сканирует низколиквидные рынки на экстремумы."""
        if not self.is_active():
            return []

        # Проверяем лимиты
        if self._open_positions >= self.max_positions:
            logger.debug(f"S4 skipped: max positions {self._open_positions}")
            return []

        free_capital_pct = 1 - self.portfolio.used_capital_pct()
        if free_capital_pct < self.min_free_capital_pct:
            logger.debug(f"S4 skipped: free capital {free_capital_pct:.1%} < {self.min_free_capital_pct:.1%}")
            return []

        opportunities = []

        try:
            markets = await self._get_low_liquidity_markets()

            for market in markets:
                opp = await self._evaluate_extreme(market)
                if opp:
                    opportunities.append(opp)

        except Exception as e:
            logger.error(f"S4 scan error: {e}")

        return opportunities

    async def _get_low_liquidity_markets(self) -> List[dict]:
        """Получает рынки с низкой ликвидностью."""
        if not self._clob_feed:
            return []

        # Получаем все рынки (без фильтра по объёму, фильтруем дальше)
        markets = await self._clob_feed.get_markets(limit=200)

        result = []
        for m in markets:
            # Проверяем ликвидность
            vol = float(m.volumes.get("mantleUSD", 0))
            if vol > self.volume_threshold:
                continue  # слишком ликвидный

            hours = self._estimate_hours_to_resolution(m)
            if hours < self.min_days_to_resolution * 24:
                continue  # слишком скоро резолюция

            result.append({
                "id": m.id,
                "question": m.question,
                "yes_token": m.yes_token,
                "no_token": m.no_token,
                "volume": vol,
                "hours_to_res": hours
            })

        return result

    def _estimate_hours_to_resolution(self, market) -> float:
        """Оценивает время до резолюции."""
        # TODO: parse end_date_iso
        return 72.0

    async def _evaluate_extreme(self, market: dict) -> Optional[Opportunity]:
        """
        Оценивает экстремум цены.

        Математика:
        1. price = текущая цена YES токена
        2. extreme = price >= 0.95 или price <= 0.05
        3. edge = |price - 0.5| * reversion_probability

        reversion_probability упрощённо:
        P(revert) = 0.5 + (|price - 0.5| / 0.5) * 0.3

        При extreme price (0.95): P = 0.5 + 0.45/0.5 * 0.3 = 0.77
        При price 0.5: P = 0.5 (случайное блуждание)
        """
        if not self._clob_feed or not market.get("yes_token"):
            return None

        try:
            yes_token = market["yes_token"]

            # Получаем цену
            price = await self._clob_feed.get_price(yes_token)
            if price is None:
                return None

            # Проверяем экстремум
            is_extreme = price >= (1 - self.price_extreme_threshold) or \
                        price <= self.price_extreme_threshold

            if not is_extreme:
                return None

            # Определяем сторону (против экстремума)
            if price >= 0.95:
                # Слишком дорого — ставим на NO
                side = "NO"
                distance_from_mean = price - 0.5
                edge_magnitude = (price - 0.95)  # что можем заработать
            else:
                # Слишком дёшево — ставим на YES
                side = "YES"
                distance_from_mean = 0.5 - price
                edge_magnitude = (0.05 - price)  # что можем заработать

            # Вероятность реверта (упрощённая модель)
            # Чем дальше от mean, тем выше вероятность реверта (но не 100%)
            reversion_prob = 0.5 + (distance_from_mean / 0.5) * 0.3
            reversion_prob = min(reversion_prob, 0.85)  # max 85%

            # Expected edge
            # edge = расстояние_до_mean * вероятность_реверта
            # Это наша ожидаемая прибыль если реверт случится
            expected_edge = distance_from_mean * reversion_prob * 0.5  # 0.5 = discount factor

            # Confidence зависит от расстояния и времени
            confidence = min(0.6 + reversion_prob * 0.3, 0.85)

            # Размер — консервативный (0.5% от капитала)
            size = self._calc_size(expected_edge, market["hours_to_res"])

            # Risk score
            risk_score = self._calc_risk_score(
                price=price,
                hours_to_res=market["hours_to_res"],
                volume=market.get("volume", 0)
            )

            return Opportunity(
                strategy="S4_MEAN_REVERSION",
                market_id=market["id"],
                side=side,
                expected_edge=expected_edge,
                confidence=confidence,
                capital_required=size,
                time_to_resolution=market["hours_to_res"],
                risk_score=risk_score,
                metadata={
                    "price": price,
                    "extreme_type": "high" if price >= 0.95 else "low",
                    "distance_from_mean": distance_from_mean,
                    "reversion_prob": reversion_prob,
                    "volume": market.get("volume", 0),
                    "yes_token": yes_token,
                    "no_token": market.get("no_token")
                }
            )

        except Exception as e:
            logger.debug(f"Extreme eval failed: {e}")

        return None

    def _calc_size(self, expected_edge: float, hours_to_res: float) -> float:
        """
        Рассчитывает размер позиции.

        Формула: size = base * edge_multiplier * time_multiplier

        Базовый размер = 0.5% от капитала.
        edge_multiplier увеличивает размер при высоком edge.
        time_multiplier уменьшает при долгом ожидании.
        """
        base_size = self.portfolio.initial_capital * 0.005  # 0.5%

        # Увеличиваем при высоком edge
        edge_multiplier = 1 + expected_edge * 5  # до 2x при edge=0.2

        # Уменьшаем при долгом ожидании (больше риск заморозки)
        time_multiplier = max(0.5, 1 - hours_to_res / (24 * 14))  # min 0.5 за 2 недели

        return base_size * edge_multiplier * time_multiplier

    def _calc_risk_score(
        self,
        price: float,
        hours_to_res: float,
        volume: float
    ) -> float:
        """
        Рассчитывает risk_score.

        Формула:
        risk_score = 0.4 + extreme_penalty + time_penalty + illiquidity_penalty

        extreme_penalty: если цена слишком экстремальна
        time_penalty: штраф за долгое ожидание
        illiquidity_penalty: за низкую ликвидность
        """
        base = 0.4

        # Экстремальная цена — может быть обоснованно
        extreme_penalty = 0.0
        if price >= 0.97 or price <= 0.03:
            extreme_penalty = 0.15  # очень экстремальная
        elif price >= 0.95 or price <= 0.05:
            extreme_penalty = 0.1

        # Время до резолюции — штраф за долгое ожидание
        time_penalty = min(hours_to_res / (24 * 14), 0.15)  # макс 0.15 за 2 недели

        # Ликвидность — очень низкая = штраф
        illiq_penalty = 0.0
        if volume < 1000:
            illiq_penalty = 0.1
        elif volume < 5000:
            illiq_penalty = 0.05

        risk = base + extreme_penalty + time_penalty + illiq_penalty
        return min(risk, 0.75)

    def score(self, opportunity: Opportunity) -> float:
        """
        Скоринг для mean reversion.

        score = expected_edge * confidence - time_penalty - risk_penalty

        Важно: штраф за время до резолюции (больше = хуже).
        """
        base = opportunity.expected_edge * opportunity.confidence

        # Штраф за время (капитал замораживается)
        time_penalty = min(opportunity.time_to_resolution / (24 * 7), 0.2)  # макс 0.2 за неделю

        # Штраф за risk_score
        risk_penalty = opportunity.risk_score * 0.1

        # Штраф за экстремальность цены (может быть обоснованно)
        price = opportunity.metadata.get("price", 0.5)
        extreme_penalty = 0.05 if price > 0.95 or price < 0.05 else 0

        return base - time_penalty - risk_penalty - extreme_penalty

    def size_position(self, opportunity: Opportunity) -> float:
        """
        Размер для mean reversion — самый консервативный.

        Формула: size = base * (1 - risk_penalty)

        Не более 0.5% от капитала.
        """
        base_size = self.portfolio.initial_capital * 0.005  # 0.5%

        risk_penalty = opportunity.risk_score * 0.5

        return base_size * (1 - risk_penalty)

    async def execute(self, opportunity: Opportunity, size: float) -> bool:
        """
        Исполняет mean reversion сделку.
        """
        logger.info(
            f"S4 MeanRev executing: {opportunity.market_id}, "
            f"price={opportunity.metadata.get('price'):.4f}, "
            f"side={opportunity.side}, "
            f"expected_edge={opportunity.expected_edge:.4f}, "
            f"size=${size:.2f}"
        )

        self._open_positions += 1

        raise NotImplementedError("Executor integration pending")

    def close_position(self, market_id: str) -> None:
        """Вызывается при закрытии позиции."""
        self._open_positions = max(0, self._open_positions - 1)

    def reset_daily(self) -> None:
        """Сбрасывает счётчик позиций."""
        self._open_positions = 0
        super().reset_daily()