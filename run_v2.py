"""
Sweep Master V2 — Multi-Setup Backtest
=======================================
Compare: A only vs A+B vs different params
"""
import sys, os, json
from pathlib import Path
from collections import defaultdict
sys.path.insert(0, str(Path(__file__).parent))

from backtest.engine import BacktestEngine
from backtest.data import HistoricalData
from backtest.strategy import Bar
from backtest.metrics import PerformanceMetrics
from backtest.report import BacktestReport
from backtest.sweep_master_v2 import SweepMasterV2

M5_CSV = Path(__file__).parent / "data" / "xauusd_m5_1year.csv"
RESULTS = Path(__file__).parent / "backtest_results"


def agg(m5):
    m15, buf = [], []
    for b in m5:
        buf.append(b)
        if len(buf) == 3:
            m15.append(Bar(buf[0].time, buf[0].open, max(x.high for x in buf),
                           min(x.low for x in buf), buf[-1].close,
                           sum(x.volume for x in buf), len(m15)))
            buf = []
    return m15


def run_config(bars, label, **kwargs):
    strategy = SweepMasterV2(**kwargs)
    engine = BacktestEngine(initial_balance=10_000, commission_per_lot=7.0,
                            spread_points=20, point_value=0.001, slippage_points=5)
    result = engine.run(strategy, bars, warmup_bars=250)
    metrics = PerformanceMetrics(result)

    # Per-setup stats
    a_trades = [t for t in result.trades if "-A" in t.comment]
    b_trades = [t for t in result.trades if "-B" in t.comment]
    a_wins = sum(1 for t in a_trades if t.profit > 0)
    b_wins = sum(1 for t in b_trades if t.profit > 0)
    a_pnl = sum(t.profit for t in a_trades)
    b_pnl = sum(t.profit for t in b_trades)

    monthly = metrics.return_pct / 12

    return {
        "label": label,
        "trades": metrics.total_trades,
        "wr": metrics.win_rate,
        "pf": metrics.profit_factor,
        "net": metrics.net_profit,
        "ret": metrics.return_pct,
        "dd": metrics.max_drawdown_pct,
        "sharpe": metrics.sharpe_ratio,
        "monthly": monthly,
        "a_trades": len(a_trades), "a_wr": 100*a_wins/max(len(a_trades),1), "a_pnl": a_pnl,
        "b_trades": len(b_trades), "b_wr": 100*b_wins/max(len(b_trades),1), "b_pnl": b_pnl,
        "result": result, "metrics": metrics,
    }


def main():
    m5 = HistoricalData.from_csv(str(M5_CSV))
    bars = agg(m5)
    print(f"  {len(bars)} M15 bars\n")

    configs = [
        ("A only (baseline)", dict(b_enabled=False, risk_pct=8)),
        ("A+B (V2 defaults)", dict(b_enabled=True, risk_pct=8)),
        ("A+B tight NY", dict(b_enabled=True, risk_pct=8,
                              b_min_sweep=2.5, b_confirm_body=0.45,
                              b_entry_end=14)),
        ("A+B max 2/day", dict(b_enabled=True, risk_pct=8,
                               max_trades_per_day=2)),
    ]

    print(f"  {'='*100}")
    print(f"  SWEEP MASTER V2 — MULTI-SETUP COMPARISON")
    print(f"  {'='*100}")
    print(f"  {'Config':<22} {'Trades':>6} {'WR%':>6} {'PF':>6} {'Net$':>9} {'Ret%':>7} "
          f"{'DD%':>6} {'$/mo':>7} {'%/mo':>6} │ {'A':>3} {'AWR':>5} {'A$':>8} │ {'B':>3} {'BWR':>5} {'B$':>8}")
    print(f"  {'-'*100}")

    results = []
    for label, kwargs in configs:
        r = run_config(bars, label, **kwargs)
        results.append(r)
        print(f"  {r['label']:<22} {r['trades']:>6} {r['wr']:>5.1f}% {r['pf']:>5.2f} "
              f"${r['net']:>+8.0f} {r['ret']:>+6.1f}% {r['dd']:>5.1f}% "
              f"${r['net']/12:>+6.0f} {r['monthly']:>+5.1f}% │ "
              f"{r['a_trades']:>3} {r['a_wr']:>4.0f}% ${r['a_pnl']:>+7.0f} │ "
              f"{r['b_trades']:>3} {r['b_wr']:>4.0f}% ${r['b_pnl']:>+7.0f}")

    # Monthly breakdown for best
    best = max(results, key=lambda r: r["net"] / max(r["dd"], 1))
    print(f"\n  BEST: {best['label']}")

    monthly = defaultdict(lambda: {"trades": 0, "pnl": 0.0, "wins": 0, "a": 0, "b": 0})
    for t in best["result"].trades:
        m = t.open_time.strftime("%Y-%m")
        monthly[m]["trades"] += 1
        monthly[m]["pnl"] += t.profit
        if t.profit > 0: monthly[m]["wins"] += 1
        if "-A" in t.comment: monthly[m]["a"] += 1
        if "-B" in t.comment: monthly[m]["b"] += 1

    print(f"\n  {'Month':<10} {'Tr':>4} {'A':>3} {'B':>3} {'WR%':>5} {'P&L':>10} {'Cum':>10}")
    print(f"  {'-'*50}")
    cum = 0
    for m in sorted(monthly.keys()):
        d = monthly[m]
        wr = 100 * d["wins"] / d["trades"] if d["trades"] > 0 else 0
        cum += d["pnl"]
        print(f"  {m:<10} {d['trades']:>4} {d['a']:>3} {d['b']:>3} {wr:>4.0f}% "
              f"${d['pnl']:>+9.0f} ${cum:>+9.0f}")

    # Save best
    os.makedirs(RESULTS, exist_ok=True)
    report = BacktestReport(best["result"], best["metrics"], f"V2 — {best['label']}")
    report.export_json(str(RESULTS / "sweep_master_v2_result.json"))
    print()


if __name__ == "__main__":
    main()
