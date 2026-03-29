"""
FINAL SYSTEM — Asian Sweep Only + Compound + DD Protection
==========================================================
Chỉ giữ cái có EDGE (Asian sweep, WR 67%, Kelly 16.6%).
Bỏ hết noise (London, Prev Day).
"""

import sys, os, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from backtest.engine import BacktestEngine
from backtest.strategy import Bar
from backtest.data import HistoricalData
from backtest.metrics import PerformanceMetrics
from backtest.report import BacktestReport
from backtest.sweep_master import SweepMaster

DATA_DIR = Path(__file__).parent / "data"
M5_CSV = DATA_DIR / "xauusd_m5_1year.csv"
RESULTS_DIR = Path(__file__).parent / "backtest_results"


def agg_m15(m5_bars):
    m15, buf = [], []
    for b in m5_bars:
        buf.append(b)
        if len(buf) == 3:
            m15.append(Bar(buf[0].time, buf[0].open, max(x.high for x in buf),
                           min(x.low for x in buf), buf[-1].close,
                           sum(x.volume for x in buf), len(m15)))
            buf = []
    return m15


def run_config(risk, balance=10_000, dd_reduce=10, dd_stop=20, label=""):
    bars = agg_m15(HistoricalData.from_csv(str(M5_CSV)))

    strategy = SweepMaster(
        risk_pct=risk,
        max_risk_pct=risk * 1.3,
        use_prev_day=False,         # NO prev day
        ny_entry_start=99,          # Disable NY entry (set to impossible hour)
        ny_entry_end=99,
        min_sweep_pips=1.5,
        sl_buffer_pips=1.0,
        confirm_body_min=0.30,
        max_confirm_bars=3,
        max_trades_per_day=1,       # Strict: 1 trade/day only
        dd_reduce_threshold=dd_reduce,
        dd_stop_threshold=dd_stop,
        dd_recovery_mode=True,
    )

    engine = BacktestEngine(
        initial_balance=balance,
        commission_per_lot=7.0,
        spread_points=20,
        point_value=0.001,
        slippage_points=5,
    )

    result = engine.run(strategy, bars, warmup_bars=250)
    metrics = PerformanceMetrics(result)
    return result, metrics


def main():
    m5_bars = HistoricalData.from_csv(str(M5_CSV))
    print()

    configs = [
        {"risk": 5,  "dd_reduce": 10, "dd_stop": 18, "label": "Conservative"},
        {"risk": 8,  "dd_reduce": 12, "dd_stop": 20, "label": "Half-Kelly"},
        {"risk": 10, "dd_reduce": 15, "dd_stop": 25, "label": "Aggressive"},
        {"risk": 12, "dd_reduce": 15, "dd_stop": 25, "label": "Full Kelly"},
    ]

    print(f"  {'='*85}")
    print(f"  ASIAN SWEEP ONLY — COMPOUND + DD PROTECTION")
    print(f"  {'='*85}")
    print(f"  {'Config':<15} {'Risk%':>5} {'Trades':>6} {'WR%':>6} {'PF':>6} "
          f"{'Net$':>10} {'Ret%':>7} {'MaxDD%':>7} {'$/mo':>8} {'%/mo':>7}")
    print(f"  {'-'*82}")

    best = None
    for cfg in configs:
        result, metrics = run_config(cfg["risk"], dd_reduce=cfg["dd_reduce"],
                                     dd_stop=cfg["dd_stop"])
        monthly = metrics.net_profit / 12
        monthly_pct = monthly / 10_000 * 100

        marker = ""
        if best is None or (metrics.net_profit / max(metrics.max_drawdown_pct, 1) >
                            best[1].net_profit / max(best[1].max_drawdown_pct, 1)):
            best = (cfg, metrics, result)
            marker = " ★"

        print(f"  {cfg['label']:<15} {cfg['risk']:>4}% {metrics.total_trades:>6} "
              f"{metrics.win_rate:>5.1f}% {metrics.profit_factor:>5.2f} "
              f"${metrics.net_profit:>+9.2f} {metrics.return_pct:>+6.1f}% "
              f"{metrics.max_drawdown_pct:>6.1f}% ${monthly:>+7.0f} "
              f"{monthly_pct:>+6.1f}%{marker}")

    print(f"\n  ★ = Best risk-adjusted return (profit / max DD)")

    # Print monthly breakdown for best config
    if best:
        cfg, metrics, result = best
        print(f"\n  {'='*60}")
        print(f"  MONTHLY BREAKDOWN — {cfg['label']} ({cfg['risk']}% risk)")
        print(f"  {'='*60}")

        from collections import defaultdict
        monthly = defaultdict(lambda: {"trades": 0, "pnl": 0.0, "wins": 0})
        for t in result.trades:
            m = t.open_time.strftime("%Y-%m")
            monthly[m]["trades"] += 1
            monthly[m]["pnl"] += t.profit
            if t.profit > 0:
                monthly[m]["wins"] += 1

        cum = 0
        bal = 10_000
        pos_months = 0
        print(f"  {'Month':<10} {'Trades':>6} {'WR%':>6} {'P&L':>10} {'%':>7} {'Balance':>10}")
        print(f"  {'-'*55}")

        for month in sorted(monthly.keys()):
            m = monthly[month]
            wr = 100 * m["wins"] / m["trades"] if m["trades"] else 0
            cum += m["pnl"]
            pct = m["pnl"] / bal * 100
            bal += m["pnl"]
            if m["pnl"] > 0:
                pos_months += 1
            print(f"  {month:<10} {m['trades']:>6} {wr:>5.0f}% "
                  f"${m['pnl']:>+9.2f} {pct:>+6.1f}% ${bal:>9,.0f}")

        total_months = len(monthly)
        avg_pct = metrics.return_pct / total_months
        print(f"  {'-'*55}")
        print(f"  Avg monthly: {avg_pct:+.1f}%")
        print(f"  Positive months: {pos_months}/{total_months}")
        print(f"  Max DD: {metrics.max_drawdown_pct:.1f}%")

        # Save
        os.makedirs(RESULTS_DIR, exist_ok=True)
        report = BacktestReport(result, metrics, f"FINAL — {cfg['label']}")
        report.export_json(str(RESULTS_DIR / "final_result.json"))
        report.export_equity_csv(str(RESULTS_DIR / "final_equity.csv"))


if __name__ == "__main__":
    main()
