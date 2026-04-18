"""
router.py — Regime Router (диспетчер).
Центральный мозг бота: опрашивает все стратегии,
ранжирует возможности и передаёт в executor.
"""
import asyncio
import logging
from dataclasses import dataclass, field
from typing import List, Dict, Optional
from datetime import datetime, timedelta

from .base_strategy import BaseStrategy, Opportunity, StrategyStatus
from .risk_manager import RiskManager
from .portfolio import Portfolio

logger = logging.getLogger(__name__)


@dataclass
class RegimeState:
    """Состояние рынка для принятия решений."""
    total_liquidity: float = 0.0         # Суммарная ликвидность активных рынков
    realized_vol: float = 0.0            # Rolling volatility топ-рынков
    news_activity: float = 0.0           # Активность новостей за 15 мин (0..1)
    capital_used_pct: float = 0.0        # % капитала в позициях
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class RouterConfig:
    """Конфигурация роутера."""
    scan_interval_sec: int = 60           # Интервал между циклами
    vol_kill_threshold: float = 0.05      # При превышении — отключаем MM
    news_lookback_min: int = 15           # Окно для анализа новостей
    signal_max_age_min: int = 5           # Макс возраст сигнала для S3
    mean_rev_max_positions: int = 3       # Макс одновременных позиций S4
    mean_rev_min_free_capital_pct: float = 0.30  # Мин свободного капитала для S4
    max_daily_dd: float = -0.03          # GLOBAL kill-switch (%)


class RegimeRouter:
    """
    Regime Router — диспетчер бота.
    Каждые scan_interval_sec:
    1. Собирает глобальные метрики рынка
    2. Параллельно опрашивает все стратегии (scan())
    3. Ранжирует возможности по формуле
    4. Применяет правила переключения
    5. Передаёт в executor
    """

    # Мультипликаторы приоритета стратегий
    STRATEGY_MULTIPLIERS = {
        "S1_ARBITRAGE": 1.5,
        "S2_MARKET_MAKING": 1.0,
        "S3_SIGNAL_TRADING": 1.2,
        "S4_MEAN_REVERSION": 0.8,
    }

    def __init__(
        self,
        strategies: List[BaseStrategy],
        risk_manager: RiskManager,
        portfolio: Portfolio,
        config: RouterConfig
    ):
        self.strategies = {s.__class__.__name__: s for s in strategies}
        self.risk_manager = risk_manager
        self.portfolio = portfolio
        self.config = config
        self.state = RegimeState()
        self._running = False
        self._last_news_check = datetime.min

    async def start(self) -> None:
        """Запускает главный цикл роутера."""
        self._running = True
        logger.info("RegimeRouter started")

        while self._running:
            try:
                await self._cycle()
            except Exception as e:
                logger.error(f"Router cycle error: {e}")

            await asyncio.sleep(self.config.scan_interval_sec)

    async def stop(self) -> None:
        """Останавливает роутер."""
        self._running = False
        logger.info("RegimeRouter stopped")

    async def _cycle(self) -> None:
        """
        Один цикл роутера: gather metrics → scan → rank → filter → execute.
        """
        # 1. Собираем метрики рынка
        await self._gather_market_metrics()

        # 2. Проверяем global kill-switch
        if self._check_global_kill_switch():
            logger.warning("Global kill-switch triggered! All strategies paused.")
            for s in self.strategies.values():
                s.pause()
            return

        # 3. Параллельно сканируем все стратегии
        all_opportunities = await self._scan_all_strategies()

        if not all_opportunities:
            logger.debug("No opportunities found")
            return

        # 4. Ранжируем по скору
        ranked = self._rank_opportunities(all_opportunities)

        # 5. Применяем правила переключения
        filtered = self._apply_switching_rules(ranked)

        # 6. Лимитируем и передаём в executor
        await self._execute_filtered(filtered)

    async def _gather_market_metrics(self) -> None:
        """
        Собирает глобальные метрики рынка:
        - общая ликвидность
        - волатильность
        - активность новостей
        - загруженность капитала
        """
        # TODO: получить из data feeds
        # Пока заглушка — потом подключим clob_feed и news_feed
        self.state.timestamp = datetime.now()
        self.state.capital_used_pct = self.portfolio.used_capital_pct()

    def _check_global_kill_switch(self) -> bool:
        """
        Проверяет дневную просадку.
        Если > max_daily_dd — все стратегии в режим "только закрытие".
        """
        daily_pnl_pct = self.portfolio.daily_pnl_pct()
        return daily_pnl_pct < self.config.max_daily_dd

    async def _scan_all_strategies(self) -> List[Opportunity]:
        """
        Параллельно опрашивает все активные стратегии.
        """
        tasks = []
        for name, strategy in self.strategies.items():
            if strategy.is_active():
                tasks.append(self._scan_strategy(name, strategy))

        results = await asyncio.gather(*tasks, return_exceptions=True)

        opportunities = []
        for result in results:
            if isinstance(result, list):
                opportunities.extend(result)
            elif isinstance(result, Exception):
                logger.error(f"Strategy scan error: {result}")

        return opportunities

    async def _scan_strategy(self, name: str, strategy: BaseStrategy) -> List[Opportunity]:
        """Опрашивает одну стратегию."""
        try:
            return await strategy.scan()
        except Exception as e:
            logger.error(f"{name} scan() failed: {e}")
            return []

    def _rank_opportunities(self, opportunities: List[Opportunity]) -> List[Opportunity]:
        """
        Ранжирует возможности по формуле:
        score = expected_edge × confidence − λ × risk_score

        С мультипликаторами приоритета стратегий.
        """
        for opp in opportunities:
            multiplier = self.STRATEGY_MULTIPLIERS.get(opp.strategy, 1.0)
            opp.score = (
                opp.expected_edge
                * opp.confidence
                - 0.1 * opp.risk_score
            ) * multiplier

        return sorted(opportunities, key=lambda x: x.score, reverse=True)

    def _apply_switching_rules(self, opportunities: List[Opportunity]) -> List[Opportunity]:
        """
        Применяет правила переключения режимов.
        """
        filtered = []

        for opp in opportunities:
            # Арбитраж всегда имеет приоритет
            if opp.strategy == "S1_ARBITRAGE":
                filtered.append(opp)
                continue

            # Market-making отключается при высокой волатильности
            if opp.strategy == "S2_MARKET_MAKING":
                if self.state.realized_vol > self.config.vol_kill_threshold:
                    logger.info(f"S2 skipped: vol {self.state.realized_vol:.3f} > threshold")
                    continue

            # Signal-trading: только свежие сигналы
            if opp.strategy == "S3_SIGNAL_TRADING":
                age_min = (datetime.now() - self._last_news_check).total_seconds() / 60
                if age_min > self.config.signal_max_age_min:
                    logger.debug(f"S3 skipped: signal age {age_min:.1f} min > {self.config.signal_max_age_min}")
                    continue

            # Mean-reversion: проверяем лимиты
            if opp.strategy == "S4_MEAN_REVERSION":
                if self.state.capital_used_pct > (1 - self.config.mean_rev_min_free_capital_pct):
                    logger.debug("S4 skipped: insufficient free capital")
                    continue

                active_s4 = sum(1 for o in opportunities if o.strategy == "S4_MEAN_REVERSION")
                if active_s4 > self.config.mean_rev_max_positions:
                    logger.debug(f"S4 skipped: max positions {self.config.mean_rev_max_positions}")
                    continue

            filtered.append(opp)

        return filtered

    async def _execute_filtered(self, opportunities: List[Opportunity]) -> None:
        """
        Лимитирует по risk_manager и передаёт в executor.
        """
        for opp in opportunities:
            # Проверяем лимиты риск-менеджера
            if not self.risk_manager.can_open_position(
                opp.market_id,
                opp.capital_required,
                opp.risk_score
            ):
                logger.debug(f"Risk manager blocked: {opp.market_id}")
                continue

            # Размер позиции
            size = self.risk_manager.size_position(
                opp.capital_required,
                opp.risk_score,
                self.portfolio
            )

            # Исполняем
            for strategy in self.strategies.values():
                if strategy.__class__.__name__.lower() in opp.strategy.lower():
                    await strategy.execute(opp, size)
                    break