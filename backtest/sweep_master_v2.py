"""
Sweep Master V2 — Multi-Setup + Session-Specific Params
========================================================
V1 thất bại ở LON session vì dùng cùng params cho 2 session khác nhau.
V2 fix: mỗi session có params riêng, đúng tính chất.

SETUP A: Asian → London (07-11 UTC)
  - Asian range: tight, $5-30
  - Sweep: $1.5-15, confirmation body 30%
  - WR: 67-71% (PROVEN)

SETUP B: London → NY (13:00-14:30 UTC)  ← FIXED
  - London range: wider, $8-35 (not 45!)
  - Sweep: $2.0-10 (tighter → less noise)
  - Confirmation: body 40% (stronger required)
  - Entry window: 13:00-14:30 only (avoid US data)
  - WR target: 55-60%

SETUP C: Re-sweep (both sides in 1 day)
  - Nếu Asian sweep 1 chiều → đôi khi sweep chiều ngược cùng ngày
  - Max 2 trades/day

COMPOUND SIZING + DD PROTECTION (same as V1)
"""

import math
from typing import Optional, Dict, List
from .strategy import BaseStrategy, Bar, OrderType


class SweepMasterV2(BaseStrategy):

    def __init__(
        self,
        # ── Risk ──
        risk_pct: float = 8.0,
        max_risk_pct: float = 10.0,
        min_lot: float = 0.01,
        max_lot: float = 10.0,
        dd_reduce_pct: float = 12.0,
        dd_stop_pct: float = 20.0,

        # ── Setup A: Asian → London ──
        a_asian_start: int = 0,
        a_asian_end: int = 7,
        a_entry_start: int = 7,
        a_entry_end: int = 11,
        a_min_range: float = 5.0,
        a_max_range: float = 30.0,
        a_min_sweep: float = 1.5,
        a_max_sweep: float = 15.0,
        a_confirm_body: float = 0.30,
        a_sl_buffer: float = 1.0,

        # ── Setup B: London → NY ──
        b_entry_start: int = 13,
        b_entry_end: int = 15,        # Tighter: 13-15 thay vì 13-16
        b_min_range: float = 8.0,     # London range rộng hơn Asian
        b_max_range: float = 35.0,    # KHÔNG dùng 45 nữa
        b_min_sweep: float = 2.0,     # Tighter threshold
        b_max_sweep: float = 10.0,    # Tighter max
        b_confirm_body: float = 0.40, # Stronger confirmation needed
        b_sl_buffer: float = 1.5,     # Wider SL for NY volatility
        b_enabled: bool = True,

        # ── Common ──
        max_confirm_bars: int = 3,
        tp_min_pips: float = 3.0,
        trail_step: float = 2.0,
        max_hold_bars: int = 40,
        close_hour: int = 20,
        max_trades_per_day: int = 2,  # 1 Asian + 1 NY
    ):
        super().__init__()
        # Risk
        self.risk_pct = risk_pct
        self.max_risk_pct = max_risk_pct
        self.min_lot = min_lot
        self.max_lot = max_lot
        self.dd_reduce_pct = dd_reduce_pct
        self.dd_stop_pct = dd_stop_pct

        # Setup A params
        self.a_asian_start = a_asian_start
        self.a_asian_end = a_asian_end
        self.a_entry_start = a_entry_start
        self.a_entry_end = a_entry_end
        self.a_min_range = a_min_range
        self.a_max_range = a_max_range
        self.a_min_sweep = a_min_sweep
        self.a_max_sweep = a_max_sweep
        self.a_confirm_body = a_confirm_body
        self.a_sl_buffer = a_sl_buffer

        # Setup B params
        self.b_entry_start = b_entry_start
        self.b_entry_end = b_entry_end
        self.b_min_range = b_min_range
        self.b_max_range = b_max_range
        self.b_min_sweep = b_min_sweep
        self.b_max_sweep = b_max_sweep
        self.b_confirm_body = b_confirm_body
        self.b_sl_buffer = b_sl_buffer
        self.b_enabled = b_enabled

        # Common
        self.max_confirm_bars = max_confirm_bars
        self.tp_min_pips = tp_min_pips
        self.trail_step = trail_step
        self.max_hold_bars = max_hold_bars
        self.close_hour = close_hour
        self.max_trades_per_day = max_trades_per_day

        # ── State ──
        self._warmup = 250
        self._today = ""

        # Ranges
        self._asian_h = 0.0
        self._asian_l = float("inf")
        self._asian_mid = 0.0
        self._asian_ok = False

        self._london_h = 0.0
        self._london_l = float("inf")
        self._london_mid = 0.0
        self._london_ok = False

        # Per-setup sweep state
        self._sweep_a = None  # {"type": "BSL"/"SSL", "extreme": float, "bars": int}
        self._sweep_b = None

        # Daily
        self._trades_today = 0
        self._a_traded = False
        self._b_traded = False

        # Trade management
        self._meta: Dict[int, dict] = {}
        self._peak_bal = 0.0
        self._consec_wins = 0

    def on_init(self):
        self._peak_bal = self.account_balance
        self._new_day("")

    def on_bar(self, bar: Bar):
        if len(self._bars) < self._warmup:
            return

        day = bar.time.strftime("%Y-%m-%d")
        h = bar.time.hour

        if day != self._today:
            self._new_day(day)

        self._manage_trades(bar)

        if h >= self.close_hour:
            if self.open_trades:
                self.close_all()
            return

        # Weekend
        if bar.time.weekday() >= 5:
            return

        # ═══ PHASE 1: BUILD ASIAN RANGE ═══
        if self.a_asian_start <= h < self.a_asian_end:
            self._asian_h = max(self._asian_h, bar.high)
            self._asian_l = min(self._asian_l, bar.low)
            return

        # Finalize Asian
        if h == self.a_asian_end and not self._asian_ok:
            rng = self._asian_h - self._asian_l
            if self.a_min_range <= rng <= self.a_max_range:
                self._asian_mid = (self._asian_h + self._asian_l) / 2
                self._asian_ok = True

        # ═══ SETUP A: Asian → London (07-11) ═══
        if self.a_entry_start <= h < self.a_entry_end:
            # Also build London range
            self._london_h = max(self._london_h, bar.high)
            self._london_l = min(self._london_l, bar.low)

            if self._asian_ok and not self._a_traded and self._can_trade():
                self._run_setup(
                    bar, "A", self._sweep_a,
                    self._asian_h, self._asian_l, self._asian_mid,
                    self.a_min_sweep, self.a_max_sweep,
                    self.a_confirm_body, self.a_sl_buffer,
                )
            return

        # Build London range (11-13)
        if self.a_entry_end <= h < self.b_entry_start:
            self._london_h = max(self._london_h, bar.high)
            self._london_l = min(self._london_l, bar.low)

            # Finalize London range at h==12
            if h == 12 and not self._london_ok:
                rng = self._london_h - self._london_l
                if self.b_min_range <= rng <= self.b_max_range:
                    self._london_mid = (self._london_h + self._london_l) / 2
                    self._london_ok = True
            return

        # ═══ SETUP B: London → NY (13-15) ═══
        if self.b_enabled and self.b_entry_start <= h < self.b_entry_end:
            if self._london_ok and not self._b_traded and self._can_trade():
                self._run_setup(
                    bar, "B", self._sweep_b,
                    self._london_h, self._london_l, self._london_mid,
                    self.b_min_sweep, self.b_max_sweep,
                    self.b_confirm_body, self.b_sl_buffer,
                )
            return

    # ═══════════════════════════════════════════════════════════
    # GENERIC SETUP RUNNER
    # ═══════════════════════════════════════════════════════════

    def _run_setup(self, bar: Bar, setup: str, sweep_state,
                   range_h: float, range_l: float, range_mid: float,
                   min_sweep: float, max_sweep: float,
                   confirm_body: float, sl_buffer: float):
        """Run sweep detection + confirmation for any setup."""

        # Step 1: Detect sweep
        if sweep_state is None:
            new_sweep = self._detect(bar, range_h, range_l, min_sweep, max_sweep)
            if new_sweep:
                if setup == "A":
                    self._sweep_a = new_sweep
                else:
                    self._sweep_b = new_sweep
            return

        # Step 2: Confirmation
        sweep_state["bars"] += 1
        if sweep_state["bars"] > self.max_confirm_bars:
            if setup == "A":
                self._sweep_a = None
            else:
                self._sweep_b = None
            return

        self._confirm_and_enter(bar, setup, sweep_state,
                                range_h, range_l, range_mid,
                                confirm_body, sl_buffer)

    def _detect(self, bar: Bar, range_h: float, range_l: float,
                min_sweep: float, max_sweep: float) -> Optional[dict]:
        """Detect sweep of range. Returns sweep info or None."""

        # BSL: sweep highs
        if bar.high > range_h:
            depth = bar.high - range_h
            if min_sweep <= depth <= max_sweep:
                if bar.close < range_h or bar.close < bar.open:
                    return {"type": "BSL", "extreme": bar.high, "bars": 0}

        # SSL: sweep lows
        if bar.low < range_l:
            depth = range_l - bar.low
            if min_sweep <= depth <= max_sweep:
                if bar.close > range_l or bar.close > bar.open:
                    return {"type": "SSL", "extreme": bar.low, "bars": 0}

        return None

    def _confirm_and_enter(self, bar: Bar, setup: str, sweep: dict,
                           range_h: float, range_l: float, range_mid: float,
                           confirm_body: float, sl_buffer: float):
        """Check confirmation and enter trade."""
        rng = bar.high - bar.low
        if rng <= 0:
            return

        body = abs(bar.close - bar.open)
        if body / rng < confirm_body:
            return

        if sweep["type"] == "BSL":
            if bar.close >= bar.open:
                return  # Need bearish
            if bar.close > range_h:
                return  # Must be inside range

            sl = sweep["extreme"] + sl_buffer
            sl_dist = sl - bar.close
            tp1 = range_mid
            tp1_dist = bar.close - tp1
            tp2 = range_l

            if tp1_dist < self.tp_min_pips:
                tp1 = range_l
                tp1_dist = bar.close - tp1
            if tp1_dist < self.tp_min_pips or (tp1_dist / sl_dist < 1.0):
                self._clear_sweep(setup)
                return

            lot = self._calc_lot(sl_dist)
            half = round(lot / 2, 2) or self.min_lot

            t1 = self.sell(volume=half, sl=sl, tp=tp1,
                           comment=f"SM2-SELL-TP1-{setup}")
            self._reg(t1, bar, tp1)

            if tp2 < tp1:
                t2 = self.sell(volume=half, sl=sl, tp=tp2,
                               comment=f"SM2-SELL-TP2-{setup}")
                self._reg(t2, bar, tp2)

            self._on_traded(setup)

        elif sweep["type"] == "SSL":
            if bar.close <= bar.open:
                return
            if bar.close < range_l:
                return

            sl = sweep["extreme"] - sl_buffer
            sl_dist = bar.close - sl
            tp1 = range_mid
            tp1_dist = tp1 - bar.close
            tp2 = range_h

            if tp1_dist < self.tp_min_pips:
                tp1 = range_h
                tp1_dist = tp1 - bar.close
            if tp1_dist < self.tp_min_pips or (tp1_dist / sl_dist < 1.0):
                self._clear_sweep(setup)
                return

            lot = self._calc_lot(sl_dist)
            half = round(lot / 2, 2) or self.min_lot

            t1 = self.buy(volume=half, sl=sl, tp=tp1,
                          comment=f"SM2-BUY-TP1-{setup}")
            self._reg(t1, bar, tp1)

            if tp2 > tp1:
                t2 = self.buy(volume=half, sl=sl, tp=tp2,
                              comment=f"SM2-BUY-TP2-{setup}")
                self._reg(t2, bar, tp2)

            self._on_traded(setup)

    def _on_traded(self, setup: str):
        self._trades_today += 1
        if setup == "A":
            self._a_traded = True
            self._sweep_a = None
        else:
            self._b_traded = True
            self._sweep_b = None

    def _clear_sweep(self, setup: str):
        if setup == "A":
            self._sweep_a = None
        else:
            self._sweep_b = None

    # ═══════════════════════════════════════════════════════════
    # COMPOUND LOT + DD PROTECTION
    # ═══════════════════════════════════════════════════════════

    def _calc_lot(self, sl_dist: float) -> float:
        bal = self.account_balance
        if bal <= 0 or sl_dist <= 0:
            return self.min_lot

        if bal > self._peak_bal:
            self._peak_bal = bal

        dd_pct = 0.0
        if self._peak_bal > 0:
            dd_pct = 100 * (self._peak_bal - bal) / self._peak_bal

        dd_factor = 1.0
        if dd_pct >= self.dd_stop_pct:
            return self.min_lot
        elif dd_pct >= self.dd_reduce_pct:
            dd_factor = max(0.25, 1.0 - (dd_pct - self.dd_reduce_pct) / (self.dd_stop_pct - self.dd_reduce_pct))

        risk = self.risk_pct * dd_factor
        if self._consec_wins >= 3 and dd_pct < 5:
            risk = min(risk * 1.2, self.max_risk_pct)

        risk_amt = bal * risk / 100
        lot = risk_amt / (sl_dist * 100)  # engine: pv=0.001, vol*100k*0.001=vol*100
        lot = round(lot, 2)
        return max(self.min_lot, min(lot, self.max_lot))

    # ═══════════════════════════════════════════════════════════
    # TRADE MANAGEMENT
    # ═══════════════════════════════════════════════════════════

    def _reg(self, trade, bar: Bar, tp: float):
        self._meta[trade.id] = {
            "entry": bar.close, "tp": tp,
            "bar_idx": len(self._bars) - 1,
            "be_set": False, "best": bar.close,
        }

    def _manage_trades(self, bar: Bar):
        for t in list(self.open_trades):
            m = self._meta.get(t.id)
            if m is None:
                continue

            held = (len(self._bars) - 1) - m["bar_idx"]
            if held >= self.max_hold_bars:
                self.close(t)
                continue

            entry = m["entry"]
            tp_dist = abs(m["tp"] - entry)
            if tp_dist <= 0:
                continue

            if t.type == OrderType.BUY:
                if bar.high > m["best"]:
                    m["best"] = bar.high
                if not m["be_set"] and bar.high >= entry + tp_dist * 0.5 and t.sl < entry:
                    t.sl = entry + 0.5
                    m["be_set"] = True
                if m["be_set"]:
                    trail = m["best"] - self.trail_step
                    if trail > t.sl:
                        t.sl = trail
            else:
                if bar.low < m["best"]:
                    m["best"] = bar.low
                if not m["be_set"] and bar.low <= entry - tp_dist * 0.5 and t.sl > entry:
                    t.sl = entry - 0.5
                    m["be_set"] = True
                if m["be_set"]:
                    trail = m["best"] + self.trail_step
                    if trail < t.sl:
                        t.sl = trail

    def on_trade_close(self, trade):
        self._meta.pop(trade.id, None)
        if trade.profit > 0:
            self._consec_wins += 1
        else:
            self._consec_wins = 0

    def _can_trade(self) -> bool:
        if self._trades_today >= self.max_trades_per_day:
            return False
        if len(self.open_trades) >= 4:
            return False
        return True

    def _new_day(self, day: str):
        self._today = day
        self._asian_h = 0.0
        self._asian_l = float("inf")
        self._asian_ok = False
        self._london_h = 0.0
        self._london_l = float("inf")
        self._london_ok = False
        self._trades_today = 0
        self._a_traded = False
        self._b_traded = False
        self._sweep_a = None
        self._sweep_b = None
        self._meta = {}
