"""
Strategy Optimizer — tìm bộ tham số tối ưu cho chiến lược
Hỗ trợ: Grid Search, Random Search, Walk-Forward Analysis
"""
import itertools
import random
import time
from typing import Type, List, Dict, Any, Callable, Optional, Tuple
from .engine import BacktestEngine, BacktestResult
from .metrics import PerformanceMetrics
from .strategy import BaseStrategy


OptimizeTarget = Callable[[PerformanceMetrics], float]


def by_sharpe(m: PerformanceMetrics) -> float:
    return m.sharpe_ratio

def by_profit_factor(m: PerformanceMetrics) -> float:
    return m.profit_factor if m.profit_factor != float("inf") else 10.0

def by_net_profit(m: PerformanceMetrics) -> float:
    return m.net_profit

def by_custom(m: PerformanceMetrics) -> float:
    """Kết hợp nhiều metrics — thường dùng nhất."""
    if m.total_trades < 10:
        return -999  # Loại bỏ chiến lược quá ít lệnh
    pf = min(m.profit_factor, 5.0)  # Cap profit factor
    return pf * m.win_rate / 100 * (1 - m.max_drawdown_pct / 100)


class OptimizeResult:
    def __init__(
        self,
        params: dict,
        score: float,
        metrics: PerformanceMetrics,
        backtest_result: BacktestResult,
    ):
        self.params = params
        self.score = score
        self.metrics = metrics
        self.backtest_result = backtest_result

    def __repr__(self):
        return (
            f"OptimizeResult(score={self.score:.4f}, "
            f"params={self.params}, "
            f"trades={self.metrics.total_trades}, "
            f"win%={self.metrics.win_rate:.1f}, "
            f"PF={self.metrics.profit_factor:.2f}, "
            f"DD%={self.metrics.max_drawdown_pct:.1f})"
        )


class StrategyOptimizer:

    def __init__(
        self,
        strategy_class: Type[BaseStrategy],
        bars: list,
        engine_params: Optional[dict] = None,
        optimize_target: OptimizeTarget = by_custom,
        warmup_bars: int = 0,
    ):
        self.strategy_class = strategy_class
        self.bars = bars
        self.engine_params = engine_params or {}
        self.optimize_target = optimize_target
        self.warmup_bars = warmup_bars
        self.all_results: List[OptimizeResult] = []

    def _run_single(self, params: dict) -> Optional[OptimizeResult]:
        """Chạy một backtest với bộ tham số nhất định."""
        try:
            strategy = self.strategy_class(**params)
            engine = BacktestEngine(**self.engine_params)
            result = engine.run(strategy, self.bars, warmup_bars=self.warmup_bars)
            metrics = PerformanceMetrics(result)
            score = self.optimize_target(metrics)
            return OptimizeResult(params, score, metrics, result)
        except Exception as e:
            return None

    def grid_search(
        self,
        param_grid: Dict[str, List[Any]],
        top_n: int = 10,
        verbose: bool = True,
    ) -> List[OptimizeResult]:
        """
        Grid search tất cả tổ hợp tham số.

        Args:
            param_grid: dict với key là tên param, value là list các giá trị
            top_n: Số kết quả tốt nhất trả về
            verbose: In tiến độ

        Example:
            param_grid = {
                "fast": [5, 10, 15],
                "slow": [20, 30, 50],
                "lot": [0.1],
            }
        """
        keys = list(param_grid.keys())
        values = list(param_grid.values())
        combinations = list(itertools.product(*values))
        total = len(combinations)

        print(f"\n🔍 Grid Search: {total} tổ hợp tham số")
        start = time.time()

        results = []
        for i, combo in enumerate(combinations):
            params = dict(zip(keys, combo))
            result = self._run_single(params)
            if result:
                results.append(result)

            if verbose and (i + 1) % max(1, total // 20) == 0:
                pct = (i + 1) / total * 100
                elapsed = time.time() - start
                eta = elapsed / (i + 1) * (total - i - 1)
                print(f"  {pct:5.1f}%  [{i+1}/{total}]  ETA {eta:.0f}s", end="\r")

        print(f"\n✓ Grid Search hoàn tất trong {time.time()-start:.1f}s  "
              f"({len(results)} kết quả hợp lệ)")

        results.sort(key=lambda r: r.score, reverse=True)
        self.all_results = results
        return results[:top_n]

    def random_search(
        self,
        param_ranges: Dict[str, Tuple],
        n_trials: int = 100,
        top_n: int = 10,
        seed: int = 42,
        verbose: bool = True,
    ) -> List[OptimizeResult]:
        """
        Random search trong không gian tham số liên tục.

        Args:
            param_ranges: dict với value là (min, max) hoặc (min, max, step)
            n_trials: Số lần thử ngẫu nhiên

        Example:
            param_ranges = {
                "fast": (5, 30, 1),       # int với step
                "slow": (20, 100, 5),
                "atr_sl": (0.5, 3.0),     # float
            }
        """
        random.seed(seed)
        print(f"\n🎲 Random Search: {n_trials} trials")
        start = time.time()

        results = []
        for i in range(n_trials):
            params = {}
            for key, spec in param_ranges.items():
                if len(spec) == 3 and isinstance(spec[0], int):
                    lo, hi, step = spec
                    params[key] = random.choice(range(lo, hi + 1, step))
                elif all(isinstance(v, int) for v in spec[:2]) and len(spec) <= 2:
                    params[key] = random.randint(spec[0], spec[1])
                else:
                    params[key] = round(random.uniform(spec[0], spec[1]), 4)

            result = self._run_single(params)
            if result:
                results.append(result)

            if verbose and (i + 1) % max(1, n_trials // 10) == 0:
                print(f"  {(i+1)/n_trials*100:.0f}%  [{i+1}/{n_trials}]", end="\r")

        print(f"\n✓ Random Search hoàn tất trong {time.time()-start:.1f}s")

        results.sort(key=lambda r: r.score, reverse=True)
        self.all_results = results
        return results[:top_n]

    def walk_forward(
        self,
        params: dict,
        n_folds: int = 5,
        train_ratio: float = 0.7,
        verbose: bool = True,
    ) -> Dict[str, Any]:
        """
        Walk-Forward Analysis: kiểm tra tính ổn định của chiến lược.
        Chia data thành N folds, mỗi fold train/test.

        Returns dict với metrics cho từng fold + tổng hợp.
        """
        total_bars = len(self.bars)
        fold_size = total_bars // n_folds

        print(f"\n📊 Walk-Forward Analysis: {n_folds} folds  "
              f"(train={train_ratio:.0%}/test={1-train_ratio:.0%})")

        fold_results = []
        for fold in range(n_folds):
            start_idx = fold * fold_size
            end_idx = start_idx + fold_size if fold < n_folds - 1 else total_bars

            fold_bars = self.bars[start_idx:end_idx]
            split = int(len(fold_bars) * train_ratio)
            train_bars = fold_bars[:split]
            test_bars = fold_bars[split:]

            if len(test_bars) < 20:
                continue

            # Chạy trên test set
            strategy = self.strategy_class(**params)
            engine = BacktestEngine(**self.engine_params)
            result = engine.run(strategy, test_bars, warmup_bars=self.warmup_bars)
            metrics = PerformanceMetrics(result)

            fold_results.append({
                "fold": fold + 1,
                "train_bars": len(train_bars),
                "test_bars": len(test_bars),
                "net_profit": round(metrics.net_profit, 2),
                "return_pct": round(metrics.return_pct, 2),
                "win_rate": round(metrics.win_rate, 1),
                "profit_factor": round(metrics.profit_factor, 2),
                "max_drawdown_pct": metrics.max_drawdown_pct,
                "total_trades": metrics.total_trades,
                "sharpe": metrics.sharpe_ratio,
            })

            if verbose:
                print(f"  Fold {fold+1}: P&L={metrics.net_profit:+.2f}  "
                      f"Win%={metrics.win_rate:.1f}  "
                      f"PF={metrics.profit_factor:.2f}  "
                      f"DD%={metrics.max_drawdown_pct:.1f}")

        if not fold_results:
            return {"error": "Không đủ dữ liệu cho walk-forward"}

        # Tổng hợp
        avg_return = sum(f["return_pct"] for f in fold_results) / len(fold_results)
        avg_pf = sum(f["profit_factor"] for f in fold_results) / len(fold_results)
        avg_win = sum(f["win_rate"] for f in fold_results) / len(fold_results)
        positive_folds = sum(1 for f in fold_results if f["net_profit"] > 0)
        consistency = positive_folds / len(fold_results) * 100

        summary = {
            "folds": fold_results,
            "avg_return_pct": round(avg_return, 2),
            "avg_profit_factor": round(avg_pf, 2),
            "avg_win_rate": round(avg_win, 1),
            "positive_folds": positive_folds,
            "total_folds": len(fold_results),
            "consistency_pct": round(consistency, 1),
        }

        print(f"\n  Tổng kết: Return={avg_return:+.2f}%  "
              f"PF={avg_pf:.2f}  Win%={avg_win:.1f}  "
              f"Consistency={consistency:.0f}%")

        return summary
