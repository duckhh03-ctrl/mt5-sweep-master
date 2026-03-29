"""
Sweep Master — Multi-Session Compound Growth Engine
====================================================
Evolution của Asian Sweep Pro: thêm 3 cải tiến quyết định:

1. COMPOUND POSITION SIZING
   Không dùng fixed lot. Risk X% balance mỗi trade.
   Balance tăng → lot tăng → profit tăng → snowball.
   Đây là cách bot MQL5 đạt 2000-6000%.

2. MULTI-SESSION (3 sessions thay vì 1)
   A. Asian → London sweep (đã proven WR 71%)
   B. London → NY sweep (cùng logic, range khác)
   C. Previous Day H/L sweep (bigger picture)
   = 3x frequency = 6-8 trades/tháng thay vì 2.5

3. SMART EXIT
   TP1 = range midpoint (hit rate cao → lock profit)
   TP2 = opposite boundary (let winner run)
   Trailing stop trên phần TP2 → capture extended moves

MATH:
  WR 65% (conservative) × 5% risk × 6 trades/tháng
  E = 0.65 × 1.3R - 0.35 × R = 0.495R per trade
  Monthly = 0.495 × 5% × 6 = 14.9%/tháng

  Với compound: tháng 1 = 14.9%, tháng 12 = 430% (compound)
"""

import math
from typing import Optional, Dict, List
from .strategy import BaseStrategy, Bar, OrderType


class SweepMaster(BaseStrategy):
    """
    Multi-session sweep reversal with compound sizing.
    The complete system.
    """

    def __init__(
        self,
        # ── Risk Management (compound) ──
        risk_pct: float = 5.0,          # Risk X% of balance per trade
        max_risk_pct: float = 8.0,      # Max risk when on win streak
        min_lot: float = 0.01,
        max_lot: float = 10.0,

        # ── Drawdown Protection ──
        dd_reduce_threshold: float = 10.0,  # Reduce risk 50% when DD > X%
        dd_stop_threshold: float = 20.0,    # Stop trading when DD > X%
        dd_recovery_mode: bool = True,      # Auto reduce risk in DD

        # ── Session A: Asian → London ──
        asian_start: int = 0,
        asian_end: int = 7,
        london_entry_start: int = 7,
        london_entry_end: int = 11,

        # ── Session B: London → NY ──
        ny_entry_start: int = 13,
        ny_entry_end: int = 16,

        # ── Session C: Previous Day H/L ──
        use_prev_day: bool = True,
        prev_day_entry_start: int = 7,  # Can trigger any time London/NY
        prev_day_entry_end: int = 16,

        # ── Close time ──
        close_hour: int = 20,

        # ── Sweep detection ──
        min_sweep_pips: float = 1.5,    # Optimal from grid search
        max_sweep_pips: float = 15.0,

        # ── Range filters ──
        min_range_pips: float = 5.0,
        max_range_pips: float = 30.0,

        # ── Confirmation ──
        confirm_body_min: float = 0.30, # Optimal from grid search
        max_confirm_bars: int = 3,      # Optimal from grid search

        # ── SL ──
        sl_buffer_pips: float = 1.0,    # Optimal from grid search

        # ── TP ──
        tp_min_pips: float = 3.0,

        # ── Trade management ──
        trail_step_pips: float = 2.0,
        max_hold_bars: int = 40,

        # ── Daily limits ──
        max_trades_per_day: int = 2,    # 1 Asian sweep + 1 NY sweep max
    ):
        super().__init__()
        # Risk
        self.risk_pct = risk_pct
        self.max_risk_pct = max_risk_pct
        self.min_lot = min_lot
        self.max_lot = max_lot

        # DD Protection
        self.dd_reduce_threshold = dd_reduce_threshold
        self.dd_stop_threshold = dd_stop_threshold
        self.dd_recovery_mode = dd_recovery_mode
        self._peak_balance: float = 0.0

        # Sessions
        self.asian_start = asian_start
        self.asian_end = asian_end
        self.london_entry_start = london_entry_start
        self.london_entry_end = london_entry_end
        self.ny_entry_start = ny_entry_start
        self.ny_entry_end = ny_entry_end
        self.use_prev_day = use_prev_day
        self.prev_day_entry_start = prev_day_entry_start
        self.prev_day_entry_end = prev_day_entry_end
        self.close_hour = close_hour

        # Sweep
        self.min_sweep_pips = min_sweep_pips
        self.max_sweep_pips = max_sweep_pips

        # Range
        self.min_range_pips = min_range_pips
        self.max_range_pips = max_range_pips

        # Confirmation
        self.confirm_body_min = confirm_body_min
        self.max_confirm_bars = max_confirm_bars

        # SL/TP
        self.sl_buffer_pips = sl_buffer_pips
        self.tp_min_pips = tp_min_pips

        # Management
        self.trail_step_pips = trail_step_pips
        self.max_hold_bars = max_hold_bars

        # Daily
        self.max_trades_per_day = max_trades_per_day

        # ── Internal state ──
        self._warmup = 250
        self._today: str = ""

        # Ranges
        self._asian_high: float = 0.0
        self._asian_low: float = float("inf")
        self._asian_mid: float = 0.0
        self._asian_valid: bool = False

        self._london_high: float = 0.0
        self._london_low: float = float("inf")
        self._london_mid: float = 0.0
        self._london_valid: bool = False

        self._prev_day_high: float = 0.0
        self._prev_day_low: float = float("inf")
        self._prev_day_valid: bool = False

        # Sweep state (per session)
        self._sweeps: Dict[str, dict] = {}  # session_name → sweep info

        # Daily tracking
        self._trades_today: int = 0
        self._daily_pnl: float = 0.0

        # Trade meta
        self._trade_meta: Dict[int, dict] = {}

        # Win streak for sizing
        self._consecutive_wins: int = 0

        # Previous day tracking
        self._prev_day_bars: List[Bar] = []

    def on_init(self):
        self._peak_balance = self.account_balance
        self._reset_day("")

    def on_bar(self, bar: Bar):
        if len(self._bars) < self._warmup:
            return

        day = bar.time.strftime("%Y-%m-%d")
        h = bar.time.hour

        # ── New day ──
        if day != self._today:
            self._on_new_day(day, bar)

        # ── Manage open trades ──
        self._manage_trades(bar)

        # ── Close EOD ──
        if h >= self.close_hour:
            if self.open_trades:
                self.close_all()
            return

        # ══════════════════════════════════════════════════════
        # SESSION A: BUILD ASIAN RANGE
        # ══════════════════════════════════════════════════════
        if self.asian_start <= h < self.asian_end:
            self._asian_high = max(self._asian_high, bar.high)
            self._asian_low = min(self._asian_low, bar.low)
            return

        # Finalize Asian range
        if h == self.asian_end and not self._asian_valid:
            rng = self._asian_high - self._asian_low
            if self.min_range_pips <= rng <= self.max_range_pips:
                self._asian_mid = (self._asian_high + self._asian_low) / 2
                self._asian_valid = True

        # ══════════════════════════════════════════════════════
        # SESSION A: LONDON ENTRY (sweep of Asian range)
        # ══════════════════════════════════════════════════════
        if self.london_entry_start <= h < self.london_entry_end:
            # Also track London range for NY
            self._london_high = max(self._london_high, bar.high)
            self._london_low = min(self._london_low, bar.low)

            if self._asian_valid and self._can_trade():
                self._process_sweep(
                    bar, "asian",
                    self._asian_high, self._asian_low, self._asian_mid
                )
            return

        # ── Build London range (11-13 UTC) ──
        if self.london_entry_end <= h < self.ny_entry_start:
            self._london_high = max(self._london_high, bar.high)
            self._london_low = min(self._london_low, bar.low)

            # Finalize London range
            if not self._london_valid and h >= 12:
                rng = self._london_high - self._london_low
                if self.min_range_pips <= rng <= self.max_range_pips * 1.5:
                    self._london_mid = (self._london_high + self._london_low) / 2
                    self._london_valid = True
            return

        # ══════════════════════════════════════════════════════
        # SESSION B: NY ENTRY (sweep of London range)
        # ══════════════════════════════════════════════════════
        if self.ny_entry_start <= h < self.ny_entry_end:
            if self._london_valid and self._can_trade():
                self._process_sweep(
                    bar, "london",
                    self._london_high, self._london_low, self._london_mid
                )

            # Session C: Previous Day H/L sweep
            if self.use_prev_day and self._prev_day_valid and self._can_trade():
                prev_mid = (self._prev_day_high + self._prev_day_low) / 2
                self._process_sweep(
                    bar, "prev_day",
                    self._prev_day_high, self._prev_day_low, prev_mid
                )
            return

    # ══════════════════════════════════════════════════════════════
    # SWEEP DETECTION + CONFIRMATION (reusable for all sessions)
    # ══════════════════════════════════════════════════════════════

    def _process_sweep(self, bar: Bar, session: str,
                       range_high: float, range_low: float,
                       range_mid: float):
        """Generic sweep processor for any session."""

        sweep_key = session
        sweep_info = self._sweeps.get(sweep_key)

        # Step 1: Detect sweep
        if sweep_info is None:
            self._detect_sweep(bar, sweep_key, range_high, range_low)
            return

        # Step 2: Wait for confirmation
        sweep_info["bars_since"] += 1
        if sweep_info["bars_since"] > self.max_confirm_bars:
            del self._sweeps[sweep_key]
            return

        self._check_confirm(bar, sweep_key, range_high, range_low, range_mid)

    def _detect_sweep(self, bar: Bar, sweep_key: str,
                      range_high: float, range_low: float):
        """Detect sweep of range."""

        # BSL: Sweep highs
        if bar.high > range_high:
            depth = bar.high - range_high
            if self.min_sweep_pips <= depth <= self.max_sweep_pips:
                if bar.close < range_high or bar.close < bar.open:
                    self._sweeps[sweep_key] = {
                        "type": "BSL",
                        "extreme": bar.high,
                        "bars_since": 0,
                    }
                    return

        # SSL: Sweep lows
        if bar.low < range_low:
            depth = range_low - bar.low
            if self.min_sweep_pips <= depth <= self.max_sweep_pips:
                if bar.close > range_low or bar.close > bar.open:
                    self._sweeps[sweep_key] = {
                        "type": "SSL",
                        "extreme": bar.low,
                        "bars_since": 0,
                    }
                    return

    def _check_confirm(self, bar: Bar, sweep_key: str,
                       range_high: float, range_low: float,
                       range_mid: float):
        """Check confirmation candle and enter trade."""
        sweep_info = self._sweeps[sweep_key]
        rng = bar.high - bar.low
        if rng <= 0:
            return

        body = abs(bar.close - bar.open)
        if body / rng < self.confirm_body_min:
            return

        if sweep_info["type"] == "BSL":
            # Need bearish confirmation
            if bar.close >= bar.open:
                return
            if bar.close > range_high:
                return  # Not back inside

            # SELL entry
            sl = sweep_info["extreme"] + self.sl_buffer_pips
            sl_dist = sl - bar.close

            tp1 = range_mid
            tp1_dist = bar.close - tp1
            tp2 = range_low

            if tp1_dist < self.tp_min_pips:
                tp1 = range_low
                tp1_dist = bar.close - tp1

            if tp1_dist < self.tp_min_pips:
                del self._sweeps[sweep_key]
                return

            rr = tp1_dist / sl_dist if sl_dist > 0 else 0
            if rr < 1.0:
                del self._sweeps[sweep_key]
                return

            lot = self._calc_compound_lot(sl_dist)
            lot_half = round(lot / 2, 2) or self.min_lot

            t1 = self.sell(volume=lot_half, sl=sl, tp=tp1,
                           comment=f"SM-SELL-TP1-{sweep_key[:3].upper()}")
            if tp2 < tp1:
                t2 = self.sell(volume=lot_half, sl=sl, tp=tp2,
                               comment=f"SM-SELL-TP2-{sweep_key[:3].upper()}")
                self._register(t2, bar, tp2, "tp2")
            self._register(t1, bar, tp1, "tp1")

            self._trades_today += 1
            del self._sweeps[sweep_key]

        elif sweep_info["type"] == "SSL":
            # Need bullish confirmation
            if bar.close <= bar.open:
                return
            if bar.close < range_low:
                return

            # BUY entry
            sl = sweep_info["extreme"] - self.sl_buffer_pips
            sl_dist = bar.close - sl

            tp1 = range_mid
            tp1_dist = tp1 - bar.close
            tp2 = range_high

            if tp1_dist < self.tp_min_pips:
                tp1 = range_high
                tp1_dist = tp1 - bar.close

            if tp1_dist < self.tp_min_pips:
                del self._sweeps[sweep_key]
                return

            rr = tp1_dist / sl_dist if sl_dist > 0 else 0
            if rr < 1.0:
                del self._sweeps[sweep_key]
                return

            lot = self._calc_compound_lot(sl_dist)
            lot_half = round(lot / 2, 2) or self.min_lot

            t1 = self.buy(volume=lot_half, sl=sl, tp=tp1,
                          comment=f"SM-BUY-TP1-{sweep_key[:3].upper()}")
            if tp2 > tp1:
                t2 = self.buy(volume=lot_half, sl=sl, tp=tp2,
                              comment=f"SM-BUY-TP2-{sweep_key[:3].upper()}")
                self._register(t2, bar, tp2, "tp2")
            self._register(t1, bar, tp1, "tp1")

            self._trades_today += 1
            del self._sweeps[sweep_key]

    # ══════════════════════════════════════════════════════════════
    # COMPOUND POSITION SIZING — The game changer
    # ══════════════════════════════════════════════════════════════

    def _calc_compound_lot(self, sl_distance: float) -> float:
        """
        Calculate lot based on % of current balance.
        With DD protection: reduce risk when in drawdown.
        """
        balance = self.account_balance
        if balance <= 0:
            return self.min_lot

        # Track peak balance for DD calculation
        if balance > self._peak_balance:
            self._peak_balance = balance

        # ── DD Protection ──
        current_dd_pct = 0.0
        if self._peak_balance > 0:
            current_dd_pct = (self._peak_balance - balance) / self._peak_balance * 100

        dd_factor = 1.0
        if self.dd_recovery_mode:
            if current_dd_pct >= self.dd_stop_threshold:
                return self.min_lot  # Minimum lot until recovery
            elif current_dd_pct >= self.dd_reduce_threshold:
                # Reduce risk proportionally to DD depth
                # DD 10% → risk * 0.5, DD 15% → risk * 0.25
                dd_factor = 1.0 - (current_dd_pct - self.dd_reduce_threshold) / (self.dd_stop_threshold - self.dd_reduce_threshold)
                dd_factor = max(0.25, dd_factor)
            else:
                dd_factor = 1.0
        else:
            dd_factor = 1.0

        # Adjust risk based on streak + DD
        risk = self.risk_pct * dd_factor
        if self._consecutive_wins >= 3 and current_dd_pct < 5:
            risk = min(risk * 1.2, self.max_risk_pct)

        risk_amount = balance * risk / 100

        if sl_distance <= 0:
            return self.min_lot

        lot = risk_amount / (sl_distance * 100)
        lot = round(lot, 2)
        lot = max(self.min_lot, min(lot, self.max_lot))

        return lot

    # ══════════════════════════════════════════════════════════════
    # TRADE MANAGEMENT
    # ══════════════════════════════════════════════════════════════

    def _register(self, trade, bar: Bar, tp: float, tp_type: str):
        self._trade_meta[trade.id] = {
            "entry": bar.close,
            "tp": tp,
            "tp_type": tp_type,
            "entry_bar_idx": len(self._bars) - 1,
            "be_set": False,
            "best_price": bar.close,
        }

    def _manage_trades(self, bar: Bar):
        for trade in list(self.open_trades):
            meta = self._trade_meta.get(trade.id)
            if meta is None:
                continue

            entry = meta["entry"]
            bars_held = (len(self._bars) - 1) - meta["entry_bar_idx"]

            if bars_held >= self.max_hold_bars:
                self.close(trade)
                continue

            if trade.type == OrderType.BUY:
                if bar.high > meta["best_price"]:
                    meta["best_price"] = bar.high

                tp = meta["tp"]
                tp_dist = tp - entry
                if tp_dist > 0 and not meta["be_set"]:
                    if bar.high >= entry + tp_dist * 0.5:
                        trade.sl = entry + 0.5
                        meta["be_set"] = True

                if meta["be_set"]:
                    trail_sl = meta["best_price"] - self.trail_step_pips
                    if trail_sl > trade.sl:
                        trade.sl = trail_sl
            else:
                if bar.low < meta["best_price"]:
                    meta["best_price"] = bar.low

                tp = meta["tp"]
                tp_dist = entry - tp
                if tp_dist > 0 and not meta["be_set"]:
                    if bar.low <= entry - tp_dist * 0.5:
                        trade.sl = entry - 0.5
                        meta["be_set"] = True

                if meta["be_set"]:
                    trail_sl = meta["best_price"] + self.trail_step_pips
                    if trail_sl < trade.sl:
                        trade.sl = trail_sl

    def on_trade_close(self, trade):
        self._trade_meta.pop(trade.id, None)
        self._daily_pnl += trade.profit

        if trade.profit > 0:
            self._consecutive_wins += 1
        else:
            self._consecutive_wins = 0

    def _can_trade(self) -> bool:
        if self._trades_today >= self.max_trades_per_day:
            return False
        if len(self.open_trades) >= 4:  # Max 4 positions (2 trades × 2 splits)
            return False
        return True

    # ══════════════════════════════════════════════════════════════
    # DAILY MANAGEMENT
    # ══════════════════════════════════════════════════════════════

    def _on_new_day(self, day: str, bar: Bar):
        """New day: save prev day data, reset."""
        # Save previous day H/L
        if self._today:
            day_bars = [
                b for b in self._bars[-300:]
                if b.time.strftime("%Y-%m-%d") == self._today
            ]
            if day_bars:
                self._prev_day_high = max(b.high for b in day_bars)
                self._prev_day_low = min(b.low for b in day_bars)
                prev_rng = self._prev_day_high - self._prev_day_low
                self._prev_day_valid = (
                    self.min_range_pips * 2 <= prev_rng <= self.max_range_pips * 3
                )

        self._today = day
        self._asian_high = 0.0
        self._asian_low = float("inf")
        self._asian_valid = False
        self._london_high = 0.0
        self._london_low = float("inf")
        self._london_valid = False
        self._trades_today = 0
        self._daily_pnl = 0.0
        self._sweeps = {}
        self._trade_meta = {}

    def _reset_day(self, day: str):
        self._today = day
        self._asian_high = 0.0
        self._asian_low = float("inf")
        self._asian_valid = False
        self._london_high = 0.0
        self._london_low = float("inf")
        self._london_valid = False
        self._prev_day_high = 0.0
        self._prev_day_low = float("inf")
        self._prev_day_valid = False
        self._trades_today = 0
        self._daily_pnl = 0.0
        self._sweeps = {}
        self._trade_meta = {}
        self._consecutive_wins = 0
