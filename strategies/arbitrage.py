"""
arbitrage.py — S1: Арбитраж.
Математическое обоснование: внутренний арбитраж на спредах YES/NO.
"""
import asyncio
import logging
from typing import List, Optional

from core.base_strategy import BaseStrategy, StrategyConfig, Opportunity
from core.portfolio import Portfolio

logger = logging.getLogger(__name__)


class ArbitrageStrategy(BaseStrategy):
    """
    S1: Арбитраж внутри Polymarket.

    Формула edge:
        Edge = (1 - Fee) - (P_yes + P_no)

    Условие активации:
        Edge > 0 AND Edge * Capital > min_profit ($0.50)

    Особенности:
    - Приоритет ВЫСШИЙ — если есть арбитраж, используем всегда
    - Средства замораживаются до резолюции
    - Риск: заморозка, неполное исполнение, timing
    """

    # Порог минимальной прибыли для активации
    MIN_PROFIT = 0.50  # $0.50 минимальная выгода после fee

    def __init__(
        self,
        config: StrategyConfig,
        portfolio: Portfolio,
        fee_buffer: float = 0.02
    ):
        super().__init__(config, portfolio)
        self.fee_buffer = fee_buffer  # 2% Polymarket fee
        self._clob_feed = None

    def set_clob_feed(self, clob_feed) -> None:
        self._clob_feed = clob_feed

    async def scan(self) -> List[Opportunity]:
        """Сканирует рынки на предмет арбитражных возможностей."""
        if not self.is_active():
            return []

        opportunities = []

        try:
            # Получаем ликвидные рынки
            markets = await self._get_liquid_markets()

            for market in markets:
                opp = await self._check_internal_arbitrage(market)
                if opp:
                    opportunities.append(opp)

        except Exception as e:
            logger.error(f"S1 scan error: {e}")

        return opportunities

    async def _get_liquid_markets(self) -> List[dict]:
        """Получает рынки с достаточной ликвидностью для арбитража."""
        if not self._clob_feed:
            return []

        markets = await self._clob_feed.get_liquid_markets(min_volume=5000)
        return [
            {
                "id": m.id,
                "question": m.question,
                "yes_token": m.yes_token,
                "no_token": m.no_token,
                "end_date_iso": m.end_date_iso
            }
            for m in markets
        ]

    async def _check_internal_arbitrage(self, market: dict) -> Optional[Opportunity]:
        """
        Проверяет внутренний арбитраж: P_yes + P_no < 1 - fee.

        Математика:
        - YES_ask + NO_ask = сколько заплатим если купим обе стороны
        - Если сумма < 0.98 (1 - 2% fee), есть арбитраж
        """
        if not self._clob_feed or not market.get("yes_token"):
            return None

        try:
            yes_token = market["yes_token"]
            no_token = market["no_token"]

            if not yes_token or not no_token:
                return None

            # Получаем ask цены (мы покупаем, платим ask)
            yes_ask = await self._clob_feed.get_price(yes_token) or await self._get_ask(yes_token)
            no_ask = await self._clob_feed.get_price(no_token) or await self._get_ask(no_token)

            if yes_ask is None or no_ask is None:
                return None

            # Рассчитываем edge
            total_cost = yes_ask + no_ask
            net_edge = 1.0 - total_cost  # наша прибыль если купим обе стороны

            # Проверяем что edge покрывает fee и оставляет прибыль
            # net_edge > fee_buffer означает что мы в плюсе после комиссий
            if net_edge <= self.fee_buffer:
                return None

            # Проверяем минимальную прибыль
            potential_profit = net_edge * self.portfolio.initial_capital
            if potential_profit < self.MIN_PROFIT:
                return None

            # Размер позиции: берем минимум из того что можем купить
            capital_per_side = self.portfolio.free_capital() * 0.4  # 40% капитала на арбитраж
            size = min(
                capital_per_side / yes_ask if yes_ask > 0 else capital_per_side,
                capital_per_side / no_ask if no_ask > 0 else capital_per_side
            )

            # Оцениваем время до резолюции
            hours_to_res = self._estimate_resolution_hours(market)
            if hours_to_res < 1:  # меньше часа — слишком рискованно
                return None

            return Opportunity(
                strategy="S1_ARBITRAGE",
                market_id=market["id"],
                side="YES",  # whichever side we start with
                expected_edge=net_edge,
                confidence=0.95,  # высокая уверенность при положительном edge
                capital_required=size * (yes_ask + no_ask),
                time_to_resolution=hours_to_res,
                risk_score=self._calc_risk_score(yes_ask, no_ask, hours_to_res),
                metadata={
                    "yes_ask": yes_ask,
                    "no_ask": no_ask,
                    "total_cost": total_cost,
                    "type": "internal"
                }
            )

        except Exception as e:
            logger.debug(f"Arbitrage check failed: {e}")

        return None

    async def _get_ask(self, token_id: str) -> Optional[float]:
        """Получает ask цену (лучшая цена для покупки)."""
        if not self._clob_feed:
            return None

        book = await self._clob_feed.get_order_book(token_id)
        if book and book.asks:
            return book.asks[0].get("price")
        return None

    def _estimate_resolution_hours(self, market: dict) -> float:
        """Оценивает время до резолюции в часах."""
        # TODO: реализовать через API end_date
        return 48.0  # default 48 часов

    def _calc_risk_score(self, yes_ask: float, no_ask: float, hours: float) -> float:
        """
        Рассчитывает risk_score для арбитража.

        Формула: risk_score = 0.05 + time_penalty + liquidity_penalty

        Где:
        - time_penalty: если < 6 часов, штраф
        - liquidity_penalty: если ликвидность низкая
        """
        base = 0.05  # базовый риск арбитража

        # Штраф за малое время до резолюции
        time_penalty = 0.0
        if hours < 6:
            time_penalty = 0.15
        elif hours < 24:
            time_penalty = 0.05

        # Штраф за экстремальные цены (могут двигаться резко)
        extreme_penalty = 0.0
        if yes_ask > 0.9 or no_ask > 0.9:
            extreme_penalty = 0.05

        risk = base + time_penalty + extreme_penalty
        return min(risk, 0.5)  # max risk = 0.5

    def score(self, opportunity: Opportunity) -> float:
        """
        Скоринг арбитража.

        score = expected_edge * confidence - risk_penalty

        Арбитраж имеет повышенный multiplier (1.5) на уровне router.
        Здесь считаем базовый score.
        """
        base_score = opportunity.expected_edge * opportunity.confidence

        # Бонус за низкий риск
        risk_bonus = (1 - opportunity.risk_score) * 0.05

        # Штраф за время до резолюции (больше = хуже для арбитража)
        time_penalty = min(opportunity.time_to_resolution / 168, 0.1)  # макс 10% за неделю

        return base_score + risk_bonus - time_penalty

    def size_position(self, opportunity: Opportunity) -> float:
        """
        Размер для арбитража.

        Математика: используем повышенный лимит для арбитража (5% vs 2%).
        Но не больше чем позволяет свободный капитал.
        """
        max_size = min(
            self.portfolio.initial_capital * 0.05,  # 5% от капитала
            self.portfolio.free_capital() * 0.5     # не больше 50% свободного
        )

        requested = opportunity.capital_required

        return min(requested, max_size) if requested > 0 else max_size

    async def execute(self, opportunity: Opportunity, size: float) -> bool:
        """
        Исполняет арбитраж: покупаем YES и NO одновременно.

        Важно: ордера должны быть атомарными — оба исполняются или ни один.
        """
        logger.info(
            f"S1 Arbitrage executing: {opportunity.market_id}, "
            f"edge={opportunity.expected_edge:.4f}, size=${size:.2f}"
        )

        # TODO: атомарное размещение двух ордеров через executor
        # Order 1: BUY YES at yes_ask
        # Order 2: BUY NO at no_ask
        # Оба должны исполниться для фиксации арбитража

        raise NotImplementedError("Executor integration pending")