"""
base_strategy.py — абстрактный интерфейс стратегии.
Все стратегии должны реализовать этот интерфейс.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Optional
from enum import Enum


class StrategyStatus(Enum):
    """Статус стратегии."""
    ACTIVE = "active"
    PAUSED = "paused"
    DISABLED = "disabled"


@dataclass
class Opportunity:
    """
    Возможность для сделки, возвращаемая scan().
    Все стратегии возвращают этот формат.
    """
    strategy: str              # Название стратегии (S1, S2, S3, S4)
    market_id: str            # ID рынка на Polymarket
    side: str                  # "YES" или "NO"
    expected_edge: float       # Ожидаемый edge в % (напр. 0.02 = 2%)
    confidence: float          # Уверенность 0..1
    capital_required: float    # Сколько нужно USDC
    time_to_resolution: float  # Время до резолюции в часах
    risk_score: float          # Оценка риска 0..1
    metadata: dict = field(default_factory=dict)  # Дополнительные данные


@dataclass
class StrategyConfig:
    """Конфигурация стратегии из .env."""
    enabled: bool = True
    max_position_pct: float = 0.30  # Макс % капитала на стратегию
    max_single_trade_pct: float = 0.02  # Макс % на сделку
    kill_switch_threshold: float = -0.03  # Дневная просадка для остановки


class BaseStrategy(ABC):
    """
    Базовый класс для всех стратегий.
    Каждая стратегия реализует: scan(), score(), size_position(), execute().
    """

    def __init__(self, config: StrategyConfig, portfolio: 'Portfolio'):
        self.config = config
        self.portfolio = portfolio
        self.status = StrategyStatus.ACTIVE
        self._daily_losses = 0.0  # Дневные потери для kill-switch

    @abstractmethod
    async def scan(self) -> List[Opportunity]:
        """
        Сканирует рынки и возвращает список возможностей.
        Вызывается роутером каждые N секунд.
        """
        pass

    @abstractmethod
    def score(self, opportunity: Opportunity) -> float:
        """
        Считает скор для ранжирования возможностей.
        Формула: score = expected_edge × confidence − λ × risk_score
        """
        pass

    @abstractmethod
    def size_position(self, opportunity: Opportunity) -> float:
        """
        Определяет размер позиции на основе капитала и риска.
        """
        pass

    @abstractmethod
    async def execute(self, opportunity: Opportunity, size: float) -> bool:
        """
        Исполняет сделку через executor.
        Возвращает True при успехе.
        """
        pass

    def pause(self) -> None:
        """Приостановить стратегию."""
        self.status = StrategyStatus.PAUSED

    def resume(self) -> None:
        """Возобновить стратегию."""
        self.status = StrategyStatus.ACTIVE

    def disable(self) -> None:
        """Отключить стратегию."""
        self.status = StrategyStatus.DISABLED

    def is_active(self) -> bool:
        """Проверяет, активна ли стратегия."""
        return self.status == StrategyStatus.ACTIVE and self.config.enabled

    def record_loss(self, loss_pct: float) -> None:
        """
        Записывает потерю для отслеживания дневного лимита.
        При превышении порога — стратегия приостанавливается.
        """
        self._daily_losses += loss_pct
        if self._daily_losses < -self.config.kill_switch_threshold:
            self.pause()

    def reset_daily(self) -> None:
        """Сбрасывает дневные потери (вызывается в начале дня)."""
        self._daily_losses = 0.0