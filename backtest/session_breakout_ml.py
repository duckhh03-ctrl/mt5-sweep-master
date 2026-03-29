"""
Session Breakout ML — XAUUSD Multi-Session Breakout Strategy
=============================================================
Chiến lược dựa trên evidence thực tế từ các signal MQL5 top (ATong 6519%,
Kenni Trades 2353%) — tất cả đều dùng session breakout.

Core concept:
  1. Asian session (00-07 UTC) → build range
  2. London open (07-10 UTC) → breakout hoặc sweep reversal Asian range
  3. NY open (13-16 UTC) → breakout hoặc sweep reversal London range
  4. Close all trades trước 20h UTC

2 loại entry:
  A. BREAKOUT:  price break + close beyond range = trade WITH breakout
  B. SWEEP:     price sweep beyond range + close back inside = trade AGAINST (reversal)

ML Filter (optional):
  - XGBoost classify real vs fake breakout
  - Confidence score → dynamic position sizing
  - Disable ML = pure rule-based strategy

Gold-specific:
  - Pin bar rejection = sweep signal
  - Momentum candle = breakout signal
  - Institutional rejection analysis
  - Session-aware ATR thresholds
"""

import math
from typing import Optional, List, Dict
from .strategy import BaseStrategy, Bar, OrderType
from .gold_candle import GoldCandleAnalyzer, CandleScore


class SessionBreakoutML(BaseStrategy):
    """
    XAUUSD Multi-Session Breakout with ML Filter.

    Phases:
      RANGE_BUILD → ENTRY_WINDOW → CONTINUATION → CLOSE_ALL

    Mỗi ngày có tối đa 2 sessions (London + NY), mỗi session max 1-2 trades.
    """

    def __init__(
        self,
        # ── Session hours (UTC) ──
        asian_start: int = 0,
        asian_end: int = 7,
        london_entry_start: int = 7,
        london_entry_end: int = 10,
        ny_entry_start: int = 13,
        ny_entry_end: int = 16,
        close_all_hour: int = 20,

        # ── Range filters ──
        min_range_atr: float = 0.4,       # Min range = X * ATR
        max_range_atr: float = 2.5,       # Max range = X * ATR (quá rộng = skip)

        # ── Breakout thresholds ──
        breakout_body_min: float = 0.60,  # Body >= X * range = momentum breakout
        breakout_close_beyond: bool = True,  # Close phải beyond range
        breakout_expansion: float = 1.3,  # Candle range >= X * ATR (expansion required)

        # ── Sweep thresholds ──
        sweep_depth_atr: float = 0.15,    # Sweep vượt range >= X * ATR (lower = more sensitive)
        sweep_wick_min: float = 0.45,     # Wick >= X * candle range
        sweep_close_inside: bool = True,  # Close phải inside range

        # ── SL/TP ──
        sl_buffer_atr: float = 0.12,      # SL buffer beyond structure
        tp_rr: float = 2.5,               # Risk:Reward target (aggressive)
        tp_atr_max: float = 4.0,          # Max TP distance in ATR
        tp_atr_min: float = 1.0,          # Min TP distance in ATR

        # ── Trade management ──
        breakeven_at: float = 0.4,        # Move SL to BE at 40% TP (protect early)
        trail_at: float = 0.6,            # Start trailing at 60% TP
        trail_step_atr: float = 0.25,     # Trail step = X * ATR
        max_hold_bars: int = 15,          # Force close after N bars (tighter)

        # ── Risk management ──
        lot: float = 0.01,
        max_trades_per_day: int = 3,
        max_trades_per_session: int = 2,
        max_daily_loss_pct: float = 3.0,  # Daily loss limit %

        # ── ML filter ──
        ml_enabled: bool = False,         # Enable ML filter
        ml_min_confidence: float = 0.5,   # Skip below this
        ml_full_size_threshold: float = 0.7,

        # ── Confirmation gates ──
        require_ema_alignment: bool = True,   # EMA trend confirmation
        ema_fast: int = 21,
        ema_slow: int = 50,
        require_rsi_filter: bool = True,      # RSI not extreme
        rsi_period: int = 14,
        rsi_ob: float = 75,                   # Overbought (skip BUY)
        rsi_os: float = 25,                   # Oversold (skip SELL)
    ):
        super().__init__()
        # Session hours
        self.asian_start = asian_start
        self.asian_end = asian_end
        self.london_entry_start = london_entry_start
        self.london_entry_end = london_entry_end
        self.ny_entry_start = ny_entry_start
        self.ny_entry_end = ny_entry_end
        self.close_all_hour = close_all_hour

        # Range filters
        self.min_range_atr = min_range_atr
        self.max_range_atr = max_range_atr

        # Breakout
        self.breakout_body_min = breakout_body_min
        self.breakout_close_beyond = breakout_close_beyond
        self.breakout_expansion = breakout_expansion

        # Sweep
        self.sweep_depth_atr = sweep_depth_atr
        self.sweep_wick_min = sweep_wick_min
        self.sweep_close_inside = sweep_close_inside

        # SL/TP
        self.sl_buffer_atr = sl_buffer_atr
        self.tp_rr = tp_rr
        self.tp_atr_max = tp_atr_max
        self.tp_atr_min = tp_atr_min

        # Trade management
        self.breakeven_at = breakeven_at
        self.trail_at = trail_at
        self.trail_step_atr = trail_step_atr
        self.max_hold_bars = max_hold_bars

        # Risk
        self.lot = lot
        self.max_trades_per_day = max_trades_per_day
        self.max_trades_per_session = max_trades_per_session
        self.max_daily_loss_pct = max_daily_loss_pct

        # ML
        self.ml_enabled = ml_enabled
        self.ml_min_confidence = ml_min_confidence
        self.ml_full_size_threshold = ml_full_size_threshold
        self.ml_filter = None  # Injected externally

        # Confirmation
        self.require_ema_alignment = require_ema_alignment
        self.ema_fast = ema_fast
        self.ema_slow = ema_slow
        self.require_rsi_filter = require_rsi_filter
        self.rsi_period = rsi_period
        self.rsi_ob = rsi_ob
        self.rsi_os = rsi_os

        # ── Internal state ──
        self._warmup = 120
        self._today: str = ""

        # Session ranges
        self._asian_high: float = 0.0
        self._asian_low: float = float("inf")
        self._london_high: float = 0.0
        self._london_low: float = float("inf")

        # Daily tracking
        self._trades_today: int = 0
        self._london_trades: int = 0
        self._ny_trades: int = 0
        self._daily_pnl: float = 0.0
        self._daily_stopped: bool = False

        # Trade management
        self._trade_meta: Dict[int, dict] = {}

        # ML feature logging
        self._trade_features: List[dict] = []

    def on_init(self):
        self._today = ""
        self._asian_high = 0.0
        self._asian_low = float("inf")
        self._london_high = 0.0
        self._london_low = float("inf")
        self._trades_today = 0
        self._london_trades = 0
        self._ny_trades = 0
        self._daily_pnl = 0.0
        self._daily_stopped = False
        self._trade_meta = {}
        self._trade_features = []

    def on_bar(self, bar: Bar):
        if len(self._bars) < self._warmup:
            return

        day = bar.time.strftime("%Y-%m-%d")
        h = bar.time.hour

        # ── New day reset ──
        if day != self._today:
            self._new_day(day)

        # ── Trade management (breakeven, trailing, max hold) ──
        self._manage_trades(bar)

        # ── Daily loss limit check ──
        if self._daily_stopped:
            return

        # ── Close all before end of day ──
        if h >= self.close_all_hour:
            if self.open_trades:
                self.close_all()
            return

        # ── PHASE 1: Build Asian range (00-07 UTC) ──
        if self.asian_start <= h < self.asian_end:
            self._asian_high = max(self._asian_high, bar.high)
            self._asian_low = min(self._asian_low, bar.low)
            return

        # ── PHASE 2: London entry window (07-10 UTC) ──
        if self.london_entry_start <= h < self.london_entry_end:
            # Also build London range for NY
            self._london_high = max(self._london_high, bar.high)
            self._london_low = min(self._london_low, bar.low)

            if self._can_trade("london"):
                self._check_entry(
                    bar=bar,
                    range_high=self._asian_high,
                    range_low=self._asian_low,
                    session="london",
                )
            return

        # ── Build London range during London body (10-13 UTC) ──
        if self.london_entry_end <= h < self.ny_entry_start:
            self._london_high = max(self._london_high, bar.high)
            self._london_low = min(self._london_low, bar.low)
            return

        # ── PHASE 3: NY entry window (13-16 UTC) ──
        if self.ny_entry_start <= h < self.ny_entry_end:
            if self._can_trade("ny"):
                # NY trades breakout/sweep of London range
                self._check_entry(
                    bar=bar,
                    range_high=self._london_high,
                    range_low=self._london_low,
                    session="ny",
                )
            return

    # ── Core Entry Logic ──────────────────────────────────────────────

    def _check_entry(self, bar: Bar, range_high: float, range_low: float,
                     session: str):
        """Check for breakout or sweep reversal entry."""

        # Validate range
        if range_high <= 0 or range_low >= float("inf"):
            return
        if range_high <= range_low:
            return

        atr = self.atr(14)
        if atr <= 0:
            return

        session_range = range_high - range_low

        # Range size filter
        if session_range < atr * self.min_range_atr:
            return  # Range quá nhỏ
        if session_range > atr * self.max_range_atr:
            return  # Range quá rộng

        rng = bar.high - bar.low
        if rng <= 0:
            return

        body = abs(bar.close - bar.open)
        body_ratio = body / rng
        upper_wick = bar.high - max(bar.close, bar.open)
        lower_wick = min(bar.close, bar.open) - bar.low

        # Prev bar for engulfing check
        prev_bar = self._bars[-2] if len(self._bars) >= 2 else None

        # Candle analysis
        candle = GoldCandleAnalyzer.analyze(bar, prev_bar, atr)

        # ── CHECK SWEEP REVERSAL (higher priority — primary signal) ───

        sweep_threshold = atr * self.sweep_depth_atr

        # SELL — Sweep of highs (quét lên rồi close dưới)
        if (bar.high > range_high + sweep_threshold
                and bar.close < range_high):
            wick_ratio = upper_wick / rng if rng > 0 else 0

            if wick_ratio >= self.sweep_wick_min:
                # SL ngay trên đỉnh sweep + buffer nhỏ
                sl = bar.high + atr * self.sl_buffer_atr
                sl_distance = sl - bar.close
                tp = self._calc_tp(bar.close, sl_distance, atr, "sell")

                # Sweep không cần EMA alignment nghiêm ngặt
                # (sweep reversal CÓ THỂ ngược trend)
                # Chỉ filter RSI extreme
                if self.require_rsi_filter:
                    rsi_val = self.rsi(self.rsi_period)
                    if rsi_val < self.rsi_os:
                        return  # Đã oversold, không SELL thêm

                confidence = self._ml_check(
                    bar, range_high, range_low, atr, candle,
                    "sweep_sell", session
                )
                if confidence is None:
                    return

                lot = self._calc_lot(confidence)
                t = self.sell(volume=lot, sl=sl, tp=tp,
                              comment=f"SWEEP-SELL-{session.upper()}")
                self._register_trade(t, bar, confidence, session, "sweep")
                return

        # BUY — Sweep of lows (quét xuống rồi close trên)
        if (bar.low < range_low - sweep_threshold
                and bar.close > range_low):
            wick_ratio = lower_wick / rng if rng > 0 else 0

            if wick_ratio >= self.sweep_wick_min:
                sl = bar.low - atr * self.sl_buffer_atr
                sl_distance = bar.close - sl
                tp = self._calc_tp(bar.close, sl_distance, atr, "buy")

                if self.require_rsi_filter:
                    rsi_val = self.rsi(self.rsi_period)
                    if rsi_val > self.rsi_ob:
                        return

                confidence = self._ml_check(
                    bar, range_high, range_low, atr, candle,
                    "sweep_buy", session
                )
                if confidence is None:
                    return

                lot = self._calc_lot(confidence)
                t = self.buy(volume=lot, sl=sl, tp=tp,
                             comment=f"SWEEP-BUY-{session.upper()}")
                self._register_trade(t, bar, confidence, session, "sweep")
                return

        # ── CHECK MOMENTUM BREAKOUT (stricter — secondary signal) ───

        # Breakout cần: momentum candle + ATR expansion + trend alignment
        candle_rng_vs_atr = rng / atr if atr > 0 else 0
        if candle_rng_vs_atr < self.breakout_expansion:
            return  # Không có expansion = fake breakout

        if body_ratio < self.breakout_body_min:
            return  # Body không đủ lớn

        # SELL breakout
        if bar.close < range_low and candle.direction == -1:
            # SL trên range high (structure-based)
            sl = range_high + atr * self.sl_buffer_atr
            sl_distance = sl - bar.close
            # Cap SL distance
            if sl_distance > atr * 1.5:
                sl = bar.close + atr * 1.5
                sl_distance = sl - bar.close

            tp = self._calc_tp(bar.close, sl_distance, atr, "sell")

            # Breakout CẦN trend alignment nghiêm ngặt
            if not self._confirmation_gates(bar, "sell", atr):
                return

            confidence = self._ml_check(
                bar, range_high, range_low, atr, candle,
                "breakout_sell", session
            )
            if confidence is None:
                return

            lot = self._calc_lot(confidence)
            t = self.sell(volume=lot, sl=sl, tp=tp,
                          comment=f"BRK-SELL-{session.upper()}")
            self._register_trade(t, bar, confidence, session, "breakout")
            return

        # BUY breakout
        if bar.close > range_high and candle.direction == 1:
            sl = range_low - atr * self.sl_buffer_atr
            sl_distance = bar.close - sl
            if sl_distance > atr * 1.5:
                sl = bar.close - atr * 1.5
                sl_distance = bar.close - sl

            tp = self._calc_tp(bar.close, sl_distance, atr, "buy")

            if not self._confirmation_gates(bar, "buy", atr):
                return

            confidence = self._ml_check(
                bar, range_high, range_low, atr, candle,
                "breakout_buy", session
            )
            if confidence is None:
                return

            lot = self._calc_lot(confidence)
            t = self.buy(volume=lot, sl=sl, tp=tp,
                         comment=f"BRK-BUY-{session.upper()}")
            self._register_trade(t, bar, confidence, session, "breakout")
            return

    # ── Confirmation Gates ────────────────────────────────────────────

    def _confirmation_gates(self, bar: Bar, direction: str, atr: float) -> bool:
        """
        Multi-gate confirmation — mỗi gate là 1 filter.
        Tất cả phải pass mới được vào lệnh.
        """
        # Gate 1: EMA alignment (STRICT for breakouts)
        if self.require_ema_alignment:
            ema_f = self.ema(self.ema_fast)
            ema_s = self.ema(self.ema_slow)
            ema_200 = self.ema(200) if len(self._bars) >= 200 else ema_s

            if direction == "buy":
                # BUY breakout: EMA fast > slow (uptrend)
                if ema_f < ema_s:
                    return False
                if bar.close < ema_f:
                    return False

            if direction == "sell":
                # SELL breakout: cần DOWNTREND confirmed
                # EMA fast < slow VÀ price < EMA200
                if ema_f > ema_s:
                    return False
                if bar.close > ema_f:
                    return False
                # Extra: khi price > EMA200, KHÔNG sell breakout
                # (overall trend vẫn lên)
                if bar.close > ema_200:
                    return False

        # Gate 2: RSI not extreme (tránh mua đỉnh bán đáy)
        if self.require_rsi_filter:
            rsi_val = self.rsi(self.rsi_period)
            if direction == "buy" and rsi_val > self.rsi_ob:
                return False
            if direction == "sell" and rsi_val < self.rsi_os:
                return False

        # Gate 3: Không trade khi ATR quá thấp (thị trường chết)
        if atr < 1.0:  # ATR < $1 trên XAU = quá flat
            return False

        return True

    # ── TP Calculation ────────────────────────────────────────────────

    def _calc_tp(self, entry: float, sl_distance: float, atr: float,
                 direction: str) -> float:
        """Calculate TP based on R:R ratio, capped by ATR limits."""
        tp_distance = sl_distance * self.tp_rr

        # Cap TP distance
        tp_distance = max(tp_distance, atr * self.tp_atr_min)
        tp_distance = min(tp_distance, atr * self.tp_atr_max)

        if direction == "buy":
            return entry + tp_distance
        else:
            return entry - tp_distance

    # ── ML Integration ────────────────────────────────────────────────

    def _ml_check(self, bar: Bar, range_high: float, range_low: float,
                  atr: float, candle: CandleScore, signal_type: str,
                  session: str) -> Optional[float]:
        """
        ML filter check. Returns confidence score or None to skip.
        If ML disabled, returns 1.0 (full confidence).
        """
        if not self.ml_enabled or self.ml_filter is None:
            return 1.0

        # Build feature dict for ML
        features = self._extract_features(
            bar, range_high, range_low, atr, candle, signal_type, session
        )

        confidence = self.ml_filter.predict_confidence(features)

        if confidence < self.ml_min_confidence:
            return None  # Skip trade

        return confidence

    def _extract_features(self, bar: Bar, range_high: float, range_low: float,
                          atr: float, candle: CandleScore, signal_type: str,
                          session: str) -> dict:
        """Extract features for ML prediction and logging."""
        session_range = range_high - range_low
        rng = bar.high - bar.low

        # Pre-breakout bars (last 5 before current)
        pre_bars = self._bars[-6:-1] if len(self._bars) >= 6 else self._bars[:-1]
        pre_closes = [b.close for b in pre_bars] if pre_bars else [bar.close]

        # Trend detection
        ema_f = self.ema(self.ema_fast)
        ema_s = self.ema(self.ema_slow)
        ema_spread = (ema_f - ema_s) / atr if atr > 0 else 0

        # Volatility context
        atr_7 = self._calc_atr_n(7)
        atr_ratio = atr_7 / atr if atr > 0 else 1.0

        # Range touches (how many bars touched range boundary)
        lookback_bars = self._bars[-20:] if len(self._bars) >= 20 else self._bars
        high_touches = sum(
            1 for b in lookback_bars
            if abs(b.high - range_high) < atr * 0.1
        )
        low_touches = sum(
            1 for b in lookback_bars
            if abs(b.low - range_low) < atr * 0.1
        )

        features = {
            # Range
            "asian_range_atr_ratio": session_range / atr if atr > 0 else 0,
            "range_position": (bar.close - range_low) / session_range if session_range > 0 else 0.5,

            # Breakout candle
            "breakout_body_ratio": candle.body_ratio,
            "breakout_upper_wick": candle.upper_wick_ratio,
            "breakout_lower_wick": candle.lower_wick_ratio,
            "breakout_range_vs_atr": rng / atr if atr > 0 else 0,

            # Candle scores
            "pin_bar_score": candle.pin_bar,
            "momentum_score": candle.momentum,
            "rejection_score": candle.rejection,
            "engulfing_score": candle.engulfing,
            "doji_score": candle.doji,

            # Context
            "ema_spread": ema_spread,
            "rsi": self.rsi(self.rsi_period),
            "atr_ratio_7_14": atr_ratio,

            # Range interaction
            "high_touches": high_touches,
            "low_touches": low_touches,

            # Time
            "hour": bar.time.hour,
            "day_of_week": bar.time.weekday(),
            "hour_sin": math.sin(2 * math.pi * bar.time.hour / 24),
            "hour_cos": math.cos(2 * math.pi * bar.time.hour / 24),

            # Signal type encoding
            "is_sweep": 1 if "sweep" in signal_type else 0,
            "is_breakout": 1 if "breakout" in signal_type else 0,
            "is_buy": 1 if "buy" in signal_type else 0,
            "is_london": 1 if session == "london" else 0,
        }

        return features

    def _calc_atr_n(self, n: int) -> float:
        """ATR with custom period."""
        if len(self._bars) < n + 1:
            return self.atr(14)
        trs = []
        for i in range(1, min(n + 1, len(self._bars))):
            b = self._bars[-i]
            prev = self._bars[-(i + 1)]
            tr = max(b.high - b.low, abs(b.high - prev.close), abs(b.low - prev.close))
            trs.append(tr)
        return sum(trs) / len(trs) if trs else 0

    # ── Position Sizing ───────────────────────────────────────────────

    def _calc_lot(self, confidence: float) -> float:
        """Dynamic lot based on ML confidence."""
        if not self.ml_enabled:
            return self.lot

        if confidence >= self.ml_full_size_threshold:
            return self.lot
        elif confidence >= self.ml_min_confidence:
            return round(self.lot * 0.5, 2) or 0.01
        return self.lot

    # ── Trade Registration & Management ───────────────────────────────

    def _register_trade(self, trade, bar: Bar, confidence: float,
                        session: str, entry_type: str):
        """Register trade for management tracking."""
        self._trades_today += 1
        if session == "london":
            self._london_trades += 1
        else:
            self._ny_trades += 1

        self._trade_meta[trade.id] = {
            "entry_price": bar.close,
            "entry_bar_idx": len(self._bars) - 1,
            "tp": trade.tp,
            "sl_original": trade.sl,
            "be_set": False,
            "trailing": False,
            "confidence": confidence,
            "session": session,
            "entry_type": entry_type,
        }

    def _manage_trades(self, bar: Bar):
        """Manage open trades: breakeven, trailing, max hold."""
        for trade in list(self.open_trades):
            meta = self._trade_meta.get(trade.id)
            if meta is None:
                continue

            entry = meta["entry_price"]
            tp = meta["tp"]
            bars_held = (len(self._bars) - 1) - meta["entry_bar_idx"]

            # Max hold time
            if bars_held >= self.max_hold_bars:
                self.close(trade)
                continue

            atr = self.atr(14)

            if trade.type == OrderType.BUY:
                self._manage_buy(trade, meta, bar, entry, tp, atr)
            else:
                self._manage_sell(trade, meta, bar, entry, tp, atr)

    def _manage_buy(self, trade, meta: dict, bar: Bar,
                    entry: float, tp: float, atr: float):
        """Manage BUY trade."""
        tp_distance = tp - entry
        if tp_distance <= 0:
            return

        current_profit_distance = bar.high - entry

        # Breakeven
        if not meta["be_set"] and self.breakeven_at > 0:
            be_level = entry + tp_distance * self.breakeven_at
            if bar.high >= be_level and trade.sl < entry:
                trade.sl = entry + atr * 0.02  # Tiny buffer above entry
                meta["be_set"] = True

        # Trailing stop
        if meta["be_set"] and self.trail_at > 0:
            trail_trigger = entry + tp_distance * self.trail_at
            if bar.high >= trail_trigger:
                trail_sl = bar.high - atr * self.trail_step_atr
                if trail_sl > trade.sl:
                    trade.sl = trail_sl
                    meta["trailing"] = True

    def _manage_sell(self, trade, meta: dict, bar: Bar,
                     entry: float, tp: float, atr: float):
        """Manage SELL trade."""
        tp_distance = entry - tp
        if tp_distance <= 0:
            return

        current_profit_distance = entry - bar.low

        # Breakeven
        if not meta["be_set"] and self.breakeven_at > 0:
            be_level = entry - tp_distance * self.breakeven_at
            if bar.low <= be_level and trade.sl > entry:
                trade.sl = entry - atr * 0.02
                meta["be_set"] = True

        # Trailing stop
        if meta["be_set"] and self.trail_at > 0:
            trail_trigger = entry - tp_distance * self.trail_at
            if bar.low <= trail_trigger:
                trail_sl = bar.low + atr * self.trail_step_atr
                if trail_sl < trade.sl:
                    trade.sl = trail_sl
                    meta["trailing"] = True

    # ── Daily Management ──────────────────────────────────────────────

    def _new_day(self, day: str):
        """Reset daily state."""
        self._today = day
        self._asian_high = 0.0
        self._asian_low = float("inf")
        self._london_high = 0.0
        self._london_low = float("inf")
        self._trades_today = 0
        self._london_trades = 0
        self._ny_trades = 0
        self._daily_pnl = 0.0
        self._daily_stopped = False

    def _can_trade(self, session: str) -> bool:
        """Check if we can open another trade."""
        if self._daily_stopped:
            return False
        if self._trades_today >= self.max_trades_per_day:
            return False
        if len(self.open_trades) >= 2:
            return False

        if session == "london" and self._london_trades >= self.max_trades_per_session:
            return False
        if session == "ny" and self._ny_trades >= self.max_trades_per_session:
            return False

        return True

    def on_trade_close(self, trade):
        """Track daily P&L for loss limit."""
        self._daily_pnl += trade.profit
        self._trade_meta.pop(trade.id, None)

        # Check daily loss limit
        if self.max_daily_loss_pct > 0:
            loss_limit = self.account_balance * self.max_daily_loss_pct / 100
            if self._daily_pnl < -loss_limit:
                self._daily_stopped = True
                # Close remaining
                for t in list(self.open_trades):
                    self.close(t)

    def on_finish(self):
        """Store trade features for ML training."""
        pass
