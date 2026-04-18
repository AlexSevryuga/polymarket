# Polymarket Multi-Strategy Trading Bot

## Параметры системы
- **Депозит:** $50 USDC
- **Заморозка:** допустима
- **VPS:** Germany (Contabo/Hetzner)
- **Режим:** Все 4 стратегии, RBI methodology
- **Категории:** все (политика/спорт/крипто/прочее)

## Структура проекта
```
polybot/
├── core/
│   ├── base_strategy.py       # Абстрактный интерфейс стратегии
│   ├── router.py              # Regime Router (диспетчер)
│   ├── risk_manager.py        # Глобальный риск-менеджмент
│   ├── executor.py            # Размещение и отмена ордеров
│   ├── reconciler.py          # Сверка позиций
│   └── portfolio.py           # Учёт капитала и P&L
├── strategies/
│   ├── arbitrage.py           # S1: Арбитраж
│   ├── market_making.py       # S2: Маркет-мейкинг
│   ├── signal_trading.py      # S3: Торговля на сигналах
│   └── mean_reversion.py      # S4: Mean Reversion
├── data/
│   ├── clob_feed.py           # Polymarket CLOB WebSocket
│   ├── cross_venue.py         # Кросс-платформенный арбитраж
│   └── news_feed.py           # Новостной фид
├── infra/
│   ├── logger.py              # SQLite логирование
│   ├── monitor.py             # Telegram уведомления
│   └── config.py              # .env и валидация
├── backtest/
│   ├── engine.py              # Симулятор
│   └── walk_forward.py        # Walk-forward анализ
└── tests/
    └── ...
```

## Лимиты риск-менеджмента
| Лимит | Значение | При $50 |
|-------|----------|---------|
| На сделку | 1-2% | $0.50-1 |
| На стратегию | 30% | $15 |
| На рынок | 20% | $10 |
| Дневной stop-loss | -3% | -$1.50 → kill-switch |
| Недельный stop-loss | -7% | -$3.50 → остановка |

## 4 стратегии

### S1: ARBITRAGE (приоритет высший)
- **Триггер:** ask_YES + ask_NO < 1 - fee_buffer (внутри Polymarket) или Δ между Polymarket/Kalshi
- **Lock:** средства замораживаются до резолюции
- **Edge:** ~1-2 цента за вычетом fee

### S2: MARKET_MAKING
- **Триггер:** топ по объёму, spread ≥ 2 цента, волатильность < threshold
- **Логика:** котируем bid/ask, управляем inventory
- **Требования:** ликвидный рынок, время до резолюции > X дней

### S3: SIGNAL_TRADING
- **Триггер:** новостной сигнал < 5 мин, sentiment > threshold
- **Логика:** быстрый вход, тейк по target
- **Ограничение:** дневной лимит ложных срабатываний

### S4: MEAN_REVERSION_ILLIQUID
- **Триггер:** объём < threshold, цена ≥ 0.95 или ≤ 0.05
- **Логика:** против экстремума малым размером, держать до mean
- **Ограничение:** свободный капитал > 30%, не более K позиций