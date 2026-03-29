"""
Sweep Master — Full System Backtest
====================================
Multi-session sweep + compound sizing.

Usage:
    python3 run_sweep_master.py                          # Default 5% risk
    python3 run_sweep_master.py --risk 3                 # Conservative
    python3 run_sweep_master.py --risk 8                 # Aggressive
    python3 run_sweep_master.py --risk 5 --no-prev-day   # No prev day sweep
"""

import sys
import os
import json
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from backtest.engine import BacktestEngine
from backtest.data import HistoricalData
from backtest.strategy import Bar
from backtest.metrics import PerformanceMetrics
from backtest.report import BacktestReport
from backtest.sweep_master import SweepMaster

DATA_DIR = Path(__file__).parent / "data"
M5_CSV = DATA_DIR / "xauusd_m5_1year.csv"
RESULTS_DIR = Path(__file__).parent / "backtest_results"


def aggregate_m5_to_m15(m5_bars: list) -> list:
    m15_bars = []
    bucket = []
    for bar in m5_bars:
        bucket.append(bar)
        if len(bucket) == 3:
            m15_bars.append(Bar(
                time=bucket[0].time,
                open=bucket[0].open,
                high=max(b.high for b in bucket),
                low=min(b.low for b in bucket),
                close=bucket[-1].close,
                volume=sum(b.volume for b in bucket),
                index=len(m15_bars),
            ))
            bucket = []
    if bucket:
        m15_bars.append(Bar(
            time=bucket[0].time,
            open=bucket[0].open,
            high=max(b.high for b in bucket),
            low=min(b.low for b in bucket),
            close=bucket[-1].close,
            volume=sum(b.volume for b in bucket),
            index=len(m15_bars),
        ))
    return m15_bars


def run(risk_pct: float = 5.0, balance: float = 10_000,
        use_prev_day: bool = True):
    """Run Sweep Master backtest."""

    m5_bars = HistoricalData.from_csv(str(M5_CSV))
    m15_bars = aggregate_m5_to_m15(m5_bars)
    print(f"  Aggregated to {len(m15_bars)} M15 bars")

    strategy = SweepMaster(
        risk_pct=risk_pct,
        max_risk_pct=risk_pct * 1.5,
        use_prev_day=use_prev_day,
        # Best params from Asian Sweep Pro optimization
        min_sweep_pips=1.5,
        sl_buffer_pips=1.0,
        confirm_body_min=0.30,
        max_confirm_bars=3,
        max_trades_per_day=2,
        # DD Protection
        dd_reduce_threshold=10.0,
        dd_stop_threshold=20.0,
        dd_recovery_mode=True,
    )

    engine = BacktestEngine(
        initial_balance=balance,
        commission_per_lot=7.0,
        spread_points=20,
        point_value=0.001,
        slippage_points=5,
    )

    result = engine.run(strategy, m15_bars, warmup_bars=250)
    metrics = PerformanceMetrics(result)

    report = BacktestReport(result, metrics,
                            f"Sweep Master — {risk_pct}% Risk — XAUUSD M15")
    report.print_summary()
    report.print_trade_list(last_n=20)

    # Monthly breakdown
    print_monthly_breakdown(result)

    # Save
    os.makedirs(RESULTS_DIR, exist_ok=True)
    report.export_json(str(RESULTS_DIR / "sweep_master_result.json"))
    report.export_equity_csv(str(RESULTS_DIR / "sweep_master_equity.csv"))

    return result, metrics


def print_monthly_breakdown(result):
    """Print monthly P&L breakdown."""
    from collections import defaultdict

    monthly = defaultdict(lambda: {"trades": 0, "pnl": 0.0, "wins": 0})

    for t in result.trades:
        month = t.open_time.strftime("%Y-%m")
        monthly[month]["trades"] += 1
        monthly[month]["pnl"] += t.profit
        if t.profit > 0:
            monthly[month]["wins"] += 1

    print(f"\n  {'='*60}")
    print(f"  MONTHLY BREAKDOWN")
    print(f"  {'='*60}")
    print(f"  {'Month':<10} {'Trades':>6} {'WR%':>6} {'P&L':>10} {'Cum P&L':>10}")
    print(f"  {'-'*48}")

    cum_pnl = 0
    months_positive = 0
    for month in sorted(monthly.keys()):
        m = monthly[month]
        wr = 100 * m["wins"] / m["trades"] if m["trades"] > 0 else 0
        cum_pnl += m["pnl"]
        if m["pnl"] > 0:
            months_positive += 1
        pnl_color = "+" if m["pnl"] >= 0 else ""
        print(f"  {month:<10} {m['trades']:>6} {wr:>5.0f}% "
              f"${m['pnl']:>+9.2f} ${cum_pnl:>+9.2f}")

    total_months = len(monthly)
    avg_monthly = cum_pnl / total_months if total_months > 0 else 0
    pct_positive = 100 * months_positive / total_months if total_months > 0 else 0

    print(f"  {'-'*48}")
    print(f"  Avg monthly P&L: ${avg_monthly:+.2f}")
    print(f"  Positive months: {months_positive}/{total_months} ({pct_positive:.0f}%)")
    print(f"  Monthly P&L % (on initial): {avg_monthly/100:.1f}%")
    print()


def compare_risk_levels(balance: float = 10_000):
    """Compare different risk levels."""

    m5_bars = HistoricalData.from_csv(str(M5_CSV))
    m15_bars = aggregate_m5_to_m15(m5_bars)
    print(f"  Aggregated to {len(m15_bars)} M15 bars\n")

    print(f"  {'='*80}")
    print(f"  RISK LEVEL COMPARISON")
    print(f"  {'='*80}")
    print(f"  {'Risk%':>6} {'Trades':>6} {'WR%':>6} {'PF':>6} {'Net$':>10} "
          f"{'Return%':>8} {'MaxDD%':>7} {'Monthly%':>9}")
    print(f"  {'-'*70}")

    for risk in [2, 3, 5, 8, 10]:
        strategy = SweepMaster(
            risk_pct=risk,
            max_risk_pct=risk * 1.5,
            use_prev_day=False,
            min_sweep_pips=1.5,
            sl_buffer_pips=1.0,
            confirm_body_min=0.30,
            max_confirm_bars=3,
            dd_reduce_threshold=10.0,
            dd_stop_threshold=20.0,
            dd_recovery_mode=True,
        )

        engine = BacktestEngine(
            initial_balance=balance,
            commission_per_lot=7.0,
            spread_points=20,
            point_value=0.001,
            slippage_points=5,
        )

        result = engine.run(strategy, m15_bars, warmup_bars=250)
        metrics = PerformanceMetrics(result)

        monthly_avg = metrics.net_profit / 12 if metrics.total_trades > 0 else 0
        monthly_pct = monthly_avg / balance * 100

        print(f"  {risk:>5}% {metrics.total_trades:>6} {metrics.win_rate:>5.1f}% "
              f"{metrics.profit_factor:>5.2f} ${metrics.net_profit:>+9.2f} "
              f"{metrics.return_pct:>+7.1f}% {metrics.max_drawdown_pct:>6.1f}% "
              f"{monthly_pct:>+8.1f}%")

    print()


def main():
    parser = argparse.ArgumentParser(description="Sweep Master Backtest")
    parser.add_argument("--risk", type=float, default=5.0, help="Risk % per trade")
    parser.add_argument("--balance", type=float, default=10_000)
    parser.add_argument("--no-prev-day", action="store_true")
    parser.add_argument("--compare", action="store_true", help="Compare risk levels")

    args = parser.parse_args()

    if args.compare:
        compare_risk_levels(args.balance)
    else:
        run(args.risk, args.balance, not args.no_prev_day)


if __name__ == "__main__":
    main()
