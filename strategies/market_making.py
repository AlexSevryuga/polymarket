"""
market_making.py — S2: Market Making.
Математическое обоснование: заработок на спреде, управление inventory.
"""
import asyncio
import logging
from typing import List, Optional

from core.base_strategy import BaseStrategy, StrategyConfig, Opportunity
from core.portfolio import Portfolio

logger = logging.getLogger(__name__)


class MarketMakingStrategy(BaseStrategy):
    """
    S2: Маркет-мейкинг.

    Источник edge:
        Edge_per_trade = (S / 2) - Fee

    Где S = ask - bid (спред).

    При S = 0.06 (6 центов): Edge = 0.03 - 0.02 = 0.01 (1% с каждой сделки)

    Inventory skew:
        bid = mid - inventory * skew_coef
        ask = mid + inventory * skew_coef

    Риски:
    - Adverse selection (на новостях)
    - Одностороннее наполнение
    - Trending market (отключаем)
    """

    def __init__(
        self,
        config: StrategyConfig,
        portfolio: Portfolio,
        min_spread: float = 0.04,      # мин спред 4 цента
        vol_threshold: float = 0.05,     # порог волатильности
        inventory_skew: float = 0.1,     # коэффициент skew
        skew_max: float = 0.5            # макс skew
    ):
        super().__init__(config, portfolio)
        self.min_spread = min_spread
        self.vol_threshold = vol_threshold
        self.inventory_skew = inventory_skew
        self.skew_max = skew_max

        self._inventory: dict = {}  # token_id -> net position
        self._clob_feed = None

    def set_clob_feed(self, clob_feed) -> None:
        self._clob_feed = clob_feed

    async def scan(self) -> List[Opportunity]:
        """Сканирует рынки для маркет-мейкинга."""
        if not self.is_active():
            return []

        opportunities = []

        try:
            markets = await self._get_eligible_markets()

            for market in markets:
                opp = await self._evaluate_market(market)
                if opp:
                    opportunities.append(opp)

        except Exception as e:
            logger.error(f"S2 scan error: {e}")

        return opportunities

    async def _get_eligible_markets(self) -> List[dict]:
        """Получает рынки с достаточной ликвидностью и временем."""
        if not self._clob_feed:
            return []

        # Ликвидные рынки с объёмом > $10k и временем до резолюции > 24ч
        markets = await self._clob_feed.get_liquid_markets(min_volume=10000)

        result = []
        for m in markets:
            hours = self._estimate_hours_to_resolution(m)
            if hours > 24:
                result.append({
                    "id": m.id,
                    "question": m.question,
                    "yes_token": m.yes_token,
                    "no_token": m.no_token,
                    "volume": m.volumes,
                    "hours_to_res": hours
                })

        return result

    def _estimate_hours_to_resolution(self, market) -> float:
        """Оценивает время до резолюции."""
        # TODO: parse end_date_iso
        return 48.0

    async def _evaluate_market(self, market: dict) -> Optional[Opportunity]:
        """
        Оценивает рынок для MM.

        Формулы:
        1. spread = ask - bid
        2. edge = spread / 2 - fee
        3. skew_adjustment = inventory * inventory_skew
        """
        if not self._clob_feed or not market.get("yes_token"):
            return None

        try:
            yes_token = market["yes_token"]

            # Получаем стаканы
            book = await self._clob_feed.get_order_book(yes_token)
            if not book or not book.bids or not book.asks:
                return None

            best_bid = book.bids[0].get("price", 0)
            best_ask = book.asks[0].get("price", 0)

            if best_bid == 0 or best_ask == 0:
                return None

            spread = best_ask - best_bid

            # Проверяем минимальный спред
            if spread < self.min_spread:
                return None

            # Проверяем волатильность
            vol = await self._get_market_volatility(market["id"])
            if vol > self.vol_threshold:
                logger.debug(f"S2 skipped: vol {vol:.3f} > {self.vol_threshold}")
                return None

            # Считаем edge
            # Мы получаем half-spread когда котируем и исполняется одна сторона
            edge_per_trade = (spread / 2) - self.config.max_position_pct

            if edge_per_trade <= 0:
                return None

            # Inventory skew
            inventory = self._inventory.get(yes_token, 0)
            skew = min(abs(inventory) * self.inventory_skew, self.skew_max)

            # Если накопили позицию, смещаем цены
            mid = (best_bid + best_ask) / 2
            if inventory > 0:
                # Накоплен YES, шортим NO — смещаем вверх чтобы продать YES дороже
                adjusted_bid = mid - skew
                adjusted_ask = mid + skew + spread
            elif inventory < 0:
                # Накоплен NO, шортим YES
                adjusted_bid = mid - skew - spread
                adjusted_ask = mid + skew
            else:
                adjusted_bid = mid - spread / 2
                adjusted_ask = mid + spread / 2

            # Размер: консервативный (0.5% от капитала)
            size = self.size_position(Opportunity(
                strategy="S2_MARKET_MAKING",
                market_id=market["id"],
                side="YES",  # placeholder
                expected_edge=edge_per_trade,
                confidence=0.7,
                capital_required=0,
                time_to_resolution=market.get("hours_to_res", 48),
                risk_score=0,
                metadata={}
            ))

            return Opportunity(
                strategy="S2_MARKET_MAKING",
                market_id=market["id"],
                side="YES" if inventory >= 0 else "NO",
                expected_edge=edge_per_trade,
                confidence=0.7,
                capital_required=size,
                time_to_resolution=market.get("hours_to_res", 48),
                risk_score=self._calc_risk_score(inventory, vol, spread),
                metadata={
                    "bid": best_bid,
                    "ask": best_ask,
                    "spread": spread,
                    "inventory": inventory,
                    "skew": skew,
                    "adjusted_bid": adjusted_bid,
                    "adjusted_ask": adjusted_ask,
                    "token": yes_token
                }
            )

        except Exception as e:
            logger.debug(f"MM eval failed: {e}")

        return None

    async def _get_market_volatility(self, market_id: str) -> float:
        """
        Вычисляет rolling volatility рынка.

        Формула: vol = std(returns) * sqrt(252)

        Упрощённо: сравниваем текущую цену с историей.
        """
        # TODO: реализовать через historical prices API
        # Пока заглушка: низкая волатильность
        return 0.01

    def _calc_risk_score(self, inventory: float, volatility: float, spread: float) -> float:
        """
        Рассчитывает risk_score для MM.

        Формула:
        risk_score = 0.2 + 0.1 * abs(inventory_normalized) + 0.2 * volatility

        inventory_normalized = inventory * size_in_capital_terms
        """
        base = 0.2

        # Штраф за накопленную позицию
        inv_penalty = min(abs(inventory) * 0.1, 0.3)

        # Штраф за волатильность
        vol_penalty = volatility * 2

        risk = base + inv_penalty + vol_penalty
        return min(risk, 0.8)

    def score(self, opportunity: Opportunity) -> float:
        """
        Скоринг для MM.

        score = expected_edge * confidence - risk_penalty

        Важно: penalty за накопленную позицию (inventory risk).
        """
        base = opportunity.expected_edge * opportunity.confidence

        # Штраф за inventory
        inventory = opportunity.metadata.get("inventory", 0)
        inv_penalty = abs(inventory) * 0.05

        # Штраф за волатильность
        vol_penalty = opportunity.risk_score * 0.1

        return base - inv_penalty - vol_penalty

    def size_position(self, opportunity: Opportunity) -> float:
        """
        Размер для MM.

        Формула: size = base * (1 - inventory_penalty)

        Базовый размер = 0.5% от капитала.
        Уменьшаем при накопленной позиции.
        """
        base_size = self.portfolio.initial_capital * 0.005  # 0.5%

        # Штраф за inventory
        inventory = opportunity.metadata.get("inventory", 0)
        penalty = min(abs(inventory) * 0.1, 0.5)  # max 50% уменьшение

        return base_size * (1 - penalty)

    async def execute(self, opportunity: Opportunity, size: float) -> bool:
        """
        Размещает bid/ask для маркет-мейкинга.

        Логика:
        1. Размещаем bid на lower_price
        2. Размещаем ask на upper_price
        3. При исполнении одной стороны — обновляем inventory
        """
        logger.info(
            f"S2 MM executing: {opportunity.market_id}, "
            f"bid={opportunity.metadata.get('adjusted_bid'):.4f}, "
            f"ask={opportunity.metadata.get('adjusted_ask'):.4f}, "
            f"size=${size:.2f}"
        )

        # Update inventory
        token = opportunity.metadata.get("token")
        if token:
            delta = size if opportunity.side == "YES" else -size
            self._inventory[token] = self._inventory.get(token, 0) + delta

        raise NotImplementedError("Executor integration pending")

    def get_inventory(self, token_id: str) -> float:
        """Возвращает текущий inventory для токена."""
        return self._inventory.get(token_id, 0)