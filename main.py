"""
main.py — точка входа для бота.
"""
import asyncio
import logging
import signal
import sys

from core.router import RegimeRouter, RouterConfig
from core.risk_manager import RiskManager, RiskLimits
from core.portfolio import Portfolio
from core.executor import Executor
from core.reconciler import Reconciler

from strategies.arbitrage import ArbitrageStrategy
from strategies.market_making import MarketMakingStrategy
from strategies.signal_trading import SignalTradingStrategy
from strategies.mean_reversion import MeanReversionStrategy

from data.clob_feed import CLOBFeed
from data.news_feed import AggregatedNewsFeed

from infra.config import load_config, validate_config
from infra.logger import SQLiteLogger
from infra.monitor import Monitor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger(__name__)


class PolyBot:
    """Главный класс бота."""

    def __init__(self):
        self.config = None
        self.router = None
        self._running = False

    def initialize(self) -> None:
        """Инициализирует все компоненты."""
        logger.info("Initializing PolyBot...")

        # Загружаем конфиг
        self.config = load_config()
        errors = validate_config(self.config)
        if errors:
            for e in errors:
                logger.error(f"Config error: {e}")
            raise ValueError("Invalid configuration")

        # Инициализируем portfolio
        portfolio = Portfolio(initial_capital=self.config.initial_capital)

        # Инициализируем risk manager
        risk_limits = RiskLimits(
            max_position_pct=self.config.max_position_pct,
            max_strategy_pct=self.config.max_strategy_pct,
            max_market_pct=self.config.max_market_pct,
            max_capital_used_pct=self.config.max_capital_used_pct,
            daily_stop_loss=self.config.daily_stop_loss_pct,
            weekly_stop_loss=self.config.weekly_stop_loss_pct
        )
        risk_manager = RiskManager(risk_limits, self.config.initial_capital)

        # Инициализируем executor
        executor = Executor(
            host=self.config.polymarket_host,
            key=self.config.polymarket_private_key,
            chain_id=self.config.polymarket_chain_id
        )
        executor.initialize()

        # Инициализируем CLOB feed
        clob_feed = CLOBFeed(
            api_key=self.config.polymarket_private_key,
            api_secret=""  # не используется для public endpoints
        )

        # Инициализируем news feed
        news_feed = AggregatedNewsFeed()

        # Инициализируем стратегии
        strategies = []

        if self.config.s1_enabled:
            s1_config = self._make_strategy_config("s1")
            s1 = ArbitrageStrategy(s1_config, portfolio, self.config.arbitrage_fee_buffer)
            s1.set_clob_feed(clob_feed)
            strategies.append(s1)

        if self.config.s2_enabled:
            s2_config = self._make_strategy_config("s2")
            s2 = MarketMakingStrategy(
                s2_config, portfolio,
                min_spread=self.config.mm_min_spread,
                vol_threshold=self.config.mm_vol_threshold
            )
            s2.set_clob_feed(clob_feed)
            strategies.append(s2)

        if self.config.s3_enabled:
            s3_config = self._make_strategy_config("s3")
            s3 = SignalTradingStrategy(
                s3_config, portfolio,
                signal_max_age_min=self.config.signal_max_age_min,
                max_false_signals_per_day=self.config.max_false_signals_per_day,
                min_sentiment_threshold=self.config.min_sentiment_threshold
            )
            s3.set_news_feed(news_feed)
            strategies.append(s3)

        if self.config.s4_enabled:
            s4_config = self._make_strategy_config("s4")
            s4 = MeanReversionStrategy(
                s4_config, portfolio,
                volume_threshold=self.config.mr_volume_threshold,
                price_extreme_threshold=self.config.mr_price_extreme,
                min_days_to_resolution=self.config.mr_min_days_to_resolution,
                max_positions=self.config.mr_max_positions
            )
            s4.set_clob_feed(clob_feed)
            strategies.append(s4)

        # Инициализируем router
        router_config = RouterConfig(
            scan_interval_sec=self.config.scan_interval_sec,
            vol_kill_threshold=self.config.mm_vol_threshold
        )
        self.router = RegimeRouter(
            strategies=strategies,
            risk_manager=risk_manager,
            portfolio=portfolio,
            config=router_config
        )

        # Инициализируем reconciler
        self.reconciler = Reconciler(portfolio, executor, clob_feed)

        # Инициализируем логгер
        self.sqlite_logger = SQLiteLogger()

        # Инициализируем монитор
        self.monitor = Monitor()
        if self.config.telegram_bot_token and self.config.telegram_chat_id:
            self.monitor.setup_telegram(
                self.config.telegram_bot_token,
                self.config.telegram_chat_id
            )

        logger.info(f"PolyBot initialized with {len(strategies)} strategies")

    def _make_strategy_config(self, prefix: str) -> 'StrategyConfig':
        """Создаёт StrategyConfig из основного конфига."""
        from core.base_strategy import StrategyConfig
        return StrategyConfig(
            enabled=True,
            max_position_pct=getattr(self.config, f"{prefix}_max_position_pct", 0.02),
            max_single_trade_pct=self.config.max_position_pct,
            kill_switch_threshold=self.config.daily_stop_loss_pct
        )

    async def start(self) -> None:
        """Запускает бота."""
        self._running = True
        logger.info("PolyBot starting...")

        # Коннектимся к CLOB
        try:
            await self.router.strategies["ArbitrageStrategy"]._clob_feed.connect()
        except Exception as e:
            logger.warning(f"CLOB connection deferred: {e}")

        # Запускаем router
        router_task = asyncio.create_task(self.router.start())

        # Запускаем reconciler
        reconcile_task = asyncio.create_task(self.reconciler.start())

        logger.info("PolyBot running")

        # Ждём сигнала остановки
        try:
            await asyncio.gather(router_task, reconcile_task)
        except asyncio.CancelledError:
            logger.info("PolyBot stopping...")

    async def stop(self) -> None:
        """Останавливает бота."""
        self._running = False
        logger.info("PolyBot shutting down...")

        await self.router.stop()
        await self.reconciler.stop()

        # Отменяем все ордера
        executor = Executor(self.config.polymarket_api_key, self.config.polymarket_api_secret)
        cancelled = await executor.cancel_all()
        logger.info(f"Cancelled {cancelled} orders")

        self.sqlite_logger.close()
        logger.info("PolyBot stopped")


# === Главная точка входа ===

bot = PolyBot()

def signal_handler(sig, frame):
    logger.info("Received shutdown signal")
    asyncio.create_task(bot.stop())
    sys.exit(0)

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


def main():
    bot.initialize()
    asyncio.run(bot.start())


if __name__ == "__main__":
    main()