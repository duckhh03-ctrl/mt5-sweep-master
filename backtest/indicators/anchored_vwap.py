"""
Anchored VWAP — VWAP được neo tại một swing point cụ thể
"""
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class VWAPBand:
    vwap: float
    upper1: float  # +1 std dev
    lower1: float  # -1 std dev
    upper2: float  # +2 std dev
    lower2: float  # -2 std dev


class AnchoredVWAP:
    """
    VWAP neo tại một điểm (thường là swing high/low quan trọng).
    Công thức: VWAP = Σ(TP × Volume) / Σ(Volume)
    TP (Typical Price) = (High + Low + Close) / 3
    """

    @staticmethod
    def calculate(bars: list, anchor_index: int) -> List[Optional[VWAPBand]]:
        """
        Tính Anchored VWAP từ anchor_index đến cuối.
        Returns list length = len(bars), None cho bars trước anchor.
        """
        result = [None] * len(bars)
        cum_tp_vol = 0.0
        cum_vol = 0.0
        cum_tp_vol2 = 0.0  # Σ(TP² × Vol) cho std dev

        for i in range(anchor_index, len(bars)):
            bar = bars[i]
            tp = (bar.high + bar.low + bar.close) / 3
            vol = max(bar.volume, 1)

            cum_tp_vol  += tp * vol
            cum_tp_vol2 += tp * tp * vol
            cum_vol     += vol

            vwap = cum_tp_vol / cum_vol

            # Standard deviation của price quanh VWAP
            variance = (cum_tp_vol2 / cum_vol) - (vwap ** 2)
            std = variance ** 0.5 if variance > 0 else 0

            result[i] = VWAPBand(
                vwap=round(vwap, 5),
                upper1=round(vwap + std, 5),
                lower1=round(vwap - std, 5),
                upper2=round(vwap + 2 * std, 5),
                lower2=round(vwap - 2 * std, 5),
            )

        return result

    @staticmethod
    def price_position(price: float, band: VWAPBand) -> str:
        """Vị trí của giá so với VWAP bands."""
        if price > band.upper2:   return "FAR_ABOVE"
        if price > band.upper1:   return "ABOVE_1STD"
        if price > band.vwap:     return "ABOVE_VWAP"
        if price > band.lower1:   return "BELOW_VWAP"
        if price > band.lower2:   return "BELOW_1STD"
        return "FAR_BELOW"

    @staticmethod
    def is_above(price: float, band: VWAPBand) -> bool:
        return price > band.vwap

    @staticmethod
    def is_near_vwap(price: float, band: VWAPBand, tolerance_pct: float = 0.1) -> bool:
        """Giá gần VWAP trong khoảng tolerance_pct%."""
        tolerance = band.vwap * tolerance_pct / 100
        return abs(price - band.vwap) <= tolerance
