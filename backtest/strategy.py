"""
Base Strategy + data structures cho Backtesting Engine
"""
from dataclasses import dataclass, field
from typing import Optional, List
from datetime import datetime
from enum import Enum


class OrderType(Enum):
    BUY = "BUY"
    SELL = "SELL"


class TradeStatus(Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


@dataclass
class Bar:
    """Một nến OHLCV."""
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    index: int = 0  # Vị trí trong chuỗi dữ liệu


@dataclass
class Trade:
    """Một giao dịch trong backtest."""
    id: int
    type: OrderType
    open_time: datetime
    open_price: float
    volume: float
    sl: Optional[float] = None
    tp: Optional[float] = None
    close_time: Optional[datetime] = None
    close_price: Optional[float] = None
    profit: float = 0.0
    status: TradeStatus = TradeStatus.OPEN
    comment: str = ""

    @property
    def is_open(self) -> bool:
        return self.status == TradeStatus.OPEN

    @property
    def pips(self) -> float:
        if self.close_price is None:
            return 0.0
        if self.type == OrderType.BUY:
            return (self.close_price - self.open_price) * 10000
        else:
            return (self.open_price - self.close_price) * 10000


class BaseStrategy:
    """
    Base class cho tất cả chiến lược giao dịch.
    Override on_bar() để implement chiến lược của bạn.
    """

    def __init__(self, params: dict = None):
        self.params = params or {}
        # Được inject bởi BacktestEngine
        self._engine = None
        self._bars: List[Bar] = []

    # ── Engine API (gọi từ strategy) ──────────────────────────────────────

    def buy(
        self,
        volume: float = 0.1,
        sl: Optional[float] = None,
        tp: Optional[float] = None,
        comment: str = "",
    ) -> Trade:
        """Mở lệnh BUY."""
        return self._engine._open_trade(OrderType.BUY, volume, sl, tp, comment)

    def sell(
        self,
        volume: float = 0.1,
        sl: Optional[float] = None,
        tp: Optional[float] = None,
        comment: str = "",
    ) -> Trade:
        """Mở lệnh SELL."""
        return self._engine._open_trade(OrderType.SELL, volume, sl, tp, comment)

    def close(self, trade: Trade) -> None:
        """Đóng một lệnh đang mở."""
        self._engine._close_trade(trade)

    def close_all(self) -> None:
        """Đóng tất cả lệnh đang mở."""
        for trade in list(self._engine.open_trades):
            self._engine._close_trade(trade)

    # ── Data helpers ──────────────────────────────────────────────────────

    @property
    def current_bar(self) -> Bar:
        return self._bars[-1]

    def bars(self, n: int = 1) -> List[Bar]:
        """Trả về n nến gần nhất (bao gồm nến hiện tại)."""
        return self._bars[-n:]

    def highest(self, n: int, attr: str = "high") -> float:
        return max(getattr(b, attr) for b in self._bars[-n:])

    def lowest(self, n: int, attr: str = "low") -> float:
        return min(getattr(b, attr) for b in self._bars[-n:])

    def sma(self, n: int, attr: str = "close") -> float:
        """Simple Moving Average."""
        values = [getattr(b, attr) for b in self._bars[-n:]]
        return sum(values) / len(values)

    def ema(self, n: int, attr: str = "close") -> float:
        """Exponential Moving Average."""
        values = [getattr(b, attr) for b in self._bars]
        if len(values) < n:
            return values[-1]
        k = 2 / (n + 1)
        ema_val = sum(values[:n]) / n
        for v in values[n:]:
            ema_val = v * k + ema_val * (1 - k)
        return ema_val

    def atr(self, n: int = 14) -> float:
        """Average True Range."""
        if len(self._bars) < 2:
            return 0
        trs = []
        for i in range(1, min(n + 1, len(self._bars))):
            b = self._bars[-i]
            prev = self._bars[-(i + 1)]
            tr = max(
                b.high - b.low,
                abs(b.high - prev.close),
                abs(b.low - prev.close),
            )
            trs.append(tr)
        return sum(trs) / len(trs)

    def rsi(self, n: int = 14) -> float:
        """Relative Strength Index."""
        if len(self._bars) < n + 1:
            return 50.0
        closes = [b.close for b in self._bars[-(n + 1):]]
        gains, losses = [], []
        for i in range(1, len(closes)):
            delta = closes[i] - closes[i - 1]
            if delta > 0:
                gains.append(delta)
                losses.append(0)
            else:
                gains.append(0)
                losses.append(abs(delta))
        avg_gain = sum(gains) / n
        avg_loss = sum(losses) / n
        if avg_loss == 0:
            return 100
        rs = avg_gain / avg_loss
        return 100 - (100 / (1 + rs))

    @property
    def open_trades(self) -> List[Trade]:
        return self._engine.open_trades if self._engine else []

    @property
    def account_balance(self) -> float:
        return self._engine.balance if self._engine else 0

    # ── Lifecycle hooks (override nếu cần) ────────────────────────────────

    def on_init(self) -> None:
        """Gọi 1 lần trước khi backtest bắt đầu."""
        pass

    def on_bar(self, bar: Bar) -> None:
        """
        MAIN LOGIC — Override hàm này.
        Gọi mỗi khi có nến mới.
        """
        raise NotImplementedError("Bạn cần implement on_bar()")

    def on_trade_close(self, trade: Trade) -> None:
        """Gọi mỗi khi một lệnh đóng."""
        pass

    def on_finish(self) -> None:
        """Gọi sau khi backtest kết thúc."""
        pass


# ─────────────────────────────────────────────────────────────────────────────
# BUILT-IN STRATEGIES (ví dụ mẫu)
# ─────────────────────────────────────────────────────────────────────────────

class SMACrossStrategy(BaseStrategy):
    """
    Chiến lược cắt MA đơn giản:
    - BUY khi MA nhanh cắt lên MA chậm
    - SELL khi MA nhanh cắt xuống MA chậm
    """
    def __init__(self, fast: int = 10, slow: int = 20, lot: float = 0.1, atr_sl: float = 1.5):
        super().__init__({"fast": fast, "slow": slow, "lot": lot, "atr_sl": atr_sl})
        self.fast = fast
        self.slow = slow
        self.lot = lot
        self.atr_sl = atr_sl
        self._prev_fast = None
        self._prev_slow = None

    def on_bar(self, bar: Bar) -> None:
        if len(self._bars) < self.slow + 2:
            return

        curr_fast = self.sma(self.fast)
        curr_slow = self.sma(self.slow)

        if self._prev_fast is None:
            self._prev_fast = curr_fast
            self._prev_slow = curr_slow
            return

        atr = self.atr(14)

        # Tín hiệu vào lệnh
        bullish_cross = self._prev_fast < self._prev_slow and curr_fast > curr_slow
        bearish_cross = self._prev_fast > self._prev_slow and curr_fast < curr_slow

        if bullish_cross and not self.open_trades:
            sl = bar.close - atr * self.atr_sl
            tp = bar.close + atr * self.atr_sl * 2
            self.buy(volume=self.lot, sl=sl, tp=tp, comment="SMA Cross BUY")

        elif bearish_cross and not self.open_trades:
            sl = bar.close + atr * self.atr_sl
            tp = bar.close - atr * self.atr_sl * 2
            self.sell(volume=self.lot, sl=sl, tp=tp, comment="SMA Cross SELL")

        elif bullish_cross:
            # Đảo chiều: đóng lệnh cũ
            self.close_all()
        elif bearish_cross:
            self.close_all()

        self._prev_fast = curr_fast
        self._prev_slow = curr_slow


class RSIMeanReversionStrategy(BaseStrategy):
    """
    Chiến lược mean-reversion dùng RSI:
    - BUY khi RSI < oversold
    - SELL khi RSI > overbought
    """
    def __init__(
        self,
        rsi_period: int = 14,
        oversold: float = 30,
        overbought: float = 70,
        lot: float = 0.1,
        atr_sl: float = 1.5,
        atr_tp: float = 3.0,
    ):
        super().__init__({
            "rsi_period": rsi_period, "oversold": oversold,
            "overbought": overbought, "lot": lot,
            "atr_sl": atr_sl, "atr_tp": atr_tp,
        })
        self.rsi_period = rsi_period
        self.oversold = oversold
        self.overbought = overbought
        self.lot = lot
        self.atr_sl = atr_sl
        self.atr_tp = atr_tp

    def on_bar(self, bar: Bar) -> None:
        if len(self._bars) < self.rsi_period + 5:
            return

        rsi_val = self.rsi(self.rsi_period)
        atr = self.atr(14)

        # Đóng lệnh khi RSI về trung tính
        for trade in list(self.open_trades):
            if trade.type == OrderType.BUY and rsi_val > 50:
                self.close(trade)
            elif trade.type == OrderType.SELL and rsi_val < 50:
                self.close(trade)

        # Mở lệnh mới
        if not self.open_trades:
            if rsi_val < self.oversold:
                sl = bar.close - atr * self.atr_sl
                tp = bar.close + atr * self.atr_tp
                self.buy(volume=self.lot, sl=sl, tp=tp, comment=f"RSI={rsi_val:.1f}")
            elif rsi_val > self.overbought:
                sl = bar.close + atr * self.atr_sl
                tp = bar.close - atr * self.atr_tp
                self.sell(volume=self.lot, sl=sl, tp=tp, comment=f"RSI={rsi_val:.1f}")


class BreakoutStrategy(BaseStrategy):
    """
    Chiến lược breakout:
    - BUY khi giá vượt đỉnh N nến gần nhất
    - SELL khi giá phá đáy N nến gần nhất
    """
    def __init__(self, lookback: int = 20, lot: float = 0.1, atr_sl: float = 1.0):
        super().__init__({"lookback": lookback, "lot": lot, "atr_sl": atr_sl})
        self.lookback = lookback
        self.lot = lot
        self.atr_sl = atr_sl

    def on_bar(self, bar: Bar) -> None:
        if len(self._bars) < self.lookback + 2:
            return

        prev_bars = self._bars[-(self.lookback + 1):-1]
        high_n = max(b.high for b in prev_bars)
        low_n = min(b.low for b in prev_bars)
        atr = self.atr(14)

        # Đóng lệnh nếu đảo chiều
        for trade in list(self.open_trades):
            if trade.type == OrderType.BUY and bar.close < low_n:
                self.close(trade)
            elif trade.type == OrderType.SELL and bar.close > high_n:
                self.close(trade)

        if not self.open_trades:
            if bar.close > high_n:
                sl = bar.close - atr * self.atr_sl
                tp = bar.close + (bar.close - sl) * 2
                self.buy(volume=self.lot, sl=sl, tp=tp, comment=f"Break {high_n:.5f}")
            elif bar.close < low_n:
                sl = bar.close + atr * self.atr_sl
                tp = bar.close - (sl - bar.close) * 2
                self.sell(volume=self.lot, sl=sl, tp=tp, comment=f"Break {low_n:.5f}")
