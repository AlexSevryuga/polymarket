"""
config.py — загрузка и валидация конфигурации из .env
"""
import os
import logging
from dataclasses import dataclass, field
from typing import Optional, List
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class BotConfig(BaseModel):
    """Конфигурация бота."""

    # === API ===
    polymarket_private_key: str = Field(default="")
    polymarket_host: str = Field(default="https://clob.polymarket.com")
    polymarket_chain_id: int = Field(default=137)

    # === Капитал ===
    initial_capital: float = Field(default=50.0, ge=10, le=100000)

    # === Стратегии ===
    s1_enabled: bool = Field(default=True)
    s2_enabled: bool = Field(default=True)
    s3_enabled: bool = Field(default=True)
    s4_enabled: bool = Field(default=True)

    # === Лимиты риска ===
    max_position_pct: float = Field(default=0.02, ge=0.001, le=0.1)
    max_strategy_pct: float = Field(default=0.30, ge=0.01, le=1.0)
    max_market_pct: float = Field(default=0.20, ge=0.01, le=1.0)
    max_capital_used_pct: float = Field(default=0.50, ge=0.1, le=1.0)

    # === Stop-loss ===
    daily_stop_loss_pct: float = Field(default=-0.03, ge=-0.1, le=0)
    weekly_stop_loss_pct: float = Field(default=-0.07, ge=-0.2, le=0)

    # === Арбитраж ===
    arbitrage_fee_buffer: float = Field(default=0.02)

    # === Market Making ===
    mm_min_spread: float = Field(default=0.02)
    mm_vol_threshold: float = Field(default=0.05)

    # === Signal Trading ===
    signal_max_age_min: int = Field(default=5)
    max_false_signals_per_day: int = Field(default=3)
    min_sentiment_threshold: float = Field(default=0.6)

    # === Mean Reversion ===
    mr_volume_threshold: float = Field(default=10000)
    mr_price_extreme: float = Field(default=0.05)
    mr_min_days_to_resolution: int = Field(default=3)
    mr_max_positions: int = Field(default=3)

    # === Категории рынков (whitelist) ===
    allowed_categories: List[str] = Field(default_factory=lambda: ["politics", "sports", "crypto"])

    # === Интервалы ===
    scan_interval_sec: int = Field(default=60)
    reconcile_interval_sec: int = Field(default=300)

    # === Уведомления ===
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None

    class Config:
        extra = "allow"  # allows .env to have extra vars


def load_config() -> BotConfig:
    """
    Загружает конфигурацию из .env файла.
    """
    # Поддержка .env файла
    env_path = os.path.join(os.getcwd(), ".env")

    if os.path.exists(env_path):
        from pydantic_settings import BaseSettings
        # Используем pydantic-settings если есть
        try:
            from pydantic_settings import Settings
            settings = Settings(_env_file=env_path, _env_file_encoding="utf-8")
            config_dict = settings.model_dump()
            return BotConfig(**config_dict)
        except ImportError:
            logger.warning("pydantic-settings not installed, using os.environ")

    # Fallback: читаем из os.environ
    config_dict = {}
    for field_name in BotConfig.model_fields.keys():
        env_var = field_name.upper()
        value = os.environ.get(env_var)
        if value is not None:
            # Пытаемся привести тип
            field_type = BotConfig.model_fields[field_name].annotation
            try:
                if field_type == float:
                    config_dict[field_name] = float(value)
                elif field_type == int:
                    config_dict[field_name] = int(value)
                elif field_type == bool:
                    config_dict[field_name] = value.lower() in ("true", "1", "yes")
                else:
                    config_dict[field_name] = value
            except ValueError:
                config_dict[field_name] = value

    return BotConfig(**config_dict)


def validate_config(config: BotConfig) -> List[str]:
    """
    Валидирует конфигурацию.
    Возвращает список ошибок (пустой если всё ок).
    """
    errors = []

    if config.initial_capital < 10:
        errors.append("initial_capital должен быть >= 10")

    if config.scan_interval_sec < 10:
        errors.append("scan_interval_sec должен быть >= 10")

    if not config.polymarket_api_key:
        errors.append("polymarket_api_key обязателен")

    return errors