"""
portfolio.py — учёт капитала и P&L.
Ведёт позиции, считает прибыль/убыток, предоставляет метрики.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


@dataclass
class Position:
    """Позиция в одном рынке."""
    market_id: str
    side: str                    # "YES" или "NO"
    size: float                  # Размер в USDC
    entry_price: float           # Цена входа
    current_price: float = 0.5   # Текущая цена (обновляется из стакана)
    opened_at: datetime = field(default_factory=datetime.now)
    strategy: str = ""            # Какая стратегия открыла

    @property
    def unrealized_pnl(self) -> float:
        """Нереализованный P&L."""
        if self.side == "YES":
            return (self.current_price - self.entry_price) * self.size
        else:
            return (self.entry_price - self.current_price) * self.size

    @property
    def pnl_pct(self) -> float:
        """P&L в процентах от размера."""
        if self.size == 0:
            return 0.0
        return self.unrealized_pnl / self.size


@dataclass
class DailyStats:
    """Статистика за день."""
    date: datetime
    trades: int = 0
    wins: int = 0
    losses: int = 0
    pnl: float = 0.0
    max_dd: float = 0.0  # Maximum drawdown за день


class Portfolio:
    """
    Учёт капитала, позиций и P&L.
    """

    def __init__(self, initial_capital: float):
        self.initial_capital = initial_capital
        self.current_capital = initial_capital
        self._positions: Dict[str, Position] = {}  # market_id -> Position
        self._closed_positions: List[Position] = []
        self._daily_stats: Dict[str, DailyStats] = {}
        self._daily_start_capital = initial_capital
        self._peak_capital = initial_capital

    def open_position(
        self,
        market_id: str,
        side: str,
        size: float,
        entry_price: float,
        strategy: str
    ) -> Position:
        """
        Открывает новую позицию.
        """
        pos = Position(
            market_id=market_id,
            side=side,
            size=size,
            entry_price=entry_price,
            strategy=strategy
        )
        self._positions[market_id] = pos
        self.current_capital -= size
        logger.info(f"Opened position: {pos}")
        return pos

    def close_position(self, market_id: str, exit_price: float) -> float:
        """
        Закрывает позицию и возвращает P&L.
        """
        if market_id not in self._positions:
            logger.warning(f"Position {market_id} not found")
            return 0.0

        pos = self._positions[market_id]
        pos.current_price = exit_price
        pnl = pos.unrealized_pnl

        self.current_capital += pos.size + pnl
        self._closed_positions.append(pos)
        del self._positions[market_id]

        logger.info(f"Closed {market_id}: P&L = {pnl:.4f}")
        return pnl

    def update_price(self, market_id: str, price: float) -> None:
        """
        Обновляет текущую цену позиции (для unrealized P&L).
        """
        if market_id in self._positions:
            self._positions[market_id].current_price = price

    def get_position(self, market_id: str) -> Optional[Position]:
        """Возвращает позицию по ID рынка."""
        return self._positions.get(market_id)

    def get_all_positions(self) -> List[Position]:
        """Возвращает все открытые позиции."""
        return list(self._positions.values())

    # === Метрики ===

    def used_capital(self) -> float:
        """Капитал в открытых позициях."""
        return sum(p.size for p in self._positions.values())

    def free_capital(self) -> float:
        """Свободный капитал."""
        return self.current_capital

    def used_capital_pct(self) -> float:
        """Процент капитала в позициях."""
        if self.initial_capital == 0:
            return 0.0
        return self.used_capital() / self.initial_capital

    def daily_pnl_pct(self) -> float:
        """Дневной P&L в процентах."""
        if self._daily_start_capital == 0:
            return 0.0
        return (self.current_capital - self._daily_start_capital) / self._daily_start_capital

    def total_pnl_pct(self) -> float:
        """Общий P&L в процентах от начального капитала."""
        if self.initial_capital == 0:
            return 0.0
        return (self.current_capital - self.initial_capital) / self.initial_capital

    @property
    def peak_capital(self) -> float:
        """Исторический пик капитала (для max drawdown)."""
        if self.current_capital > self._peak_capital:
            self._peak_capital = self.current_capital
        return self._peak_capital

    def current_drawdown(self) -> float:
        """Текущий drawdown от пика."""
        if self.peak_capital == 0:
            return 0.0
        return (self.peak_capital - self.current_capital) / self.peak_capital

    def reset_daily(self) -> None:
        """Сбрасывает дневную статистику."""
        self._daily_start_capital = self.current_capital

    def get_stats(self) -> Dict:
        """Возвращает сводную статистику."""
        return {
            "initial_capital": self.initial_capital,
            "current_capital": self.current_capital,
            "total_pnl_pct": self.total_pnl_pct(),
            "daily_pnl_pct": self.daily_pnl_pct(),
            "used_capital": self.used_capital(),
            "free_capital": self.free_capital(),
            "positions_count": len(self._positions),
            "current_drawdown": self.current_drawdown(),
        }