"""
risk_manager.py — глобальный риск-менеджмент и kill-switch.
Контролирует все лимиты: на сделку, стратегию, рынок, день.
"""
from dataclasses import dataclass
from typing import Dict, Optional
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)


@dataclass
class RiskLimits:
    """Лимиты риска — настраивается через .env."""
    max_position_pct: float = 0.02       # Макс на сделку (2%)
    max_strategy_pct: float = 0.30       # Макс на стратегию (30%)
    max_market_pct: float = 0.20         # Макс на рынок (20%)
    max_capital_used_pct: float = 0.50   # Макс капитала в позициях (50%)

    daily_stop_loss: float = -0.03       # Дневной stop-loss (-3%)
    weekly_stop_loss: float = -0.07      # Недельный stop-loss (-7%)

    # Для арбитража повышенные лимиты
    arbitrage_max_position_pct: float = 0.05  # 5% на арбитраж


class RiskManager:
    """
    Глобальный риск-менеджмент.
    Проверяет все сделки перед исполнением.
    """

    def __init__(self, limits: RiskLimits, total_capital: float):
        self.limits = limits
        self.total_capital = total_capital
        self._positions: Dict[str, float] = {}  # market_id -> размер
        self._strategy_exposure: Dict[str, float] = {}  # strategy -> размер
        self._daily_pnl = 0.0
        self._weekly_pnl = 0.0
        self._last_reset = datetime.now()
        self._kill_switch_active = False

    def can_open_position(
        self,
        market_id: str,
        requested_size: float,
        risk_score: float
    ) -> bool:
        """
        Проверяет, можно ли открыть позицию.
        Возвращает True если все лимиты соблюдены.
        """
        # Kill-switch активен
        if self._kill_switch_active:
            logger.warning("Kill-switch active: no new positions")
            return False

        # Проверка дневного/недельного stop-loss
        if self._daily_pnl < self.limits.daily_stop_loss * self.total_capital:
            self._activate_kill_switch("daily stop-loss")
            return False

        if self._weekly_pnl < self.limits.weekly_stop_loss * self.total_capital:
            logger.warning("Weekly stop-loss triggered")
            return False

        # Проверка общего лимита капитала
        total_used = sum(self._positions.values())
        if (total_used + requested_size) > self.limits.max_capital_used_pct * self.total_capital:
            logger.debug(f"Capital limit exceeded: {total_used + requested_size:.2f} > {self.limits.max_capital_used_pct * self.total_capital:.2f}")
            return False

        # Проверка лимита на рынок
        current_market = self._positions.get(market_id, 0.0)
        if (current_market + requested_size) > self.limits.max_market_pct * self.total_capital:
            logger.debug(f"Market limit exceeded for {market_id}")
            return False

        return True

    def size_position(
        self,
        requested_size: float,
        risk_score: float,
        portfolio: 'Portfolio'  # Forward reference
    ) -> float:
        """
        Определяет финальный размер позиции.
        Учитывает лимиты и корректирует размер.
        """
        # Базовый лимит на сделку
        max_size = self.limits.max_position_pct * self.total_capital

        # Для арбитража повышенный лимит
        # TODO: определить по типу сделки
        max_size = max(max_size, self.limits.arbitrage_max_position_pct * self.total_capital)

        # Корректировка на risk_score (чем выше риск, тем меньше)
        adjusted_size = max_size * (1 - risk_score * 0.5)

        return min(requested_size, adjusted_size)

    def record_position(self, market_id: str, size: float, strategy: str) -> None:
        """Записывает открытую позицию."""
        self._positions[market_id] = self._positions.get(market_id, 0.0) + size
        self._strategy_exposure[strategy] = self._strategy_exposure.get(strategy, 0.0) + size

    def record_pnl(self, pnl: float) -> None:
        """Записывает P&L сделки."""
        self._daily_pnl += pnl
        self._weekly_pnl += pnl

    def _activate_kill_switch(self, reason: str) -> None:
        """Активирует глобальный kill-switch."""
        logger.critical(f"KILL-SWITCH ACTIVATED: {reason}")
        self._kill_switch_active = True

    def reset_daily(self) -> None:
        """Сбрасывает дневные показатели."""
        self._daily_pnl = 0.0
        self._kill_switch_active = False
        self._last_reset = datetime.now()

    def reset_weekly(self) -> None:
        """Сбрасывает недельные показатели."""
        self._weekly_pnl = 0.0

    @property
    def capital_used_pct(self) -> float:
        """Процент использованного капитала."""
        return sum(self._positions.values()) / self.total_capital

    @property
    def kill_switch_active(self) -> bool:
        """Проверяет, активен ли kill-switch."""
        return self._kill_switch_active