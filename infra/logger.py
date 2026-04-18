"""
logger.py — структурное логирование в SQLite + файл.
"""
import sqlite3
import logging
import json
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any
from dataclasses import dataclass


@dataclass
class LogEntry:
    """Запись лога."""
    timestamp: datetime
    level: str
    message: str
    strategy: Optional[str] = None
    market_id: Optional[str] = None
    pnl: Optional[float] = None
    metadata: Optional[Dict[str, Any]] = None


class SQLiteLogger:
    """
    Логирование в SQLite базу + файл.
    Хранит историю сделок, решений, ошибок.
    """

    def __init__(self, db_path: str = "polybot.db"):
        self.db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None
        self._setup_db()

    def _setup_db(self) -> None:
        """Создаёт таблицы если их нет."""
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

        cursor = self._conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                strategy TEXT,
                market_id TEXT,
                pnl REAL,
                metadata TEXT
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                strategy TEXT NOT NULL,
                market_id TEXT NOT NULL,
                side TEXT NOT NULL,
                size REAL NOT NULL,
                entry_price REAL NOT NULL,
                exit_price REAL,
                pnl REAL,
                status TEXT NOT NULL,
                metadata TEXT
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS portfolio_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                capital REAL NOT NULL,
                positions_count INTEGER,
                used_capital REAL,
                daily_pnl_pct REAL,
                total_pnl_pct REAL
            )
        """)

        # Индексы для быстрого поиска
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON logs(timestamp)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_trades_market ON trades(market_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_trades_strategy ON trades(strategy)")

        self._conn.commit()

    def log(
        self,
        level: str,
        message: str,
        strategy: Optional[str] = None,
        market_id: Optional[str] = None,
        pnl: Optional[float] = None,
        **metadata
    ) -> None:
        """Записывает в лог."""
        cursor = self._conn.cursor()
        cursor.execute("""
            INSERT INTO logs (timestamp, level, message, strategy, market_id, pnl, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            datetime.now().isoformat(),
            level,
            message,
            strategy,
            market_id,
            pnl,
            json.dumps(metadata) if metadata else None
        ))
        self._conn.commit()

    def log_trade(
        self,
        strategy: str,
        market_id: str,
        side: str,
        size: float,
        entry_price: float,
        status: str,
        exit_price: Optional[float] = None,
        pnl: Optional[float] = None,
        **metadata
    ) -> None:
        """Записывает сделку."""
        cursor = self._conn.cursor()
        cursor.execute("""
            INSERT INTO trades (timestamp, strategy, market_id, side, size, entry_price, exit_price, pnl, status, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            datetime.now().isoformat(),
            strategy,
            market_id,
            side,
            size,
            entry_price,
            exit_price,
            pnl,
            status,
            json.dumps(metadata) if metadata else None
        ))
        self._conn.commit()

    def log_portfolio_snapshot(self, portfolio: 'Portfolio') -> None:
        """Записывает состояние портфеля."""
        stats = portfolio.get_stats()
        cursor = self._conn.cursor()
        cursor.execute("""
            INSERT INTO portfolio_snapshots (timestamp, capital, positions_count, used_capital, daily_pnl_pct, total_pnl_pct)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            datetime.now().isoformat(),
            stats["current_capital"],
            stats["positions_count"],
            stats["used_capital"],
            stats["daily_pnl_pct"],
            stats["total_pnl_pct"]
        ))
        self._conn.commit()

    def get_recent_logs(self, limit: int = 100) -> list:
        """Получает последние логи."""
        cursor = self._conn.cursor()
        cursor.execute("""
            SELECT * FROM logs ORDER BY timestamp DESC LIMIT ?
        """, (limit,))
        return [dict(row) for row in cursor.fetchall()]

    def get_trades(self, market_id: Optional[str] = None, strategy: Optional[str] = None) -> list:
        """Получает сделки с фильтрами."""
        query = "SELECT * FROM trades WHERE 1=1"
        params = []

        if market_id:
            query += " AND market_id = ?"
            params.append(market_id)
        if strategy:
            query += " AND strategy = ?"
            params.append(strategy)

        query += " ORDER BY timestamp DESC"

        cursor = self._conn.cursor()
        cursor.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]

    def close(self) -> None:
        """Закрывает соединение."""
        if self._conn:
            self._conn.close()


class StrategyLogger(logging.Handler):
    """
    Python logging handler который пишет в SQLiteLogger.
    """

    def __init__(self, sqlite_logger: SQLiteLogger, strategy: str = None):
        super().__init__()
        self.sqlite_logger = sqlite_logger
        self.strategy = strategy

    def emit(self, record: logging.LogRecord) -> None:
        """Записывает запись в SQLite."""
        self.sqlite_logger.log(
            level=record.levelname,
            message=self.format(record),
            strategy=self.strategy
        )