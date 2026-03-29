"""
Backtesting Engine — mô phỏng thực thi giao dịch trên dữ liệu lịch sử
"""
from typing import List, Optional, Type
from datetime import datetime
from .strategy import BaseStrategy, Bar, Trade, OrderType, TradeStatus


class BacktestEngine:
    """
    Engine mô phỏng thị trường bar-by-bar.
    Hỗ trợ: market orders, SL/TP, partial close, commission.
    """

    def __init__(
        self,
        initial_balance: float = 10_000.0,
        commission_per_lot: float = 7.0,   # $ mỗi lot (round-turn)
        spread_points: int = 20,            # points (1 point = 0.00001)
        point_value: float = 1.0,           # $ mỗi point mỗi lot (XAUUSD ≈ 1)
        slippage_points: int = 3,
    ):
        self.initial_balance = initial_balance
        self.commission_per_lot = commission_per_lot
        self.spread_points = spread_points
        self.point_value = point_value
        self.slippage_points = slippage_points

        # State
        self.balance: float = initial_balance
        self.equity: float = initial_balance
        self.open_trades: List[Trade] = []
        self.closed_trades: List[Trade] = []
        self._trade_counter: int = 0
        self._current_bar: Optional[Bar] = None
        self._strategy: Optional[BaseStrategy] = None
        self._equity_curve: List[tuple] = []  # (time, equity)
        self._balance_curve: List[tuple] = []  # (time, balance)

    # ── Public API ────────────────────────────────────────────────────────

    def run(
        self,
        strategy: BaseStrategy,
        bars: List[Bar],
        warmup_bars: int = 0,
    ) -> "BacktestResult":
        """
        Chạy backtest.

        Args:
            strategy: Chiến lược giao dịch
            bars: Dữ liệu lịch sử
            warmup_bars: Số nến đầu bỏ qua để warmup indicator
        """
        self._reset()
        self._strategy = strategy
        strategy._engine = self

        print(f"▶  Backtest đang chạy  [{len(bars)} bars]  "
              f"balance=${self.balance:,.2f}")

        strategy.on_init()

        for i, bar in enumerate(bars):
            self._current_bar = bar
            strategy._bars = bars[: i + 1]

            # Kiểm tra SL/TP cho lệnh đang mở
            self._check_sltp(bar)

            # Gọi strategy (sau warmup)
            if i >= warmup_bars:
                strategy.on_bar(bar)

            # Cập nhật equity
            floating = self._calc_floating_profit(bar)
            self.equity = self.balance + floating
            self._equity_curve.append((bar.time, self.equity))
            self._balance_curve.append((bar.time, self.balance))

        # Đóng tất cả lệnh còn lại ở giá cuối
        last_bar = bars[-1]
        for trade in list(self.open_trades):
            self._close_trade(trade, price=last_bar.close, reason="End of test")

        strategy.on_finish()

        result = BacktestResult(
            initial_balance=self.initial_balance,
            final_balance=self.balance,
            closed_trades=self.closed_trades,
            equity_curve=self._equity_curve,
            balance_curve=self._balance_curve,
            bars_count=len(bars),
        )

        total_pct = (self.balance - self.initial_balance) / self.initial_balance * 100
        print(f"■  Hoàn tất  |  Trades: {len(self.closed_trades)}  |  "
              f"P&L: ${self.balance - self.initial_balance:+,.2f} ({total_pct:+.1f}%)")

        return result

    # ── Internal methods ──────────────────────────────────────────────────

    def _reset(self):
        self.balance = self.initial_balance
        self.equity = self.initial_balance
        self.open_trades = []
        self.closed_trades = []
        self._trade_counter = 0
        self._equity_curve = []
        self._balance_curve = []

    def _open_trade(
        self,
        order_type: OrderType,
        volume: float,
        sl: Optional[float],
        tp: Optional[float],
        comment: str,
    ) -> Trade:
        bar = self._current_bar
        spread = self.spread_points * 0.00001
        slip = self.slippage_points * 0.00001

        if order_type == OrderType.BUY:
            price = bar.close + spread + slip
        else:
            price = bar.close - slip

        self._trade_counter += 1
        trade = Trade(
            id=self._trade_counter,
            type=order_type,
            open_time=bar.time,
            open_price=price,
            volume=volume,
            sl=sl,
            tp=tp,
            comment=comment,
        )

        # Trừ commission khi mở
        commission = self.commission_per_lot * volume * 0.5
        self.balance -= commission

        self.open_trades.append(trade)
        return trade

    def _open_trade_at_price(
        self,
        order_type: OrderType,
        volume: float,
        price: float,
        sl: Optional[float],
        tp: Optional[float],
        comment: str,
    ) -> Trade:
        """Mở lệnh tại giá cụ thể (dành cho pending stop/limit orders)."""
        bar = self._current_bar
        self._trade_counter += 1
        trade = Trade(
            id=self._trade_counter,
            type=order_type,
            open_time=bar.time,
            open_price=price,
            volume=volume,
            sl=sl,
            tp=tp,
            comment=comment,
        )
        commission = self.commission_per_lot * volume * 0.5
        self.balance -= commission
        self.open_trades.append(trade)
        return trade

    def _close_trade(
        self,
        trade: Trade,
        price: Optional[float] = None,
        reason: str = "Manual",
    ) -> None:
        if not trade.is_open:
            return

        bar = self._current_bar
        if price is None:
            slip = self.slippage_points * 0.00001
            if trade.type == OrderType.BUY:
                price = bar.close - slip
            else:
                price = bar.close + slip

        # Tính profit
        if trade.type == OrderType.BUY:
            raw_profit = (price - trade.open_price) * trade.volume * 100_000 * self.point_value
        else:
            raw_profit = (trade.open_price - price) * trade.volume * 100_000 * self.point_value

        # Commission đóng
        commission = self.commission_per_lot * trade.volume * 0.5

        net_profit = raw_profit - commission
        trade.close_time = bar.time
        trade.close_price = price
        trade.profit = round(net_profit, 2)
        trade.status = TradeStatus.CLOSED

        self.balance += net_profit
        self.open_trades.remove(trade)
        self.closed_trades.append(trade)
        self._strategy.on_trade_close(trade)

    def _check_sltp(self, bar: Bar) -> None:
        """Kiểm tra SL/TP hit cho từng lệnh trong bar hiện tại."""
        for trade in list(self.open_trades):
            if trade.type == OrderType.BUY:
                if trade.sl and bar.low <= trade.sl:
                    self._close_trade(trade, price=trade.sl, reason="SL")
                elif trade.tp and bar.high >= trade.tp:
                    self._close_trade(trade, price=trade.tp, reason="TP")
            else:  # SELL
                if trade.sl and bar.high >= trade.sl:
                    self._close_trade(trade, price=trade.sl, reason="SL")
                elif trade.tp and bar.low <= trade.tp:
                    self._close_trade(trade, price=trade.tp, reason="TP")

    def _calc_floating_profit(self, bar: Bar) -> float:
        floating = 0.0
        for trade in self.open_trades:
            if trade.type == OrderType.BUY:
                floating += (bar.close - trade.open_price) * trade.volume * 100_000 * self.point_value
            else:
                floating += (trade.open_price - bar.close) * trade.volume * 100_000 * self.point_value
        return floating


class BacktestResult:
    """Kết quả backtest — chứa tất cả dữ liệu để tính metrics."""

    def __init__(
        self,
        initial_balance: float,
        final_balance: float,
        closed_trades: List[Trade],
        equity_curve: List[tuple],
        balance_curve: List[tuple],
        bars_count: int,
    ):
        self.initial_balance = initial_balance
        self.final_balance = final_balance
        self.trades = closed_trades
        self.equity_curve = equity_curve
        self.balance_curve = balance_curve
        self.bars_count = bars_count

    @property
    def net_profit(self) -> float:
        return self.final_balance - self.initial_balance

    @property
    def return_pct(self) -> float:
        return self.net_profit / self.initial_balance * 100
