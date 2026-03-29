"""
Liquidity Sweep Detection — phát hiện quét thanh khoản
Equal Highs/Lows → Stop Hunt → Reversal
"""
from dataclasses import dataclass
from typing import List, Optional
from enum import Enum


class SweepType(Enum):
    BSL = "BSL"  # Buy-Side Liquidity (equal highs bị quét)
    SSL = "SSL"  # Sell-Side Liquidity (equal lows bị quét)


@dataclass
class LiquidityLevel:
    """Vùng thanh khoản tập trung (equal highs/lows)."""
    price: float
    type: SweepType       # BSL = đỉnh | SSL = đáy
    index: int            # Bar tạo ra level
    touch_count: int = 1  # Số lần chạm
    swept: bool = False
    swept_index: Optional[int] = None


@dataclass
class LiquiditySweep:
    """Sự kiện quét thanh khoản đã xảy ra."""
    index: int             # Bar xảy ra sweep
    type: SweepType        # Đã quét BSL hay SSL
    swept_price: float     # Giá bị quét
    sweep_high: float      # High của nến sweep
    sweep_low: float       # Low của nến sweep
    close_price: float     # Close (reversal confirmation)
    reversal_confirmed: bool  # Close ngược chiều sweep = confirmed
    failed_auction: bool      # Nến đóng cửa ngược chiều = failed auction

    @property
    def is_bullish_reversal(self) -> bool:
        """SSL bị quét + giá đóng cửa lên = setup BUY."""
        return self.type == SweepType.SSL and self.reversal_confirmed

    @property
    def is_bearish_reversal(self) -> bool:
        """BSL bị quét + giá đóng cửa xuống = setup SELL."""
        return self.type == SweepType.BSL and self.reversal_confirmed


class LiquidityAnalyzer:
    """
    Phân tích Liquidity Sweep theo SMC:
    1. Tìm Equal Highs (BSL) và Equal Lows (SSL)
    2. Phát hiện khi giá vượt qua các mức này rồi đóng cửa ngược lại
    3. Xác nhận failed auction (rejection)
    """

    def __init__(
        self,
        lookback: int = 20,       # Tìm equal H/L trong N nến
        tolerance_pct: float = 0.03,  # % chênh lệch để coi là "equal"
        min_touches: int = 2,      # Tối thiểu N lần chạm để tạo liquidity
    ):
        self.lookback = lookback
        self.tolerance_pct = tolerance_pct
        self.min_touches = min_touches

    def find_levels(self, bars: list, current_index: int) -> List[LiquidityLevel]:
        """Tìm các vùng thanh khoản tập trung trong lookback bars."""
        if current_index < self.lookback:
            return []

        start = current_index - self.lookback
        window = bars[start:current_index]
        levels: List[LiquidityLevel] = []

        # Tìm Equal Highs (BSL)
        highs = [(i + start, b.high) for i, b in enumerate(window)]
        bsl = self._cluster_prices(highs, SweepType.BSL)
        levels.extend(bsl)

        # Tìm Equal Lows (SSL)
        lows = [(i + start, b.low) for i, b in enumerate(window)]
        ssl = self._cluster_prices(lows, SweepType.SSL)
        levels.extend(ssl)

        # Lọc theo min_touches
        return [lv for lv in levels if lv.touch_count >= self.min_touches]

    def _cluster_prices(self, price_points: list, sweep_type: SweepType) -> List[LiquidityLevel]:
        """Gom các giá gần nhau thành liquidity levels."""
        if not price_points:
            return []

        levels = []
        used = set()

        for i, (idx_i, price_i) in enumerate(price_points):
            if i in used:
                continue
            cluster = [(idx_i, price_i)]
            for j, (idx_j, price_j) in enumerate(price_points):
                if j <= i or j in used:
                    continue
                tolerance = price_i * self.tolerance_pct / 100
                if abs(price_i - price_j) <= tolerance:
                    cluster.append((idx_j, price_j))
                    used.add(j)

            if len(cluster) >= 1:
                avg_price = sum(p for _, p in cluster) / len(cluster)
                last_idx  = max(idx for idx, _ in cluster)
                levels.append(LiquidityLevel(
                    price=round(avg_price, 5),
                    type=sweep_type,
                    index=last_idx,
                    touch_count=len(cluster),
                ))
            used.add(i)

        return levels

    def detect_sweep(self, bars: list, index: int) -> Optional[LiquiditySweep]:
        """
        Kiểm tra nến tại index có phải là Liquidity Sweep không.

        Sweep xác nhận khi:
        - BSL: High vượt qua equal highs, nhưng Close < swept price
        - SSL: Low vượt qua equal lows, nhưng Close > swept price
        """
        if index < self.lookback + 1:
            return None

        bar = bars[index]
        levels = self.find_levels(bars, index)

        # Kiểm tra BSL sweep (quét đỉnh)
        for lv in sorted(levels, key=lambda x: x.price, reverse=True):
            if lv.type == SweepType.BSL:
                if bar.high > lv.price:
                    # Xác nhận nếu đóng cửa dưới mức bị quét
                    reversal = bar.close < lv.price
                    return LiquiditySweep(
                        index=index,
                        type=SweepType.BSL,
                        swept_price=lv.price,
                        sweep_high=bar.high,
                        sweep_low=bar.low,
                        close_price=bar.close,
                        reversal_confirmed=reversal,
                        failed_auction=reversal and (bar.high - bar.close) > (bar.high - bar.low) * 0.5,
                    )

        # Kiểm tra SSL sweep (quét đáy)
        for lv in sorted(levels, key=lambda x: x.price):
            if lv.type == SweepType.SSL:
                if bar.low < lv.price:
                    reversal = bar.close > lv.price
                    return LiquiditySweep(
                        index=index,
                        type=SweepType.SSL,
                        swept_price=lv.price,
                        sweep_high=bar.high,
                        sweep_low=bar.low,
                        close_price=bar.close,
                        reversal_confirmed=reversal,
                        failed_auction=reversal and (bar.close - bar.low) > (bar.high - bar.low) * 0.5,
                    )

        return None
