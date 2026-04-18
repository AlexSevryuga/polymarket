"""
engine.py — Backtest движок.
Симулирует торговлю с fee, slippage, historical data.
"""
import logging
from dataclasses import dataclass, field
from typing import List, Dict, Optional
from datetime import datetime, timedelta
from enum import Enum

logger = logging.getLogger(__name__)


class BacktestMode(Enum):
    """Режим бэктеста."""
    HISTORICAL = "historical"  # По историческим данным
    WALK_FORWARD = "walk_forward"  # Walk-forward анализ


@dataclass
class BacktestConfig:
    """Конфигурация бэктеста."""
    mode: BacktestMode = BacktestMode.HISTORICAL
    start_date: datetime = field(default_factory=lambda: datetime.now() - timedelta(days=30))
    end_date: datetime = field(default_factory=datetime.now)
    initial_capital: float = 50.0
    fee_per_trade: float = 0.02  # 2%
    slippage_bps: float = 5  # 5 basis points
    commission_pct: float = 0.0  # дополнительная комиссия


@dataclass
class BacktestResult:
    """Результат бэктеста."""
    total_return_pct: float = 0.0
    sharpe_ratio: float = 0.0
    max_drawdown_pct: float = 0.0
    win_rate: float = 0.0
    total_trades: int = 0
    avg_hold_hours: float = 0.0
    strategy_contribution: Dict[str, float] = field(default_factory=dict)
    equity_curve: List[Dict] = field(default_factory=list)


class BacktestEngine:
    """
    Движок для бэктеста стратегий.
    Симулирует исполнение ордеров с учётом fee и slippage.
    """

    def __init__(self, config: BacktestConfig):
        self.config = config
        self._capital = config.initial_capital
        self._positions: List[Dict] = []
        self._trades: List[Dict] = []
        self._equity_curve: List[Dict] = []
        self._peak_capital = config.initial_capital

    def reset(self) -> None:
        """Сбрасывает состояние перед новым прогоном."""
        self._capital = self.config.initial_capital
        self._positions = []
        self._trades = []
        self._equity_curve = []
        self._peak_capital = self.config.initial_capital

    def simulate_order(
        self,
        market_id: str,
        side: str,
        size: float,
        price: float,
        timestamp: datetime,
        strategy: str
    ) -> Dict:
        """
        Симулирует исполнение ордера с fee и slippage.
        Возвращает информацию о сделке.
        """
        # Slippage: немного ухудшаем цену
        if side == "YES":
            exec_price = price * (1 + self.config.slippage_bps / 10000)
        else:
            exec_price = price * (1 - self.config.slippage_bps / 10000)

        # Fee
        fee = size * self.config.fee_per_trade

        # Итоговая стоимость
        cost = size * exec_price + fee

        # Проверяем капитал
        if cost > self._capital:
            logger.debug(f"Insufficient capital for {market_id}: {cost} > {self._capital}")
            return None

        # Вычитаем из капитала
        self._capital -= cost

        # Записываем позицию
        position = {
            "market_id": market_id,
            "side": side,
            "size": size,
            "entry_price": exec_price,
            "entry_time": timestamp,
            "strategy": strategy,
            "fee": fee
        }
        self._positions.append(position)

        return {
            "executed": True,
            "price": exec_price,
            "fee": fee,
            "cost": cost
        }

    def close_position(
        self,
        market_id: str,
        exit_price: float,
        timestamp: datetime
    ) -> Optional[Dict]:
        """
        Закрывает позицию по рынку.
        """
        # Находим позицию
        position = None
        for i, p in enumerate(self._positions):
            if p["market_id"] == market_id:
                position = p
                self._positions.pop(i)
                break

        if not position:
            return None

        # Slippage при выходе
        if position["side"] == "YES":
            exec_price = exit_price * (1 - self.config.slippage_bps / 10000)
        else:
            exec_price = exit_price * (1 + self.config.slippage_bps / 10000)

        # P&L
        if position["side"] == "YES":
            pnl = (exec_price - position["entry_price"]) * position["size"]
        else:
            pnl = (position["entry_price"] - exec_price) * position["size"]

        # Возвращаем капитал
        self._capital += position["size"] + pnl

        # Fee при закрытии
        exit_fee = position["size"] * self.config.fee_per_trade
        self._capital -= exit_fee

        pnl -= exit_fee

        trade = {
            "market_id": market_id,
            "side": position["side"],
            "size": position["size"],
            "entry_price": position["entry_price"],
            "exit_price": exec_price,
            "entry_time": position["entry_time"],
            "exit_time": timestamp,
            "pnl": pnl,
            "strategy": position["strategy"],
            "duration_hours": (timestamp - position["entry_time"]).total_seconds() / 3600
        }
        self._trades.append(trade)

        return {
            "executed": True,
            "pnl": pnl,
            "exit_price": exec_price
        }

    def record_equity(self, timestamp: datetime) -> None:
        """Записывает точку equity curve."""
        if timestamp > self._peak_capital:
            self._peak_capital = self._capital

        drawdown = (self._peak_capital - self._capital) / self._peak_capital

        self._equity_curve.append({
            "timestamp": timestamp,
            "capital": self._capital,
            "drawdown": drawdown,
            "positions_count": len(self._positions)
        })

    def get_results(self) -> BacktestResult:
        """Вычисляет статистику по результатам."""
        if not self._trades:
            return BacktestResult()

        total_return = (self._capital - self.config.initial_capital) / self.config.initial_capital

        # Win rate
        wins = sum(1 for t in self._trades if t["pnl"] > 0)
        win_rate = wins / len(self._trades) if self._trades else 0

        # Max drawdown
        max_dd = max(e["drawdown"] for e in self._equity_curve) if self._equity_curve else 0

        # Sharpe (упрощённый)
        if len(self._trades) > 1:
            pnls = [t["pnl"] for t in self._trades]
            avg_pnl = sum(pnls) / len(pnls)
            std_pnl = (sum((p - avg_pnl) ** 2 for p in pnls) / len(pnls)) ** 0.5
            sharpe = avg_pnl / std_pnl if std_pnl > 0 else 0
        else:
            sharpe = 0

        # Среднее время удержания
        avg_hold = sum(t["duration_hours"] for t in self._trades) / len(self._trades) if self._trades else 0

        # Вклад стратегий
        strategy_pnl: Dict[str, float] = {}
        for t in self._trades:
            strat = t["strategy"]
            strategy_pnl[strat] = strategy_pnl.get(strat, 0) + t["pnl"]

        return BacktestResult(
            total_return_pct=total_return * 100,
            sharpe_ratio=sharpe,
            max_drawdown_pct=max_dd * 100,
            win_rate=win_rate * 100,
            total_trades=len(self._trades),
            avg_hold_hours=avg_hold,
            strategy_contribution=strategy_pnl,
            equity_curve=self._equity_curve
        )

    def get_trades(self) -> List[Dict]:
        """Возвращает все сделки."""
        return self._trades

    def get_positions(self) -> List[Dict]:
        """Возвращает открытые позиции."""
        return self._positions