"""
Backtest Report — hiển thị kết quả đẹp trên terminal + xuất file
"""
import json
import csv
import os
from typing import Optional, List
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.columns import Columns
from rich import box
from .engine import BacktestResult
from .metrics import PerformanceMetrics
from .optimizer import OptimizeResult

console = Console()


class BacktestReport:

    def __init__(self, result: BacktestResult, metrics: PerformanceMetrics, name: str = "Backtest"):
        self.result = result
        self.metrics = metrics
        self.name = name

    def print_summary(self) -> None:
        """In báo cáo tổng hợp ra terminal."""
        m = self.metrics
        r = self.result

        profit_color = "green" if m.net_profit >= 0 else "red"
        pf_color = "green" if m.profit_factor >= 1.5 else ("yellow" if m.profit_factor >= 1.0 else "red")
        wr_color = "green" if m.win_rate >= 50 else "yellow"
        dd_color = "green" if m.max_drawdown_pct <= 10 else ("yellow" if m.max_drawdown_pct <= 20 else "red")

        console.print()
        console.print(Panel.fit(
            f"[bold cyan]{self.name}[/bold cyan]  ·  "
            f"{r.bars_count} bars  ·  "
            f"${r.initial_balance:,.0f} → [bold {profit_color}]${r.final_balance:,.0f}[/bold {profit_color}]",
            border_style="cyan",
        ))

        # ── Row 1: P&L Overview ──────────────────────────────────────────
        t1 = Table(box=box.ROUNDED, show_header=True, header_style="bold")
        t1.add_column("Chỉ số", style="dim")
        t1.add_column("Giá trị", justify="right")

        t1.add_row("Lợi nhuận ròng", f"[{profit_color}]${m.net_profit:+,.2f} ({m.return_pct:+.1f}%)[/{profit_color}]")
        t1.add_row("Tổng lãi", f"[green]${m.gross_profit:,.2f}[/green]")
        t1.add_row("Tổng lỗ", f"[red]${m.gross_loss:,.2f}[/red]")
        t1.add_row("Hệ số lợi nhuận", f"[{pf_color}]{m.profit_factor:.2f}[/{pf_color}]")
        t1.add_row("Kỳ vọng/lệnh", f"${m.expectancy:+.2f}")

        t2 = Table(box=box.ROUNDED, show_header=True, header_style="bold")
        t2.add_column("Trade Stats", style="dim")
        t2.add_column("Giá trị", justify="right")

        t2.add_row("Tổng lệnh", str(m.total_trades))
        t2.add_row("Tỉ lệ thắng", f"[{wr_color}]{m.win_rate:.1f}%[/{wr_color}]  ({m.win_count}W/{m.loss_count}L)")
        t2.add_row("Trung bình thắng", f"[green]${m.avg_win:.2f}[/green]")
        t2.add_row("Trung bình thua", f"[red]${m.avg_loss:.2f}[/red]")
        t2.add_row("Risk/Reward", f"{m.reward_risk:.2f}")

        t3 = Table(box=box.ROUNDED, show_header=True, header_style="bold")
        t3.add_column("Risk Metrics", style="dim")
        t3.add_column("Giá trị", justify="right")

        t3.add_row("Max Drawdown", f"[{dd_color}]{m.max_drawdown_pct:.1f}%[/{dd_color}]  (${m.max_drawdown:,.0f})")
        t3.add_row("Sharpe Ratio", f"{m.sharpe_ratio:.2f}")
        t3.add_row("Sortino Ratio", f"{m.sortino_ratio:.2f}")
        t3.add_row("Recovery Factor", f"{m.recovery_factor:.2f}")
        t3.add_row("Chuỗi thua dài nhất", f"[red]{m.max_consecutive_losses}[/red]")

        console.print(Columns([t1, t2, t3]))

        # ── Buy vs Sell ──────────────────────────────────────────────────
        if m.buy_count or m.sell_count:
            ts = Table(box=box.SIMPLE, show_header=True, header_style="bold dim")
            ts.add_column("", style="bold")
            ts.add_column("Lệnh", justify="right")
            ts.add_column("Lợi nhuận", justify="right")

            buy_color = "green" if m.buy_profit >= 0 else "red"
            sell_color = "green" if m.sell_profit >= 0 else "red"
            ts.add_row("[cyan]BUY[/cyan]", str(m.buy_count), f"[{buy_color}]${m.buy_profit:+,.2f}[/{buy_color}]")
            ts.add_row("[magenta]SELL[/magenta]", str(m.sell_count), f"[{sell_color}]${m.sell_profit:+,.2f}[/{sell_color}]")
            console.print(ts)

        # ── Best / Worst ─────────────────────────────────────────────────
        if m.best_trade and m.worst_trade:
            console.print(
                f"  [green]▲ Best trade:[/green] [bold]#{m.best_trade.id}[/bold]  "
                f"+${m.best_trade.profit:.2f}  ({m.best_trade.comment})  |  "
                f"[red]▼ Worst trade:[/red] [bold]#{m.worst_trade.id}[/bold]  "
                f"${m.worst_trade.profit:.2f}  ({m.worst_trade.comment})"
            )

        console.print()

    def print_trade_list(self, last_n: int = 20) -> None:
        """In danh sách giao dịch."""
        trades = self.result.trades[-last_n:]
        t = Table(box=box.MINIMAL, show_header=True, header_style="bold cyan")
        t.add_column("#", style="dim", width=6)
        t.add_column("Type", width=5)
        t.add_column("Open Time", width=18)
        t.add_column("Open $", justify="right")
        t.add_column("Close $", justify="right")
        t.add_column("Lot")
        t.add_column("Profit", justify="right")
        t.add_column("Comment", style="dim")

        for trade in trades:
            p_color = "green" if trade.profit > 0 else "red"
            type_str = "[cyan]BUY[/cyan]" if trade.type.value == "BUY" else "[magenta]SELL[/magenta]"
            t.add_row(
                str(trade.id),
                type_str,
                trade.open_time.strftime("%Y-%m-%d %H:%M"),
                f"{trade.open_price:.5f}",
                f"{trade.close_price:.5f}" if trade.close_price else "-",
                f"{trade.volume:.2f}",
                f"[{p_color}]{trade.profit:+.2f}[/{p_color}]",
                trade.comment[:20],
            )
        console.print(t)

    def print_optimize_results(self, results: List[OptimizeResult]) -> None:
        """In kết quả optimize."""
        t = Table(title="🏆 Top Tham Số Tối Ưu", box=box.ROUNDED, header_style="bold cyan")
        t.add_column("Rank", justify="center", width=5)
        t.add_column("Score", justify="right")
        t.add_column("Tham số")
        t.add_column("Trades", justify="right")
        t.add_column("Win%", justify="right")
        t.add_column("PF", justify="right")
        t.add_column("P&L $", justify="right")
        t.add_column("DD%", justify="right")

        for i, r in enumerate(results):
            pf = r.metrics.profit_factor
            pf_color = "green" if pf >= 1.5 else ("yellow" if pf >= 1.0 else "red")
            p_color = "green" if r.metrics.net_profit >= 0 else "red"
            dd_color = "red" if r.metrics.max_drawdown_pct > 20 else "white"

            params_str = "  ".join(f"{k}={v}" for k, v in r.params.items())
            t.add_row(
                f"#{i+1}",
                f"{r.score:.4f}",
                params_str,
                str(r.metrics.total_trades),
                f"{r.metrics.win_rate:.1f}%",
                f"[{pf_color}]{pf:.2f}[/{pf_color}]",
                f"[{p_color}]{r.metrics.net_profit:+.2f}[/{p_color}]",
                f"[{dd_color}]{r.metrics.max_drawdown_pct:.1f}%[/{dd_color}]",
            )

        console.print(t)

    def export_json(self, filepath: str) -> None:
        """Xuất kết quả ra JSON."""
        data = {
            "name": self.name,
            "summary": self.metrics.to_dict(),
            "initial_balance": self.result.initial_balance,
            "final_balance": self.result.final_balance,
            "trades": [
                {
                    "id": t.id,
                    "type": t.type.value,
                    "open_time": t.open_time.isoformat(),
                    "open_price": t.open_price,
                    "close_time": t.close_time.isoformat() if t.close_time else None,
                    "close_price": t.close_price,
                    "volume": t.volume,
                    "sl": t.sl,
                    "tp": t.tp,
                    "profit": t.profit,
                    "comment": t.comment,
                }
                for t in self.result.trades
            ],
        }
        os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
        console.print(f"[green]✓ Đã xuất JSON → {filepath}[/green]")

    def export_equity_csv(self, filepath: str) -> None:
        """Xuất equity curve ra CSV."""
        os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
        with open(filepath, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["time", "equity", "balance"])
            for (t, eq), (_, bal) in zip(self.result.equity_curve, self.result.balance_curve):
                writer.writerow([t.isoformat(), round(eq, 2), round(bal, 2)])
        console.print(f"[green]✓ Đã xuất Equity Curve → {filepath}[/green]")
