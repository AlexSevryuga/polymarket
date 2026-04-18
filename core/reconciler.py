"""
reconciler.py — сверка позиций с биржей.
Регулярно проверяет соответствие локальных позиций реальному состоянию на Polymarket.
"""
import asyncio
import logging
from datetime import datetime, timedelta
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class Reconciler:
    """
    Сверяет локальные позиции с биржей.
    Выявляет расхождения и корректирует состояние.
    """

    def __init__(self, portfolio: 'Portfolio', executor: 'Executor', clob_feed: 'CLOBFeed'):
        self.portfolio = portfolio
        self.executor = executor
        self.clob_feed = clob_feed
        self._reconcile_interval_sec = 300  # 5 минут
        self._running = False
        self._last_reconcile = datetime.min

    async def start(self) -> None:
        """Запускает фоновую сверку."""
        self._running = True
        logger.info("Reconciler started")

        while self._running:
            try:
                await self._reconcile()
            except Exception as e:
                logger.error(f"Reconcile error: {e}")

            await asyncio.sleep(self._reconcile_interval_sec)

    async def stop(self) -> None:
        """Останавливает сверку."""
        self._running = False
        logger.info("Reconciler stopped")

    async def _reconcile(self) -> None:
        """
        Сверяет локальные позиции с биржей.
        """
        self._last_reconcile = datetime.now()
        positions = self.portfolio.get_all_positions()

        for pos in positions:
            # Получаем актуальное состояние ордеров
            active_orders = self.executor.get_active_orders()

            # Проверяем, есть ли ордера по этому рынку
            market_orders = [o for o in active_orders if o.market_id == pos.market_id]

            if not market_orders and pos in self.portfolio.get_all_positions():
                # Нет активных ордеров но есть позиция — проверить цену
                await self._check_position_price(pos)

    async def _check_position_price(self, pos: 'Position') -> None:
        """
        Проверяет цену позиции и обновляет portfolio.
        """
        try:
            # Получаем текущую цену из стакана
            current_price = await self.clob_feed.get_price(pos.market_id, pos.side)
            if current_price is not None:
                self.portfolio.update_price(pos.market_id, current_price)
                logger.debug(f"{pos.market_id}: entry={pos.entry_price}, current={current_price}")
        except Exception as e:
            logger.warning(f"Failed to check price for {pos.market_id}: {e}")

    async def force_reconcile(self, market_id: str) -> bool:
        """
        Принудительная сверка по конкретному рынку.
        """
        pos = self.portfolio.get_position(market_id)
        if pos:
            await self._check_position_price(pos)
            return True
        return False