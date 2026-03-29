"""
Session Breakout ML — XAUUSD Backtest Runner
=============================================
Chạy backtest chiến lược Session Breakout trên dữ liệu H1 2 năm.

Usage:
    python run_session_breakout.py                    # Default params
    python run_session_breakout.py --optimize          # Grid search tối ưu
    python run_session_breakout.py --compare           # So sánh có/không ML
    python run_session_breakout.py --train-ml          # Collect data + train ML
"""

import sys
import os
import json
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from backtest.engine import BacktestEngine
from backtest.data import HistoricalData
from backtest.metrics import PerformanceMetrics
from backtest.report import BacktestReport
from backtest.session_breakout_ml import SessionBreakoutML


# ── Default data path ─────────────────────────────────────────────────
DATA_DIR = Path(__file__).parent / "data"
DEFAULT_CSV = DATA_DIR / "xauusd_h1_2years.csv"
RESULTS_DIR = Path(__file__).parent / "backtest_results"


def run_backtest(params: dict = None, csv_path: str = None,
                 initial_balance: float = 10_000, verbose: bool = True):
    """Run single backtest with given params."""

    csv_file = csv_path or str(DEFAULT_CSV)
    bars = HistoricalData.from_csv(csv_file)

    default_params = {
        "lot": 0.1,
        "tp_rr": 1.5,               # Lower R:R → hit TP more often
        "tp_atr_max": 2.5,          # Cap TP at 2.5 ATR
        "tp_atr_min": 0.8,
        "breakeven_at": 0.5,        # BE at 50%
        "trail_at": 0.7,
        "trail_step_atr": 0.3,
        "max_hold_bars": 18,        # More time to reach TP
        "max_trades_per_day": 3,
        "sweep_depth_atr": 0.12,    # More sensitive sweep detection
        "sweep_wick_min": 0.45,
        "breakout_body_min": 0.62,
        "breakout_expansion": 1.3,
        "sl_buffer_atr": 0.15,      # Wider SL buffer for sweeps
    }
    if params:
        default_params.update(params)
    strategy = SessionBreakoutML(**default_params)

    engine = BacktestEngine(
        initial_balance=initial_balance,
        commission_per_lot=7.0,
        spread_points=25,       # XAU spread
        point_value=0.001,      # XAUUSD: 0.01 lot = $0.1 per $1 move
        slippage_points=5,
    )

    result = engine.run(strategy, bars, warmup_bars=120)
    metrics = PerformanceMetrics(result)

    if verbose:
        report = BacktestReport(result, metrics, "Session Breakout ML — XAUUSD H1")
        report.print_summary()
        report.print_trade_list(last_n=15)

    return result, metrics


def run_optimize(csv_path: str = None, initial_balance: float = 10_000):
    """Grid search optimization."""
    from backtest.optimizer import StrategyOptimizer

    csv_file = csv_path or str(DEFAULT_CSV)
    bars = HistoricalData.from_csv(csv_file)

    # Parameter grid — focused on key params
    param_grid = {
        "sweep_depth_atr": [0.15, 0.25, 0.35],
        "sweep_wick_min": [0.45, 0.50, 0.55],
        "breakout_body_min": [0.50, 0.55, 0.60],
        "tp_rr": [1.5, 2.0, 2.5],
        "sl_buffer_atr": [0.10, 0.15, 0.20],
        "breakeven_at": [0.4, 0.5, 0.6],
    }

    def create_strategy(params):
        return SessionBreakoutML(**params)

    optimizer = StrategyOptimizer(
        strategy_factory=create_strategy,
        bars=bars,
        initial_balance=initial_balance,
        commission=7.0,
        spread=25,
        warmup=120,
    )

    print("\n" + "=" * 70)
    print("  GRID SEARCH OPTIMIZATION — Session Breakout ML")
    print("=" * 70)

    results = optimizer.grid_search(param_grid, score_by="sharpe", top_n=10)

    report = BacktestReport(results[0].result, results[0].metrics, "Top 1")
    report.print_optimize_results(results)

    # Save results
    os.makedirs(RESULTS_DIR, exist_ok=True)
    save_data = []
    for i, r in enumerate(results):
        save_data.append({
            "rank": i + 1,
            "params": r.params,
            "score": round(r.score, 4),
            "metrics": r.metrics.to_dict(),
        })

    out_path = RESULTS_DIR / "session_breakout_grid_results.json"
    with open(out_path, "w") as f:
        json.dump(save_data, f, ensure_ascii=False, indent=2)
    print(f"\n  Results saved → {out_path}")

    return results


def run_collect_and_train_ml(csv_path: str = None):
    """
    Phase 1: Run strategy without ML → collect trade features
    Phase 2: Train XGBoost on collected data
    Phase 3: Re-run with ML → compare
    """
    from backtest.ml_filter import BreakoutMLFilter, BreakoutDataCollector

    csv_file = csv_path or str(DEFAULT_CSV)
    bars = HistoricalData.from_csv(csv_file)

    print("\n" + "=" * 70)
    print("  PHASE 1: Collecting trade data (no ML)")
    print("=" * 70)

    # Run without ML to collect data
    strategy = SessionBreakoutML(ml_enabled=False)
    collector = BreakoutDataCollector()

    # Monkey-patch strategy to collect features
    original_register = strategy._register_trade

    def patched_register(trade, bar, confidence, session, entry_type):
        original_register(trade, bar, confidence, session, entry_type)
        # Store features for this trade
        atr = strategy.atr(14)
        prev_bar = strategy._bars[-2] if len(strategy._bars) >= 2 else None
        from backtest.gold_candle import GoldCandleAnalyzer
        candle = GoldCandleAnalyzer.analyze(bar, prev_bar, atr)

        range_high = strategy._asian_high if session == "london" else strategy._london_high
        range_low = strategy._asian_low if session == "london" else strategy._london_low

        features = strategy._extract_features(
            bar, range_high, range_low, atr, candle,
            f"{entry_type}_{trade.type.value.lower()}", session
        )
        # Store with trade ID for later matching
        trade._ml_features = features

    strategy._register_trade = patched_register

    # Patch on_trade_close to record outcome
    original_close = strategy.on_trade_close

    def patched_close(trade):
        original_close(trade)
        if hasattr(trade, '_ml_features'):
            hit_tp = trade.profit > 0
            collector.record(trade._ml_features, trade.profit, hit_tp)

    strategy.on_trade_close = patched_close

    engine = BacktestEngine(
        initial_balance=10_000, commission_per_lot=7.0,
        spread_points=25, point_value=0.001, slippage_points=5,
    )
    result_no_ml = engine.run(strategy, bars, warmup_bars=120)
    metrics_no_ml = PerformanceMetrics(result_no_ml)

    report = BacktestReport(result_no_ml, metrics_no_ml, "Session Breakout (No ML)")
    report.print_summary()

    print(f"\n  Collected {len(collector.records)} trade records")

    if len(collector.records) < 30:
        print("  Not enough trades to train ML. Need at least 30.")
        return

    # Save collected data
    os.makedirs(RESULTS_DIR, exist_ok=True)
    collector.save(str(RESULTS_DIR / "session_breakout_ml_data.json"))

    print("\n" + "=" * 70)
    print("  PHASE 2: Training XGBoost model")
    print("=" * 70)

    features_list = []
    labels = []
    for r in collector.records:
        record = r.copy()
        label = record.pop("_label")
        record.pop("_profit", None)
        features_list.append(record)
        labels.append(label)

    ml = BreakoutMLFilter()
    train_result = ml.train(features_list, labels, test_size=0.25)

    # Save model
    model_path = str(RESULTS_DIR / "session_breakout_xgb.joblib")
    ml.save(model_path)

    print("\n" + "=" * 70)
    print("  PHASE 3: Re-running with ML filter")
    print("=" * 70)

    # Run with ML
    strategy_ml = SessionBreakoutML(
        ml_enabled=True,
        ml_min_confidence=0.5,
        ml_full_size_threshold=0.7,
    )
    strategy_ml.ml_filter = ml

    engine2 = BacktestEngine(
        initial_balance=10_000, commission_per_lot=7.0,
        spread_points=25, point_value=0.001, slippage_points=5,
    )
    result_ml = engine2.run(strategy_ml, bars, warmup_bars=120)
    metrics_ml = PerformanceMetrics(result_ml)

    report_ml = BacktestReport(result_ml, metrics_ml, "Session Breakout (WITH ML)")
    report_ml.print_summary()

    # Comparison
    print("\n" + "=" * 70)
    print("  COMPARISON: No ML vs With ML")
    print("=" * 70)
    print(f"  {'Metric':<25} {'No ML':>12} {'With ML':>12} {'Change':>12}")
    print(f"  {'-'*61}")

    comparisons = [
        ("Win Rate", f"{metrics_no_ml.win_rate:.1f}%", f"{metrics_ml.win_rate:.1f}%",
         f"{metrics_ml.win_rate - metrics_no_ml.win_rate:+.1f}%"),
        ("Profit Factor", f"{metrics_no_ml.profit_factor:.2f}", f"{metrics_ml.profit_factor:.2f}",
         f"{metrics_ml.profit_factor - metrics_no_ml.profit_factor:+.2f}"),
        ("Net Profit", f"${metrics_no_ml.net_profit:+.2f}", f"${metrics_ml.net_profit:+.2f}",
         f"${metrics_ml.net_profit - metrics_no_ml.net_profit:+.2f}"),
        ("Max DD%", f"{metrics_no_ml.max_drawdown_pct:.1f}%", f"{metrics_ml.max_drawdown_pct:.1f}%",
         f"{metrics_ml.max_drawdown_pct - metrics_no_ml.max_drawdown_pct:+.1f}%"),
        ("Total Trades", str(metrics_no_ml.total_trades), str(metrics_ml.total_trades),
         str(metrics_ml.total_trades - metrics_no_ml.total_trades)),
        ("Sharpe", f"{metrics_no_ml.sharpe_ratio:.2f}", f"{metrics_ml.sharpe_ratio:.2f}",
         f"{metrics_ml.sharpe_ratio - metrics_no_ml.sharpe_ratio:+.2f}"),
    ]

    for name, v1, v2, change in comparisons:
        print(f"  {name:<25} {v1:>12} {v2:>12} {change:>12}")

    print()


def main():
    parser = argparse.ArgumentParser(description="Session Breakout ML — XAUUSD Backtest")
    parser.add_argument("--csv", default=None, help="Path to XAUUSD H1 CSV")
    parser.add_argument("--balance", type=float, default=10_000, help="Initial balance")
    parser.add_argument("--optimize", action="store_true", help="Run grid search")
    parser.add_argument("--train-ml", action="store_true", help="Collect data + train ML")
    parser.add_argument("--compare", action="store_true", help="Compare with/without ML")

    args = parser.parse_args()

    if args.optimize:
        run_optimize(args.csv, args.balance)
    elif args.train_ml or args.compare:
        run_collect_and_train_ml(args.csv)
    else:
        result, metrics = run_backtest(csv_path=args.csv, initial_balance=args.balance)

        # Save results
        os.makedirs(RESULTS_DIR, exist_ok=True)
        report = BacktestReport(result, metrics, "Session Breakout ML")
        report.export_json(str(RESULTS_DIR / "session_breakout_result.json"))
        report.export_equity_csv(str(RESULTS_DIR / "session_breakout_equity.csv"))


if __name__ == "__main__":
    main()
