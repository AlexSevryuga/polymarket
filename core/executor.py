"""
executor.py — исполнение ордеров через Polymarket ClobClient.
Использует официальный py_clob_client.
"""
import asyncio
import logging
from dataclasses import dataclass
from typing import Optional, Dict, List
from datetime import datetime
from enum import Enum

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import OrderArgs

logger = logging.getLogger(__name__)


class OrderStatus(Enum):
    PENDING = "pending"
    FILLED = "filled"
    PARTIAL = "partial"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass
class Order:
    """Ордер."""
    order_id: Optional[str]
    market_id: str
    token_id: str
    side: str
    size: float
    price: float
    order_type: str = "LIMIT"
    status: OrderStatus = OrderStatus.PENDING
    created_at: datetime = None

    def __post_init__(self):
        if self.created_at is None:
            self.created_at = datetime.now()


@dataclass
class OrderRequest:
    """Запрос на создание ордера."""
    token_id: str
    side: str
    size: float
    price: float
    order_type: str = "LIMIT"


class Executor:
    """
    Executor через ClobClient.
    """

    def __init__(self, host: str = "https://clob.polymarket.com", key: str = "", chain_id: int = 137):
        self.key = key
        self.host = host
        self.chain_id = chain_id
        self._client: Optional[ClobClient] = None
        self._orders: Dict[str, Order] = {}

    def initialize(self) -> None:
        """Инициализирует ClobClient с credentials."""
        if not self.key:
            logger.warning("No private key provided, running in read-only mode")
            return

        self._client = ClobClient(
            host=self.host,
            key=self.key,
            chain_id=self.chain_id
        )

        # Создаём и устанавливаем API creds
        creds = self._client.create_or_derive_api_creds()
        self._client.set_api_creds(creds)

        logger.info("Executor initialized with ClobClient")

    @property
    def client(self) -> Optional[ClobClient]:
        return self._client

    async def place_order(
        self,
        token_id: str,
        side: str,
        size: float,
        price: float,
        order_type: str = "LIMIT"
    ) -> Optional[Order]:
        """
        Размещает ордер.
        """
        if not self._client:
            logger.error("Client not initialized")
            return None

        side_enum = "BUY" if side.upper() == "YES" else "SELL"

        order_args = OrderArgs(
            token_id=token_id,
            side=side_enum,
            size=size,
            price=price,
            order_type=order_type.upper()
        )

        try:
            result = self._client.post_order(order_args)
            logger.info(f"Order placed: {result}")

            order = Order(
                order_id=result.get("orderID") or result.get("id"),
                market_id=self._find_market_by_token(token_id),
                token_id=token_id,
                side=side.upper(),
                size=size,
                price=price,
                order_type=order_type.upper(),
                status=OrderStatus.FILLED
            )
            self._orders[order.order_id] = order
            return order

        except Exception as e:
            logger.error(f"Place order failed: {e}")
            return None

    async def cancel_order(self, order_id: str) -> bool:
        """Отменяет ордер."""
        if not self._client:
            return False

        try:
            result = self._client.cancel_order(order_id)
            if order_id in self._orders:
                self._orders[order_id].status = OrderStatus.CANCELLED
            logger.info(f"Order {order_id} cancelled")
            return True
        except Exception as e:
            logger.error(f"Cancel order failed: {e}")
            return False

    async def cancel_all(self) -> int:
        """Отменяет все ордера."""
        if not self._client:
            return 0

        try:
            result = self._client.cancel_orders()
            count = len(self._orders)
            for order in self._orders.values():
                order.status = OrderStatus.CANCELLED
            logger.info(f"Cancelled {count} orders")
            return count
        except Exception as e:
            logger.error(f"Cancel all failed: {e}")
            return 0

    async def get_orders(self, market_id: Optional[str] = None) -> List[Order]:
        """Получает ордера."""
        if not self._client:
            return []

        try:
            orders_data = self._client.get_orders()
            orders = []

            for o in orders_data:
                order = Order(
                    order_id=o.get("orderID", o.get("id")),
                    market_id=o.get("market_id", ""),
                    token_id=o.get("token_id", ""),
                    side=o.get("side", ""),
                    size=float(o.get("size", 0)),
                    price=float(o.get("price", 0)),
                    order_type=o.get("order_type", "LIMIT"),
                    status=self._parse_status(o.get("status", ""))
                )
                orders.append(order)

            return orders

        except Exception as e:
            logger.error(f"Get orders failed: {e}")
            return []

    def get_active_orders(self) -> List[Order]:
        """Активные ордера из кэша."""
        return [o for o in self._orders.values() if o.status == OrderStatus.PENDING]

    def _find_market_by_token(self, token_id: str) -> str:
        return token_id

    @staticmethod
    def _parse_status(s: str) -> OrderStatus:
        mapping = {
            "OPEN": OrderStatus.PENDING,
            "FILLED": OrderStatus.FILLED,
            "PARTIAL": OrderStatus.PARTIAL,
            "CANCELLED": OrderStatus.CANCELLED,
        }
        return mapping.get(s.upper(), OrderStatus.PENDING)