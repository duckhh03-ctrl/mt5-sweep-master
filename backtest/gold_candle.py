"""
Gold Candle Analyzer — Phân tích đặc tính nến XAUUSD
=====================================================
XAU có tính chất nến đặc trưng khác forex thông thường:
  - Wick dài = institutional rejection (quét SL rồi đảo chiều)
  - Momentum candle = body lớn > 20 pips = breakout thật
  - Doji tại vùng range = chưa quyết, không nên vào
  - Pin bar tại session open = tín hiệu reversal cực mạnh
  - Engulfing sau sweep = confirmation tốt nhất

Module này cung cấp scoring functions cho mỗi loại nến,
dùng làm features cho ML filter và confirmation cho strategy.
"""

from dataclasses import dataclass
from typing import List, Optional
import math


@dataclass
class CandleScore:
    """Kết quả phân tích nến."""
    pin_bar: float = 0.0          # 0-1: pin bar strength
    momentum: float = 0.0         # 0-1: momentum breakout strength
    rejection: float = 0.0        # 0-1: rejection at level
    engulfing: float = 0.0        # 0-1: engulfing quality
    doji: float = 0.0             # 0-1: indecision
    marubozu: float = 0.0         # 0-1: full body candle
    direction: int = 0            # +1 bullish, -1 bearish, 0 neutral
    body_ratio: float = 0.0       # body / range
    upper_wick_ratio: float = 0.0
    lower_wick_ratio: float = 0.0


class GoldCandleAnalyzer:
    """
    Phân tích nến chuyên biệt cho XAUUSD.

    XAU characteristics:
    - ATR H1 trung bình: 8-15 USD (80-150 pips)
    - Momentum candle: body > 10 USD trong 1 nến H1
    - Pin bar rejection: wick >= 2x body
    - Institutional sweep: wick vượt key level rồi close ngược
    """

    @staticmethod
    def analyze(bar, prev_bar=None, atr: float = 0.0) -> CandleScore:
        """Phân tích toàn diện 1 nến, trả về CandleScore."""
        score = CandleScore()

        rng = bar.high - bar.low
        if rng <= 0:
            return score

        body = abs(bar.close - bar.open)
        upper_wick = bar.high - max(bar.close, bar.open)
        lower_wick = min(bar.close, bar.open) - bar.low

        score.body_ratio = body / rng
        score.upper_wick_ratio = upper_wick / rng
        score.lower_wick_ratio = lower_wick / rng

        # Direction
        if bar.close > bar.open:
            score.direction = 1
        elif bar.close < bar.open:
            score.direction = -1

        # Pin bar score
        score.pin_bar = GoldCandleAnalyzer.pin_bar_score(
            body, upper_wick, lower_wick, rng
        )

        # Momentum score
        score.momentum = GoldCandleAnalyzer.momentum_score(body, rng, atr)

        # Doji score
        score.doji = GoldCandleAnalyzer.doji_score(body, rng)

        # Marubozu score
        score.marubozu = GoldCandleAnalyzer.marubozu_score(body, upper_wick, lower_wick, rng)

        # Engulfing (cần prev_bar)
        if prev_bar is not None:
            score.engulfing = GoldCandleAnalyzer.engulfing_score(bar, prev_bar)

        return score

    # ── Individual Scoring Functions ────────────────────────────────────

    @staticmethod
    def pin_bar_score(body: float, upper_wick: float, lower_wick: float,
                      rng: float) -> float:
        """
        Pin bar: wick dài >= 2x body, body nhỏ.
        XAU pin bars thường xuất hiện tại:
        - Asian range high/low
        - Session open (London/NY)
        - Round numbers (2000, 2050, 2100...)

        Score 0-1: cao hơn = pin bar rõ ràng hơn
        """
        if rng <= 0 or body <= 0:
            return 0.0

        # Wick dài nhất
        long_wick = max(upper_wick, lower_wick)
        short_wick = min(upper_wick, lower_wick)

        # Ratio wick/body — pin bar cần wick >= 2x body
        wick_body_ratio = long_wick / body if body > 0 else 0

        if wick_body_ratio < 1.5:
            return 0.0

        # Body phải nhỏ so với range
        body_ratio = body / rng
        if body_ratio > 0.4:
            return 0.0

        # Wick dài chiếm >= 60% range
        long_wick_pct = long_wick / rng
        if long_wick_pct < 0.5:
            return 0.0

        # Score calculation
        # Wick dài hơn = score cao hơn
        wick_score = min(wick_body_ratio / 4.0, 1.0)  # Cap at ratio 4:1
        # Body nhỏ hơn = score cao hơn
        body_score = 1.0 - min(body_ratio / 0.35, 1.0)
        # Wick ngắn nhỏ = tốt hơn (pin bar 1 chiều)
        short_wick_penalty = 1.0 - min(short_wick / rng / 0.3, 1.0)

        return round(wick_score * 0.5 + body_score * 0.3 + short_wick_penalty * 0.2, 3)

    @staticmethod
    def momentum_score(body: float, rng: float, atr: float) -> float:
        """
        Momentum candle: body lớn, wick nhỏ.
        XAU momentum = body > 60% range VÀ range > ATR.
        Đây là dấu hiệu breakout thật — institutions đang đẩy giá.

        Score 0-1: cao hơn = momentum mạnh hơn
        """
        if rng <= 0:
            return 0.0

        body_ratio = body / rng

        # Body phải >= 55% range
        if body_ratio < 0.55:
            return 0.0

        # Score from body ratio (0.55 → 0, 1.0 → 1.0)
        body_score = min((body_ratio - 0.55) / 0.45, 1.0)

        # Bonus nếu range > ATR (expansion)
        atr_score = 0.0
        if atr > 0:
            expansion = rng / atr
            if expansion > 1.0:
                atr_score = min((expansion - 1.0) / 1.5, 1.0)

        return round(body_score * 0.7 + atr_score * 0.3, 3)

    @staticmethod
    def doji_score(body: float, rng: float) -> float:
        """
        Doji: body cực nhỏ so với range = thị trường phân vân.
        XAU doji tại range boundary = KHÔNG nên trade.

        Score 0-1: cao hơn = doji rõ hơn
        """
        if rng <= 0:
            return 0.0

        body_ratio = body / rng
        if body_ratio > 0.15:
            return 0.0

        # Nhỏ hơn = doji rõ hơn
        return round(1.0 - body_ratio / 0.15, 3)

    @staticmethod
    def marubozu_score(body: float, upper_wick: float, lower_wick: float,
                       rng: float) -> float:
        """
        Marubozu: full body, gần như không có wick.
        = Control hoàn toàn bởi 1 bên (bull hoặc bear).
        XAU marubozu = tín hiệu continuation rất mạnh.

        Score 0-1
        """
        if rng <= 0:
            return 0.0

        body_ratio = body / rng
        wick_total = (upper_wick + lower_wick) / rng

        if body_ratio < 0.85:
            return 0.0

        return round(body_ratio * 0.6 + (1.0 - wick_total) * 0.4, 3)

    @staticmethod
    def engulfing_score(bar, prev_bar) -> float:
        """
        Engulfing: nến hiện tại bao trùm hoàn toàn nến trước.
        XAU engulfing sau sweep = confirmation cực mạnh.

        Score 0-1
        """
        prev_body = abs(prev_bar.close - prev_bar.open)
        curr_body = abs(bar.close - bar.open)
        prev_rng = prev_bar.high - prev_bar.low
        curr_rng = bar.high - bar.low

        if prev_body <= 0 or curr_body <= 0:
            return 0.0

        # Nến hiện tại phải ngược chiều nến trước
        prev_bull = prev_bar.close > prev_bar.open
        curr_bull = bar.close > bar.open
        if prev_bull == curr_bull:
            return 0.0

        # Body hiện tại phải lớn hơn body trước
        body_ratio = curr_body / prev_body
        if body_ratio < 1.0:
            return 0.0

        # Range hiện tại bao trùm range trước
        range_engulf = 0.0
        if bar.high >= prev_bar.high and bar.low <= prev_bar.low:
            range_engulf = 1.0
        elif curr_rng > prev_rng:
            range_engulf = 0.5

        body_score = min((body_ratio - 1.0) / 1.5, 1.0)

        return round(body_score * 0.6 + range_engulf * 0.4, 3)

    # ── XAU-Specific Analysis ──────────────────────────────────────────

    @staticmethod
    def is_institutional_rejection(bar, level: float, atr: float) -> bool:
        """
        Institutional rejection = nến có wick vượt qua level rồi close ngược.
        Đặc trưng XAU: institutions quét liquidity rồi đảo chiều.

        Conditions:
        1. High hoặc Low vượt qua level
        2. Close ở phía ngược lại của level
        3. Wick vượt level >= 0.2 * ATR (đủ sâu để quét SL)
        4. Body chiếm < 40% range (rejection, không phải momentum)
        """
        if atr <= 0:
            return False

        rng = bar.high - bar.low
        if rng <= 0:
            return False

        body = abs(bar.close - bar.open)
        body_ratio = body / rng

        # Body không quá lớn (rejection = wick dominates)
        if body_ratio > 0.45:
            return False

        min_sweep_depth = atr * 0.2

        # Rejection từ trên (bearish rejection tại resistance)
        if bar.high > level + min_sweep_depth and bar.close < level:
            upper_wick = bar.high - max(bar.close, bar.open)
            if upper_wick / rng >= 0.5:
                return True

        # Rejection từ dưới (bullish rejection tại support)
        if bar.low < level - min_sweep_depth and bar.close > level:
            lower_wick = min(bar.close, bar.open) - bar.low
            if lower_wick / rng >= 0.5:
                return True

        return False

    @staticmethod
    def is_momentum_breakout(bar, atr: float) -> bool:
        """
        Momentum breakout candle:
        - Body > 60% range
        - Range > 1.2 * ATR (expansion)
        - Đây là nến breakout thật, institutions đang push.
        """
        if atr <= 0:
            return False

        rng = bar.high - bar.low
        body = abs(bar.close - bar.open)

        if rng <= 0:
            return False

        body_ratio = body / rng
        expansion = rng / atr

        return body_ratio >= 0.60 and expansion >= 1.2

    @staticmethod
    def rejection_score_at_level(bar, level: float, atr: float) -> float:
        """
        Score 0-1 cho mức độ rejection tại 1 level cụ thể.
        Dùng cho breakout filter: rejection = fake breakout.

        Cao = rejection mạnh (wick dài vượt level, close ngược)
        Thấp = không có rejection (momentum through level)
        """
        if atr <= 0:
            return 0.0

        rng = bar.high - bar.low
        if rng <= 0:
            return 0.0

        body = abs(bar.close - bar.open)

        # Check sweep above level
        if bar.high > level and bar.close < level:
            sweep_depth = bar.high - level
            depth_score = min(sweep_depth / (atr * 0.5), 1.0)

            upper_wick = bar.high - max(bar.close, bar.open)
            wick_score = min(upper_wick / rng / 0.6, 1.0)

            body_penalty = min(body / rng / 0.4, 1.0)
            return round(depth_score * 0.4 + wick_score * 0.4 + (1.0 - body_penalty) * 0.2, 3)

        # Check sweep below level
        if bar.low < level and bar.close > level:
            sweep_depth = level - bar.low
            depth_score = min(sweep_depth / (atr * 0.5), 1.0)

            lower_wick = min(bar.close, bar.open) - bar.low
            wick_score = min(lower_wick / rng / 0.6, 1.0)

            body_penalty = min(body / rng / 0.4, 1.0)
            return round(depth_score * 0.4 + wick_score * 0.4 + (1.0 - body_penalty) * 0.2, 3)

        return 0.0

    @staticmethod
    def session_candle_bias(bars: list, session_start: int, session_end: int) -> tuple:
        """
        Tổng hợp bias nến trong 1 session.

        Returns: (bias, strength)
            bias: "bullish", "bearish", "neutral"
            strength: 0-1 (mạnh yếu)
        """
        if not bars:
            return "neutral", 0.0

        session_bars = [
            b for b in bars
            if session_start <= b.time.hour < session_end
        ]

        if not session_bars:
            return "neutral", 0.0

        bull_count = sum(1 for b in session_bars if b.close > b.open)
        bear_count = sum(1 for b in session_bars if b.close < b.open)
        total = len(session_bars)

        bull_body = sum(b.close - b.open for b in session_bars if b.close > b.open)
        bear_body = sum(b.open - b.close for b in session_bars if b.close < b.open)

        if bull_body > bear_body * 1.3:
            strength = min(bull_count / total, 1.0) if total > 0 else 0.0
            return "bullish", round(strength, 2)
        elif bear_body > bull_body * 1.3:
            strength = min(bear_count / total, 1.0) if total > 0 else 0.0
            return "bearish", round(strength, 2)
        else:
            return "neutral", 0.0
