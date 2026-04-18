"""
clob_feed.py — Polymarket CLOB API клиент.
Использует REST API для получения цен и стаканов.

Base URL: https://clob.polymarket.com
Gamma API: https://gamma-api.polymarket.com
"""
import aiohttp
import asyncio
import logging
from typing import Dict, Optional, Tuple, List
from datetime import datetime
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class OrderBook:
    """Стакан цен."""
    market_id: str
    token_id: str
    bids: List[Dict]  # [{"price": float, "size": float}, ...]
    asks: List[Dict]  # [{"price": float, "size": float}, ...]
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class Market:
    """Рынок Polymarket."""
    id: str
    question: str
    tokens: List[str]  # YES token, NO token
    market_slug: str
    categories: List[str]
    volumes: Dict[str, float]  # volume in USDC
    end_date_iso: Optional[str] = None

    @property
    def yes_token(self) -> Optional[str]:
        return self.tokens[0] if self.tokens else None

    @property
    def no_token(self) -> Optional[str]:
        return self.tokens[1] if len(self.tokens) > 1 else None


class CLOBFeed:
    """
    Polymarket CLOB API клиент.
    Базовый URL: https://clob.polymarket.com

    Публичные endpoints (без авторизации):
    - GET /orderbook/{token_id}
    - GET /prices/{token_id}
    - GET /midpoint/{token_id}
    - GET /markets (gamma-api)
    """

    BASE_URL = "https://clob.polymarket.com"
    GAMMA_URL = "https://gamma-api.polymarket.com"

    def __init__(self, api_key: str = "", api_secret: str = ""):
        self.api_key = api_key
        self.api_secret = api_secret
        self._session: Optional[aiohttp.ClientSession] = None
        self._order_books: Dict[str, OrderBook] = {}
        self._markets_cache: Dict[str, Market] = {}

    async def _get_session(self) -> aiohttp.ClientSession:
        """Получает или создаёт HTTP сессию."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        """Закрывает сессию."""
        if self._session and not self._session.closed:
            await self._session.close()

    # === MARKETS (Gamma API) ===

    async def get_markets(
        self,
        limit: int = 100,
        closed: bool = False
    ) -> List[Market]:
        """
        Получает список рынков из Gamma API.
        GET /markets

        Gamma API полностью публичная — авторизация не нужна.
        """
        session = await self._get_session()
        url = f"{self.GAMMA_URL}/markets"

        params = {
            "limit": limit,
            "closed": str(closed).lower()
        }

        try:
            async with session.get(url, params=params) as resp:
                if resp.status != 200:
                    logger.warning(f"Gamma API returned {resp.status}")
                    return []

                data = await resp.json()
                markets = []

                for m in data.get("markets", []):
                    try:
                        tokens = m.get("tokens", [])
                        volumes = m.get("volume24hr", {})

                        market = Market(
                            id=m.get("id", ""),
                            question=m.get("question", ""),
                            tokens=tokens,
                            market_slug=m.get("slug", ""),
                            categories=m.get("category", "").split(" ") if m.get("category") else [],
                            volumes=volumes,
                            end_date_iso=m.get("endDate")
                        )
                        markets.append(market)
                    except Exception as e:
                        logger.debug(f"Failed to parse market: {e}")

                return markets

        except Exception as e:
            logger.error(f"Failed to fetch markets: {e}")
            return []

    async def get_market_by_id(self, market_id: str) -> Optional[Market]:
        """Получает один рынок по ID."""
        session = await self._get_session()
        url = f"{self.GAMMA_URL}/markets/{market_id}"

        try:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return None

                data = await resp.json()
                tokens = data.get("tokens", [])

                return Market(
                    id=data.get("id", ""),
                    question=data.get("question", ""),
                    tokens=tokens,
                    market_slug=data.get("slug", ""),
                    categories=data.get("category", "").split(" ") if data.get("category") else [],
                    volumes=data.get("volume24hr", {}),
                    end_date_iso=data.get("endDate")
                )

        except Exception as e:
            logger.error(f"Failed to fetch market {market_id}: {e}")
            return None

    # === ORDERBOOK ===

    async def get_order_book(self, token_id: str) -> Optional[OrderBook]:
        """
        Получает стакан для токена.
        GET /orderbook/{token_id}

        token_id — это ID токена (YES или NO).
        """
        session = await self._get_session()
        url = f"{self.BASE_URL}/orderbook/{token_id}"

        try:
            async with session.get(url) as resp:
                if resp.status != 200:
                    logger.debug(f"Orderbook returned {resp.status} for {token_id}")
                    return None

                data = await resp.json()

                book = OrderBook(
                    market_id=self._find_market_by_token(token_id),
                    token_id=token_id,
                    bids=data.get("bids", []),
                    asks=data.get("asks", [])
                )

                self._order_books[token_id] = book
                return book

        except Exception as e:
            logger.warning(f"Failed to fetch orderbook for {token_id}: {e}")
            return None

    async def get_best_bid_ask(self, token_id: str) -> Tuple[Optional[float], Optional[float]]:
        """
        Возвращает лучший bid и ask для токена.
        """
        book = await self.get_order_book(token_id)
        if not book or not book.bids or not book.asks:
            return None, None

        bid = book.bids[0].get("price") if book.bids else None
        ask = book.asks[0].get("price") if book.asks else None

        return bid, ask

    async def get_mid_price(self, token_id: str) -> Optional[float]:
        """Возвращает среднюю цену (mid price)."""
        bid, ask = await self.get_best_bid_ask(token_id)
        if bid is not None and ask is not None:
            return (bid + ask) / 2
        return None

    async def get_price(self, token_id: str) -> Optional[float]:
        """Возвращает текущую цену (last trade или midpoint)."""
        session = await self._get_session()
        url = f"{self.BASE_URL}/midpoint/{token_id}"

        try:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return float(data.get("price", 0))
        except Exception:
            pass

        return await self.get_mid_price(token_id)

    # === SPREAD ===

    async def get_spread(self, token_id: str) -> Optional[float]:
        """Возвращает спред в центах."""
        session = await self._get_session()
        url = f"{self.BASE_URL}/spread/{token_id}"

        try:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return float(data.get("spread", 0))
        except Exception as e:
            logger.debug(f"Spread fetch failed: {e}")

        bid, ask = await self.get_best_bid_ask(token_id)
        if bid and ask:
            return ask - bid

        return None

    # === HELPER ===

    def _find_market_by_token(self, token_id: str) -> str:
        """Находит market_id по token_id (обратный поиск)."""
        for market_id, book in self._order_books.items():
            if book.token_id == token_id:
                return market_id
        return token_id

    async def get_markets_with_extremes(self, volume_threshold: float = 0) -> List[Dict]:
        """
        Находит рынки с экстремальными ценами (для S4 Mean Reversion).
        Цена ≥ 0.95 или ≤ 0.05.

        Возвращает список dict с market_id, token_id, price, side.
        """
        markets = await self.get_markets(limit=200)

        # Фильтруем по категориям
        # TODO: фильтровать по allowed_categories из config

        extremes = []

        for market in markets:
            if not market.yes_token:
                continue

            # Получаем цену YES токена
            price = await self.get_price(market.yes_token)
            if price is None:
                continue

            # Проверяем экстремум
            if price >= 0.95:
                extremes.append({
                    "market_id": market.id,
                    "yes_token": market.yes_token,
                    "no_token": market.no_token,
                    "price": price,
                    "side": "NO",  # ставим против высокой цены
                    "question": market.question
                })
            elif price <= 0.05:
                extremes.append({
                    "market_id": market.id,
                    "yes_token": market.yes_token,
                    "no_token": market.no_token,
                    "price": price,
                    "side": "YES",  # ставим против низкой цены
                    "question": market.question
                })

        return extremes

    async def get_liquid_markets(self, min_volume: float = 1000) -> List[Market]:
        """
        Находит ликвидные рынки (для S2 Market Making).
        """
        markets = await self.get_markets(limit=200)
        liquid = []

        for market in markets:
            vol = market.volumes.get("mantleUSD", market.volumes.get("usdVolume", 0))
            if vol and float(vol) >= min_volume:
                liquid.append(market)

        return liquid