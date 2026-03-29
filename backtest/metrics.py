"""
Performance Metrics — tính toán tất cả chỉ số đánh giá chiến lược
"""
import math
from typing import List, Tuple, Optional
from .engine import BacktestResult
from .strategy import Trade, OrderType


class PerformanceMetrics:
    """Tính toán và lưu trữ các chỉ số hiệu suất."""

    def __init__(self, result: BacktestResult):
        self.result = result
        self.trades = result.trades
        self._compute()

    def _compute(self):
        trades = self.trades
        r = self.result

        # ── Basic stats ──────────────────────────────────────────────────
        self.total_trades = len(trades)
        self.winning_trades = [t for t in trades if t.profit > 0]
        self.losing_trades = [t for t in trades if t.profit <= 0]

        self.win_count = len(self.winning_trades)
        self.loss_count = len(self.losing_trades)
        self.win_rate = self.win_count / self.total_trades * 100 if self.total_trades else 0

        self.gross_profit = sum(t.profit for t in self.winning_trades)
        self.gross_loss = abs(sum(t.profit for t in self.losing_trades))
        self.net_profit = r.net_profit
        self.return_pct = r.return_pct

        # ── Average win/loss ─────────────────────────────────────────────
        self.avg_win = self.gross_profit / self.win_count if self.win_count else 0
        self.avg_loss = self.gross_loss / self.loss_count if self.loss_count else 0
        self.avg_profit = self.net_profit / self.total_trades if self.total_trades else 0

        # ── Ratios ───────────────────────────────────────────────────────
        self.profit_factor = (
            self.gross_profit / self.gross_loss if self.gross_loss > 0 else float("inf")
        )
        self.reward_risk = self.avg_win / self.avg_loss if self.avg_loss > 0 else float("inf")
        self.expectancy = (
            (self.win_rate / 100) * self.avg_win - (1 - self.win_rate / 100) * self.avg_loss
        )

        # ── Consecutive ──────────────────────────────────────────────────
        self.max_consecutive_wins = self._max_consecutive(positive=True)
        self.max_consecutive_losses = self._max_consecutive(positive=False)

        # ── Drawdown ─────────────────────────────────────────────────────
        self.max_drawdown, self.max_drawdown_pct = self._calc_max_drawdown()
        self.avg_drawdown_pct = self._calc_avg_drawdown_pct()

        # ── Sharpe / Sortino ─────────────────────────────────────────────
        self.sharpe_ratio = self._calc_sharpe()
        self.sortino_ratio = self._calc_sortino()

        # ── Duration ────────────────────────────────────────────────────
        self.avg_trade_duration_h = self._calc_avg_duration()

        # ── BUY vs SELL breakdown ────────────────────────────────────────
        buy_trades = [t for t in trades if t.type == OrderType.BUY]
        sell_trades = [t for t in trades if t.type == OrderType.SELL]
        self.buy_profit = sum(t.profit for t in buy_trades)
        self.sell_profit = sum(t.profit for t in sell_trades)
        self.buy_count = len(buy_trades)
        self.sell_count = len(sell_trades)

        # ── Best / Worst ─────────────────────────────────────────────────
        self.best_trade = max(trades, key=lambda t: t.profit) if trades else None
        self.worst_trade = min(trades, key=lambda t: t.profit) if trades else None

        # ── Recovery factor ──────────────────────────────────────────────
        self.recovery_factor = (
            abs(self.net_profit / self.max_drawdown) if self.max_drawdown != 0 else 0
        )

    # ── Calculation helpers ───────────────────────────────────────────────

    def _max_consecutive(self, positive: bool) -> int:
        max_streak = curr = 0
        for t in self.trades:
            if (t.profit > 0) == positive:
                curr += 1
                max_streak = max(max_streak, curr)
            else:
                curr = 0
        return max_streak

    def _calc_max_drawdown(self) -> Tuple[float, float]:
        if not self.result.equity_curve:
            return 0.0, 0.0
        peak = self.result.initial_balance
        max_dd = 0.0
        max_dd_pct = 0.0
        for _, equity in self.result.equity_curve:
            if equity > peak:
                peak = equity
            dd = peak - equity
            dd_pct = dd / peak * 100 if peak > 0 else 0
            if dd > max_dd:
                max_dd = dd
                max_dd_pct = dd_pct
        return round(max_dd, 2), round(max_dd_pct, 2)

    def _calc_avg_drawdown_pct(self) -> float:
        if not self.result.equity_curve:
            return 0.0
        peak = self.result.initial_balance
        drawdowns = []
        for _, equity in self.result.equity_curve:
            if equity > peak:
                peak = equity
            dd_pct = (peak - equity) / peak * 100 if peak > 0 else 0
            if dd_pct > 0:
                drawdowns.append(dd_pct)
        return round(sum(drawdowns) / len(drawdowns), 2) if drawdowns else 0.0

    def _calc_sharpe(self, risk_free_rate: float = 0.0) -> float:
        """Sharpe ratio annualized (giả sử H1 bars)."""
        if len(self.trades) < 2:
            return 0.0
        returns = [t.profit / self.result.initial_balance for t in self.trades]
        mean_r = sum(returns) / len(returns)
        std_r = math.sqrt(sum((r - mean_r) ** 2 for r in returns) / len(returns))
        if std_r == 0:
            return 0.0
        # Annualize: sqrt(252 * 24) cho H1
        ann_factor = math.sqrt(252 * 24)
        return round((mean_r - risk_free_rate) / std_r * ann_factor, 2)

    def _calc_sortino(self) -> float:
        """Sortino ratio (chỉ tính downside deviation)."""
        if len(self.trades) < 2:
            return 0.0
        returns = [t.profit / self.result.initial_balance for t in self.trades]
        mean_r = sum(returns) / len(returns)
        downside = [r for r in returns if r < 0]
        if not downside:
            return float("inf")
        down_std = math.sqrt(sum(r ** 2 for r in downside) / len(downside))
        if down_std == 0:
            return 0.0
        ann_factor = math.sqrt(252 * 24)
        return round(mean_r / down_std * ann_factor, 2)

    def _calc_avg_duration(self) -> float:
        durations = []
        for t in self.trades:
            if t.open_time and t.close_time:
                hours = (t.close_time - t.open_time).total_seconds() / 3600
                durations.append(hours)
        return round(sum(durations) / len(durations), 1) if durations else 0.0

    def to_dict(self) -> dict:
        """Chuyển metrics thành dict để gửi cho Claude phân tích."""
        return {
            "tổng_lệnh": self.total_trades,
            "lệnh_thắng": self.win_count,
            "lệnh_thua": self.loss_count,
            "tỉ_lệ_thắng_pct": round(self.win_rate, 1),
            "lợi_nhuận_ròng_usd": round(self.net_profit, 2),
            "tỉ_suất_lợi_nhuận_pct": round(self.return_pct, 2),
            "tổng_lãi_usd": round(self.gross_profit, 2),
            "tổng_lỗ_usd": round(self.gross_loss, 2),
            "trung_bình_lãi_usd": round(self.avg_win, 2),
            "trung_bình_lỗ_usd": round(self.avg_loss, 2),
            "kỳ_vọng_mỗi_lệnh_usd": round(self.expectancy, 2),
            "hệ_số_lợi_nhuận": round(self.profit_factor, 2),
            "risk_reward": round(self.reward_risk, 2),
            "drawdown_tối_đa_usd": self.max_drawdown,
            "drawdown_tối_đa_pct": self.max_drawdown_pct,
            "sharpe_ratio": self.sharpe_ratio,
            "sortino_ratio": self.sortino_ratio,
            "recovery_factor": round(self.recovery_factor, 2),
            "chuỗi_thắng_dài_nhất": self.max_consecutive_wins,
            "chuỗi_thua_dài_nhất": self.max_consecutive_losses,
            "thời_gian_giữ_lệnh_trung_bình_giờ": self.avg_trade_duration_h,
            "lệnh_mua_lợi_nhuận": round(self.buy_profit, 2),
            "lệnh_bán_lợi_nhuận": round(self.sell_profit, 2),
            "số_lệnh_mua": self.buy_count,
            "số_lệnh_bán": self.sell_count,
            "lệnh_tốt_nhất_usd": round(self.best_trade.profit, 2) if self.best_trade else 0,
            "lệnh_tệ_nhất_usd": round(self.worst_trade.profit, 2) if self.worst_trade else 0,
        }
