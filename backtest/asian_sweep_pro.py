"""
Asian Sweep Pro — The ONE Setup That Actually Works on Gold
===========================================================
Thiết kế bởi tư duy trader chuyên nghiệp, không phải programmer.

LOGIC (đơn giản đến brutal):
  1. Asian session (00-07 UTC): Ghi lại HIGH và LOW
  2. London open (07-11 UTC): ĐỢI giá sweep qua Asian H/L
  3. KHÔNG vào lệnh ở nến sweep. ĐỢI nến xác nhận tiếp theo.
  4. Entry: Nến M15 confirmation (close back inside range)
  5. SL: Đỉnh/đáy của wick sweep + buffer nhỏ
  6. TP1: Asian range midpoint (conservative — HIT RATE CAO)
  7. TP2: Đối diện Asian range boundary (aggressive)
  8. Max 1 trade/ngày. Xong rồi nghỉ.

TẠI SAO SETUP NÀY HOẠT ĐỘNG:
  - Gold CÓ THÓI QUEN sweep Asian range mỗi sáng London
  - Institutions đặt SL phía trên/dưới Asian H/L
  - Market maker quét SL → liquidity → đảo chiều
  - Setup này exploit CHÍNH XÁC hành vi đó
  - M15 confirmation = filter fake sweep, chỉ vào real reversal

KEY INSIGHT (cái mà system trước thiếu):
  - KHÔNG trade nến sweep. Vào nến SAU — confirmation.
  - SL rất chặt (wick extreme) → R:R tự nhiên cao
  - TP1 ở midpoint = gần như chắc chắn hit
  - Nếu TP1 hit → move SL to BE, let TP2 run

TIMEFRAME: M15 entries (aggregate từ M5 data)
  - M5 quá noisy, M15 là sweet spot cho XAU intraday
  - H1 quá chậm, miss entry timing
"""

import math
from typing import Optional, Dict, List, Tuple
from .strategy import BaseStrategy, Bar, OrderType


class AsianSweepPro(BaseStrategy):
    """
    The ONE setup: Asian Range Sweep Reversal on M15.
    Focus on ONE thing. Do it perfectly.
    """

    def __init__(
        self,
        # ── Session hours (UTC) ──
        asian_start: int = 0,
        asian_end: int = 7,
        entry_start: int = 7,      # London open
        entry_end: int = 11,       # Entry window closes
        close_hour: int = 20,      # Force close all

        # ── Sweep detection ──
        min_sweep_pips: float = 1.0,    # Sweep phải vượt range ít nhất X pips ($1)
        max_sweep_pips: float = 15.0,   # Sweep quá sâu = momentum, không phải sweep

        # ── Range filter ──
        min_range_pips: float = 5.0,    # Asian range tối thiểu $5
        max_range_pips: float = 30.0,   # Asian range quá rộng = skip

        # ── Confirmation candle ──
        confirm_body_min: float = 0.40,  # Body >= 40% range (direction confirmed)
        confirm_close_inside: bool = True,  # Close phải inside Asian range
        max_confirm_bars: int = 3,       # Đợi tối đa 3 bars sau sweep

        # ── SL ──
        sl_buffer_pips: float = 1.5,     # SL = sweep extreme + $1.5

        # ── TP ──
        tp1_at_midpoint: bool = True,    # TP1 = Asian range midpoint
        tp2_at_opposite: bool = True,    # TP2 = opposite range boundary
        tp_min_pips: float = 3.0,        # TP tối thiểu $3

        # ── Trade management ──
        move_sl_at_tp1: bool = True,     # Move SL to entry khi TP1 hit
        trail_after_tp1: bool = True,    # Trail SL sau TP1
        trail_step_pips: float = 2.0,    # Trail step $2
        max_hold_bars: int = 40,         # Force close sau 40 bars (~10h M15)

        # ── Split or single lot ──
        lot: float = 0.1,
        split_tp: bool = True,           # True = split 50/50 TP1/TP2

        # ── Daily limits ──
        max_trades_per_day: int = 1,     # MỘT trade/ngày. Period.
        max_daily_loss_pips: float = 15.0,  # Dừng nếu lỗ $15

        # ── Optional EMA bias ──
        use_ema_bias: bool = True,
        ema_period: int = 100,           # EMA100 trên M15 = trend D1
    ):
        super().__init__()
        # Session
        self.asian_start = asian_start
        self.asian_end = asian_end
        self.entry_start = entry_start
        self.entry_end = entry_end
        self.close_hour = close_hour

        # Sweep
        self.min_sweep_pips = min_sweep_pips
        self.max_sweep_pips = max_sweep_pips

        # Range
        self.min_range_pips = min_range_pips
        self.max_range_pips = max_range_pips

        # Confirmation
        self.confirm_body_min = confirm_body_min
        self.confirm_close_inside = confirm_close_inside
        self.max_confirm_bars = max_confirm_bars

        # SL
        self.sl_buffer_pips = sl_buffer_pips

        # TP
        self.tp1_at_midpoint = tp1_at_midpoint
        self.tp2_at_opposite = tp2_at_opposite
        self.tp_min_pips = tp_min_pips

        # Management
        self.move_sl_at_tp1 = move_sl_at_tp1
        self.trail_after_tp1 = trail_after_tp1
        self.trail_step_pips = trail_step_pips
        self.max_hold_bars = max_hold_bars

        # Lot
        self.lot = lot
        self.split_tp = split_tp

        # Daily
        self.max_trades_per_day = max_trades_per_day
        self.max_daily_loss_pips = max_daily_loss_pips

        # EMA
        self.use_ema_bias = use_ema_bias
        self.ema_period = ema_period

        # ── Internal state ──
        self._warmup = 200  # Need EMA100 on M15
        self._today: str = ""

        # Asian range
        self._asian_high: float = 0.0
        self._asian_low: float = float("inf")
        self._asian_mid: float = 0.0
        self._range_valid: bool = False

        # Sweep tracking
        self._sweep_detected: bool = False
        self._sweep_type: str = ""         # "BSL" or "SSL"
        self._sweep_extreme: float = 0.0   # Wick extreme of sweep candle
        self._sweep_bar_idx: int = 0       # When sweep happened
        self._bars_since_sweep: int = 0

        # Daily tracking
        self._traded_today: bool = False
        self._daily_pnl: float = 0.0
        self._daily_stopped: bool = False

        # Trade management
        self._trade_meta: Dict[int, dict] = {}

    def on_init(self):
        self._reset_day("")

    def on_bar(self, bar: Bar):
        if len(self._bars) < self._warmup:
            return

        day = bar.time.strftime("%Y-%m-%d")
        h = bar.time.hour
        m = bar.time.minute

        # ── New day ──
        if day != self._today:
            self._reset_day(day)

        # ── Manage open trades ──
        self._manage_trades(bar)

        # ── Daily stop ──
        if self._daily_stopped:
            return

        # ── Close before end of day ──
        if h >= self.close_hour:
            if self.open_trades:
                self.close_all()
            return

        # ═══════════════════════════════════════════════════════════
        # PHASE 1: BUILD ASIAN RANGE (00-07 UTC)
        # ═══════════════════════════════════════════════════════════
        if self.asian_start <= h < self.asian_end:
            self._asian_high = max(self._asian_high, bar.high)
            self._asian_low = min(self._asian_low, bar.low)
            return

        # Validate range once at Asian close
        if h == self.asian_end and m < 15 and not self._range_valid:
            self._finalize_asian_range()
            return

        # ═══════════════════════════════════════════════════════════
        # PHASE 2: WAIT FOR SWEEP (07-11 UTC)
        # ═══════════════════════════════════════════════════════════
        if not self._range_valid:
            return

        if h < self.entry_start or h >= self.entry_end:
            # Ngoài cửa sổ entry → reset sweep
            if h >= self.entry_end:
                self._sweep_detected = False
            return

        if self._traded_today:
            return

        if len(self.open_trades) >= 1:
            return

        # ── Step A: Detect sweep (nến sweep) ──
        if not self._sweep_detected:
            self._detect_sweep(bar)
            return

        # ── Step B: Wait for confirmation (nến SAU sweep) ──
        self._bars_since_sweep += 1
        if self._bars_since_sweep > self.max_confirm_bars:
            # Timeout — reset
            self._sweep_detected = False
            return

        self._check_confirmation(bar)

    # ═══════════════════════════════════════════════════════════════
    # CORE LOGIC
    # ═══════════════════════════════════════════════════════════════

    def _finalize_asian_range(self):
        """Validate Asian range at session close."""
        if self._asian_high <= self._asian_low:
            return

        rng = self._asian_high - self._asian_low
        if rng < self.min_range_pips:
            return  # Too tight
        if rng > self.max_range_pips:
            return  # Too wide

        self._asian_mid = (self._asian_high + self._asian_low) / 2
        self._range_valid = True

    def _detect_sweep(self, bar: Bar):
        """
        Detect sweep of Asian range.
        Sweep = price went BEYOND range, then came BACK.
        We DON'T enter here. We just mark the sweep.
        """
        asian_range = self._asian_high - self._asian_low

        # ── BSL: Sweep of highs (price went above Asian high) ──
        if bar.high > self._asian_high:
            sweep_depth = bar.high - self._asian_high

            if sweep_depth < self.min_sweep_pips:
                return  # Too shallow
            if sweep_depth > self.max_sweep_pips:
                return  # Too deep = real breakout, not sweep

            # Bar must show rejection (close back towards or inside range)
            # Either: close < asian_high (ideal) or close < bar open (bearish)
            if bar.close < self._asian_high or bar.close < bar.open:
                self._sweep_detected = True
                self._sweep_type = "BSL"
                self._sweep_extreme = bar.high
                self._sweep_bar_idx = len(self._bars) - 1
                self._bars_since_sweep = 0
                return

        # ── SSL: Sweep of lows (price went below Asian low) ──
        if bar.low < self._asian_low:
            sweep_depth = self._asian_low - bar.low

            if sweep_depth < self.min_sweep_pips:
                return
            if sweep_depth > self.max_sweep_pips:
                return

            if bar.close > self._asian_low or bar.close > bar.open:
                self._sweep_detected = True
                self._sweep_type = "SSL"
                self._sweep_extreme = bar.low
                self._sweep_bar_idx = len(self._bars) - 1
                self._bars_since_sweep = 0
                return

    def _check_confirmation(self, bar: Bar):
        """
        Check if current bar confirms the sweep reversal.
        THIS is the actual entry logic.

        Confirmation = bullish/bearish candle closing INSIDE Asian range
        that confirms the reversal direction.
        """
        rng = bar.high - bar.low
        if rng <= 0:
            return

        body = abs(bar.close - bar.open)
        body_ratio = body / rng

        # Body must be meaningful
        if body_ratio < self.confirm_body_min:
            return

        asian_range = self._asian_high - self._asian_low

        if self._sweep_type == "BSL":
            # Sweep highs → expect SELL (bearish reversal)
            # Confirmation: bearish candle closing inside range
            if bar.close >= bar.open:
                return  # Not bearish
            if self.confirm_close_inside and bar.close > self._asian_high:
                return  # Close not inside range

            # EMA bias check
            if self.use_ema_bias:
                ema = self.ema(self.ema_period)
                # Nếu price WAY above EMA, vẫn cho phép sell sweep
                # (sweep reversal có thể ngược trend ngắn hạn)
                # Chỉ block nếu trend quá mạnh
                if bar.close > ema * 1.005:  # 0.5% above EMA = strong uptrend
                    # Trong strong uptrend, sweep sell rủi ro cao → skip
                    pass  # Cho phép, nhưng có thể thêm filter sau

            # ── ENTRY: SELL ──
            sl = self._sweep_extreme + self.sl_buffer_pips
            sl_distance = sl - bar.close

            # TP1: Asian midpoint
            tp1 = self._asian_mid
            tp1_distance = bar.close - tp1

            # TP2: Asian low (opposite boundary)
            tp2 = self._asian_low
            tp2_distance = bar.close - tp2

            # Validate TP distances
            if tp1_distance < self.tp_min_pips:
                # Price already too close to midpoint → use opposite boundary
                tp1 = self._asian_low
                tp1_distance = bar.close - tp1

            if tp1_distance < self.tp_min_pips:
                return  # Not enough room for TP

            # R:R check
            rr = tp1_distance / sl_distance if sl_distance > 0 else 0
            if rr < 1.0:
                return  # R:R too low even for TP1

            self._execute_sell(bar, sl, tp1, tp2, sl_distance, tp1_distance)

        elif self._sweep_type == "SSL":
            # Sweep lows → expect BUY (bullish reversal)
            if bar.close <= bar.open:
                return  # Not bullish
            if self.confirm_close_inside and bar.close < self._asian_low:
                return

            # EMA bias
            if self.use_ema_bias:
                ema = self.ema(self.ema_period)
                if bar.close < ema * 0.995:
                    pass  # Strong downtrend, but allow sweep buy for now

            # ── ENTRY: BUY ──
            sl = self._sweep_extreme - self.sl_buffer_pips
            sl_distance = bar.close - sl

            tp1 = self._asian_mid
            tp1_distance = tp1 - bar.close

            tp2 = self._asian_high
            tp2_distance = tp2 - bar.close

            if tp1_distance < self.tp_min_pips:
                tp1 = self._asian_high
                tp1_distance = tp1 - bar.close

            if tp1_distance < self.tp_min_pips:
                return

            rr = tp1_distance / sl_distance if sl_distance > 0 else 0
            if rr < 1.0:
                return

            self._execute_buy(bar, sl, tp1, tp2, sl_distance, tp1_distance)

    def _execute_sell(self, bar: Bar, sl: float, tp1: float, tp2: float,
                      sl_dist: float, tp1_dist: float):
        """Execute SELL entry."""
        if self.split_tp and tp2 < tp1:
            # Split: half at TP1, half at TP2
            lot_each = round(self.lot / 2, 2) or 0.01
            t1 = self.sell(volume=lot_each, sl=sl, tp=tp1,
                           comment="ASP-SELL-TP1")
            t2 = self.sell(volume=lot_each, sl=sl, tp=tp2,
                           comment="ASP-SELL-TP2")
            self._register(t1, bar, tp1, "tp1")
            self._register(t2, bar, tp2, "tp2")
        else:
            t = self.sell(volume=self.lot, sl=sl, tp=tp1,
                          comment="ASP-SELL")
            self._register(t, bar, tp1, "single")

        self._traded_today = True
        self._sweep_detected = False

    def _execute_buy(self, bar: Bar, sl: float, tp1: float, tp2: float,
                     sl_dist: float, tp1_dist: float):
        """Execute BUY entry."""
        if self.split_tp and tp2 > tp1:
            lot_each = round(self.lot / 2, 2) or 0.01
            t1 = self.buy(volume=lot_each, sl=sl, tp=tp1,
                          comment="ASP-BUY-TP1")
            t2 = self.buy(volume=lot_each, sl=sl, tp=tp2,
                          comment="ASP-BUY-TP2")
            self._register(t1, bar, tp1, "tp1")
            self._register(t2, bar, tp2, "tp2")
        else:
            t = self.buy(volume=self.lot, sl=sl, tp=tp1,
                         comment="ASP-BUY")
            self._register(t, bar, tp1, "single")

        self._traded_today = True
        self._sweep_detected = False

    # ═══════════════════════════════════════════════════════════════
    # TRADE MANAGEMENT
    # ═══════════════════════════════════════════════════════════════

    def _register(self, trade, bar: Bar, tp: float, tp_type: str):
        """Register trade metadata."""
        self._trade_meta[trade.id] = {
            "entry": bar.close,
            "tp": tp,
            "tp_type": tp_type,
            "entry_bar_idx": len(self._bars) - 1,
            "be_set": False,
            "tp1_hit": False,
            "best_price": bar.close,
        }

    def _manage_trades(self, bar: Bar):
        """Manage open trades."""
        for trade in list(self.open_trades):
            meta = self._trade_meta.get(trade.id)
            if meta is None:
                continue

            entry = meta["entry"]
            bars_held = (len(self._bars) - 1) - meta["entry_bar_idx"]

            # Max hold
            if bars_held >= self.max_hold_bars:
                self.close(trade)
                continue

            if trade.type == OrderType.BUY:
                # Track best price
                if bar.high > meta["best_price"]:
                    meta["best_price"] = bar.high

                # TP1 hit detection (for split trades)
                if meta["tp_type"] == "tp2" and not meta["tp1_hit"]:
                    # Check if TP1 level was reached
                    tp1_level = self._asian_mid
                    if bar.high >= tp1_level:
                        meta["tp1_hit"] = True
                        # Move SL to breakeven
                        if self.move_sl_at_tp1 and trade.sl < entry:
                            trade.sl = entry + 0.5
                            meta["be_set"] = True

                # Breakeven for single trades
                if meta["tp_type"] in ("single", "tp1"):
                    tp = meta["tp"]
                    tp_dist = tp - entry
                    if tp_dist > 0 and not meta["be_set"]:
                        if bar.high >= entry + tp_dist * 0.5:
                            trade.sl = entry + 0.5
                            meta["be_set"] = True

                # Trailing
                if meta["be_set"] and self.trail_after_tp1:
                    trail_sl = meta["best_price"] - self.trail_step_pips
                    if trail_sl > trade.sl:
                        trade.sl = trail_sl

            else:  # SELL
                if bar.low < meta["best_price"]:
                    meta["best_price"] = bar.low

                if meta["tp_type"] == "tp2" and not meta["tp1_hit"]:
                    tp1_level = self._asian_mid
                    if bar.low <= tp1_level:
                        meta["tp1_hit"] = True
                        if self.move_sl_at_tp1 and trade.sl > entry:
                            trade.sl = entry - 0.5
                            meta["be_set"] = True

                if meta["tp_type"] in ("single", "tp1"):
                    tp = meta["tp"]
                    tp_dist = entry - tp
                    if tp_dist > 0 and not meta["be_set"]:
                        if bar.low <= entry - tp_dist * 0.5:
                            trade.sl = entry - 0.5
                            meta["be_set"] = True

                if meta["be_set"] and self.trail_after_tp1:
                    trail_sl = meta["best_price"] + self.trail_step_pips
                    if trail_sl < trade.sl:
                        trade.sl = trail_sl

    def on_trade_close(self, trade):
        meta = self._trade_meta.pop(trade.id, None)
        self._daily_pnl += trade.profit

        if self.max_daily_loss_pips > 0:
            # Check daily loss (approximate)
            if self._daily_pnl < -self.max_daily_loss_pips * self.lot * 10:
                self._daily_stopped = True
                for t in list(self.open_trades):
                    self.close(t)

    # ═══════════════════════════════════════════════════════════════
    # DAILY RESET
    # ═══════════════════════════════════════════════════════════════

    def _reset_day(self, day: str):
        self._today = day
        self._asian_high = 0.0
        self._asian_low = float("inf")
        self._asian_mid = 0.0
        self._range_valid = False
        self._sweep_detected = False
        self._sweep_type = ""
        self._sweep_extreme = 0.0
        self._sweep_bar_idx = 0
        self._bars_since_sweep = 0
        self._traded_today = False
        self._daily_pnl = 0.0
        self._daily_stopped = False
        self._trade_meta = {}
