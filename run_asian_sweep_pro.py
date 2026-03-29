"""
Asian Sweep Pro — M15 Backtest Runner
=====================================
Aggregate M5 data → M15, then run Asian Sweep Pro strategy.

Usage:
    python3 run_asian_sweep_pro.py              # Default
    python3 run_asian_sweep_pro.py --no-split   # Single TP instead of split
    python3 run_asian_sweep_pro.py --optimize   # Grid search
"""

import sys
import os
import json
import argparse
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).parent))

from backtest.engine import BacktestEngine
from backtest.data import HistoricalData
from backtest.strategy import Bar
from backtest.metrics import PerformanceMetrics
from backtest.report import BacktestReport
from backtest.asian_sweep_pro import AsianSweepPro

DATA_DIR = Path(__file__).parent / "data"
M5_CSV = DATA_DIR / "xauusd_m5_1year.csv"
RESULTS_DIR = Path(__file__).parent / "backtest_results"


def aggregate_m5_to_m15(m5_bars: list) -> list:
    """Aggregate M5 bars to M15 bars."""
    m15_bars = []
    bucket = []

    for bar in m5_bars:
        bucket.append(bar)

        # M15 bar completes at :00, :15, :30, :45
        if bar.time.minute % 15 == 10:  # M5 bar ending at :10, :25, :40, :55
            # Actually, check if we have 3 bars in bucket
            pass

        # Simpler: group every 3 M5 bars
        if len(bucket) == 3:
            m15_bar = Bar(
                time=bucket[0].time,
                open=bucket[0].open,
                high=max(b.high for b in bucket),
                low=min(b.low for b in bucket),
                close=bucket[-1].close,
                volume=sum(b.volume for b in bucket),
                index=len(m15_bars),
            )
            m15_bars.append(m15_bar)
            bucket = []

    # Handle remaining bars
    if bucket:
        m15_bar = Bar(
            time=bucket[0].time,
            open=bucket[0].open,
            high=max(b.high for b in bucket),
            low=min(b.low for b in bucket),
            close=bucket[-1].close,
            volume=sum(b.volume for b in bucket),
            index=len(m15_bars),
        )
        m15_bars.append(m15_bar)

    return m15_bars


def run_backtest(params: dict = None, balance: float = 10_000,
                 verbose: bool = True):
    """Run Asian Sweep Pro backtest on M15 data."""

    # Load M5 → aggregate to M15
    m5_bars = HistoricalData.from_csv(str(M5_CSV))
    m15_bars = aggregate_m5_to_m15(m5_bars)
    print(f"  Aggregated to {len(m15_bars)} M15 bars")

    strategy = AsianSweepPro(**(params or {}))

    engine = BacktestEngine(
        initial_balance=balance,
        commission_per_lot=7.0,
        spread_points=20,       # 2 pips on XAU
        point_value=0.001,      # XAUUSD: 0.01 lot × $1 move = $0.10
        slippage_points=5,
    )

    result = engine.run(strategy, m15_bars, warmup_bars=200)
    metrics = PerformanceMetrics(result)

    if verbose:
        report = BacktestReport(result, metrics, "Asian Sweep Pro — XAUUSD M15")
        report.print_summary()
        report.print_trade_list(last_n=20)

    return result, metrics


def run_optimize(balance: float = 10_000):
    """Grid search key parameters."""

    m5_bars = HistoricalData.from_csv(str(M5_CSV))
    m15_bars = aggregate_m5_to_m15(m5_bars)
    print(f"  Aggregated to {len(m15_bars)} M15 bars\n")

    param_grid = {
        "min_sweep_pips": [0.5, 1.0, 1.5, 2.0],
        "sl_buffer_pips": [1.0, 1.5, 2.0],
        "confirm_body_min": [0.30, 0.40, 0.50],
        "max_confirm_bars": [2, 3, 4],
    }

    # Generate all combinations
    import itertools
    keys = list(param_grid.keys())
    values = list(param_grid.values())
    combinations = list(itertools.product(*values))

    print(f"  Testing {len(combinations)} combinations...\n")

    results = []
    for i, combo in enumerate(combinations):
        params = dict(zip(keys, combo))

        strategy = AsianSweepPro(**params)
        engine = BacktestEngine(
            initial_balance=balance,
            commission_per_lot=7.0,
            spread_points=20,
            point_value=0.001,
            slippage_points=5,
        )

        result = engine.run(strategy, m15_bars, warmup_bars=200)
        metrics = PerformanceMetrics(result)

        if metrics.total_trades < 10:
            continue

        # Score: Sharpe-like but with PF weighting
        score = 0
        if metrics.profit_factor > 0 and metrics.max_drawdown_pct > 0:
            score = (metrics.profit_factor * metrics.win_rate / 100
                     * metrics.net_profit / max(metrics.max_drawdown, 1))

        results.append({
            "params": params,
            "trades": metrics.total_trades,
            "win_rate": round(metrics.win_rate, 1),
            "pf": round(metrics.profit_factor, 2),
            "net": round(metrics.net_profit, 2),
            "dd": round(metrics.max_drawdown_pct, 1),
            "sharpe": metrics.sharpe_ratio,
            "score": round(score, 4),
        })

    # Sort by score
    results.sort(key=lambda x: -x["score"])

    print(f"\n{'='*80}")
    print(f"  TOP 10 RESULTS")
    print(f"{'='*80}")
    print(f"  {'Rank':>4} {'Trades':>6} {'WR%':>6} {'PF':>6} {'Net$':>8} {'DD%':>6} {'Score':>8}  Params")
    print(f"  {'-'*76}")

    for i, r in enumerate(results[:10]):
        params_str = "  ".join(f"{k}={v}" for k, v in r["params"].items())
        print(f"  #{i+1:3d} {r['trades']:>6} {r['win_rate']:>5.1f}% {r['pf']:>5.2f} "
              f"${r['net']:>+7.2f} {r['dd']:>5.1f}% {r['score']:>7.4f}  {params_str}")

    # Save
    os.makedirs(RESULTS_DIR, exist_ok=True)
    out_path = RESULTS_DIR / "asian_sweep_pro_optimize.json"
    with open(out_path, "w") as f:
        json.dump(results[:20], f, indent=2)
    print(f"\n  Saved → {out_path}")

    return results


def main():
    parser = argparse.ArgumentParser(description="Asian Sweep Pro — M15 Backtest")
    parser.add_argument("--balance", type=float, default=10_000)
    parser.add_argument("--optimize", action="store_true")
    parser.add_argument("--no-split", action="store_true", help="Single TP instead of split")
    parser.add_argument("--lot", type=float, default=0.1)

    args = parser.parse_args()

    if args.optimize:
        run_optimize(args.balance)
    else:
        params = {"lot": args.lot}
        if args.no_split:
            params["split_tp"] = False
        result, metrics = run_backtest(params, args.balance)

        os.makedirs(RESULTS_DIR, exist_ok=True)
        report = BacktestReport(result, metrics, "Asian Sweep Pro")
        report.export_json(str(RESULTS_DIR / "asian_sweep_pro_result.json"))
        report.export_equity_csv(str(RESULTS_DIR / "asian_sweep_pro_equity.csv"))


if __name__ == "__main__":
    main()
