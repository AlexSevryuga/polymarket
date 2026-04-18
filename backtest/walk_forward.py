"""
walk_forward.py — Walk-forward анализ для оптимизации параметров.
"""
import logging
from typing import List, Tuple, Optional
from dataclasses import dataclass
from datetime import datetime, timedelta
from copy import deepcopy

logger = logging.getLogger(__name__)


@dataclass
class WFResult:
    """Результат одного walk-forward окна."""
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime
    best_params: dict
    train_sharpe: float
    test_sharpe: float
    test_return_pct: float


class WalkForwardAnalyzer:
    """
    Walk-forward анализ: разбивает историю на окна,
    оптимизирует на train, проверяет на test.
    """

    def __init__(
        self,
        total_days: int = 90,
        train_days: int = 60,
        test_days: int = 15,
        step_days: int = 7
    ):
        self.total_days = total_days
        self.train_days = train_days
        self.test_days = test_days
        self.step_days = step_days

    def generate_windows(self) -> List[Tuple[datetime, datetime, datetime, datetime]]:
        """
        Генерирует окна train/test.
        Returns: [(train_start, train_end, test_start, test_end), ...]
        """
        windows = []
        current = datetime.now() - timedelta(days=self.total_days)

        while current + timedelta(days=self.train_days + self.test_days) <= datetime.now():
            train_start = current
            train_end = train_start + timedelta(days=self.train_days)
            test_start = train_end
            test_end = test_start + timedelta(days=self.test_days)

            if test_end <= datetime.now():
                windows.append((train_start, train_end, test_start, test_end))

            current += timedelta(days=self.step_days)

        return windows

    def optimize_params(
        self,
        train_data: List[dict],
        param_grid: dict,
        objective: callable
    ) -> dict:
        """
        Оптимизирует параметры на train данных.
        objective(candidate_params, train_data) -> score

        Реализует простой grid search.
        Для больших пространств — можно добавить scipy.optimize.
        """
        best_score = float("-inf")
        best_params = None

        # Генерируем комбинации параметров
        import itertools
        keys = list(param_grid.keys())
        values = [param_grid[k] for k in keys]

        for combo in itertools.product(*values):
            params = dict(zip(keys, combo))
            score = objective(params, train_data)

            if score > best_score:
                best_score = score
                best_params = params

        return best_params

    def run(
        self,
        get_train_data: callable,  # (train_start, train_end) -> data
        get_test_data: callable,   # (test_start, test_end) -> data
        backtest_fn: callable,     # (params, data) -> result
        param_grid: dict
    ) -> List[WFResult]:
        """
        Запускает walk-forward анализ.

        Параметры:
        - get_train_data: функция получения train данных
        - get_test_data: функция получения test данных
        - backtest_fn: функция бэктеста с параметрами
        - param_grid: сетка параметров для оптимизации

        Returns: список WFResult для каждого окна
        """
        windows = self.generate_windows()
        results = []

        for i, (train_start, train_end, test_start, test_end) in enumerate(windows):
            logger.info(f"WF Window {i+1}/{len(windows)}: "
                       f"train {train_start.date()} - {train_end.date()}, "
                       f"test {test_start.date()} - {test_end.date()}")

            # Получаем данные
            train_data = get_train_data(train_start, train_end)
            test_data = get_test_data(test_start, test_end)

            if not train_data or not test_data:
                logger.warning(f"Empty data for window {i+1}, skipping")
                continue

            # Оптимизируем на train
            def objective(params, data):
                result = backtest_fn(params, data)
                return result.get("sharpe", 0)

            best_params = self.optimize_params(train_data, param_grid, objective)

            # Тестируем на test
            test_result = backtest_fn(best_params, test_data)

            # Записываем результат
            wf_result = WFResult(
                train_start=train_start,
                train_end=train_end,
                test_start=test_start,
                test_end=test_end,
                best_params=best_params,
                train_sharpe=objective(best_params, train_data),
                test_sharpe=test_result.get("sharpe", 0),
                test_return_pct=test_result.get("return_pct", 0)
            )
            results.append(wf_result)

        return results

    def report(self, results: List[WFResult]) -> str:
        """Генерирует текстовый отчёт."""
        lines = ["=" * 60, "WALK-FORWARD ANALYSIS REPORT", "=" * 60]

        test_sharpes = [r.test_sharpe for r in results]
        test_returns = [r.test_return_pct for r in results]

        lines.append(f"\nWindows analyzed: {len(results)}")
        lines.append(f"Avg Test Sharpe: {sum(test_sharpes)/len(test_sharpes):.2f}")
        lines.append(f"Avg Test Return: {sum(test_returns)/len(test_returns):.2f}%")
        lines.append(f"Best Test Sharpe: {max(test_sharpes):.2f}")
        lines.append(f"Worst Test Sharpe: {min(test_sharpes):.2f}")

        lines.append("\n" + "-" * 60)
        lines.append(f"{'Window':<30} {'Train Sharpe':<12} {'Test Sharpe':<12} {'Test Return'}")
        lines.append("-" * 60)

        for r in results:
            window = f"{r.train_end.date()} - {r.test_end.date()}"
            lines.append(f"{window:<30} {r.train_sharpe:<12.2f} {r.test_sharpe:<12.2f} {r.test_return_pct:.2f}%")

        lines.append("=" * 60)

        return "\n".join(lines)