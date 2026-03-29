"""
Session Breakout Bot — XAUUSD Live Trading + AI Learning
═════════════════════════════════════════════════════════
Bot giao dịch live XAUUSD trên MT5 với AI learning loop.

ARCHITECTURE:
  Sweep Master Strategy (proven WR 57-71%)
  + AI Brain (Claude filter + learn from wins/losses)
  + Compound position sizing (risk % of balance)
  + DD protection circuit breaker
  + Telegram notifications

AI LEARNING CYCLE:
  Signal detected → AI filter (TAKE/SKIP) → Execute
  → Trade closes → Record win/loss → Daily review
  → Weekly evolution → AI becomes better over time

Chạy:
  python session_breakout_bot.py                    # Live mode
  python session_breakout_bot.py --dry-run          # Test không đặt lệnh
  python session_breakout_bot.py --once             # 1 lần rồi thoát (cron)
  python session_breakout_bot.py --no-ai            # Không dùng AI
  python session_breakout_bot.py --daily-review     # Trigger daily review
  python session_breakout_bot.py --weekly-review    # Trigger weekly evolution
"""

import os
import sys
import time
import json
import math
import logging
import argparse
from pathlib import Path
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, asdict
from typing import Optional, List, Dict

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE))

# ── Logging ──────────────────────────────────────────────────────────────
LOG_FILE = BASE / "session_breakout_bot.log"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-5s  %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("session_bot")


# ── Config ───────────────────────────────────────────────────────────────
SYMBOL = "XAUUSD"
TIMEFRAME = "M15"
BARS_LOAD = 500  # ~5 days of M15
BOT_MAGIC = 20260328

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = "claude-sonnet-4-6"  # Sonnet for speed in live trading

# Session hours (UTC)
ASIAN_START = 0
ASIAN_END = 7
LONDON_ENTRY_START = 7
LONDON_ENTRY_END = 10
NY_ENTRY_START = 13
NY_ENTRY_END = 16
CLOSE_ALL_HOUR = 20

# Risk
BASE_RISK_PCT = 1.5     # Risk per trade %
MAX_RISK_PCT = 3.0       # Max risk when ML confidence high
MAX_DAILY_LOSS_PCT = 3.0
MAX_TRADES_PER_DAY = 3

# ML model path
ML_MODEL_PATH = BASE / "backtest_results" / "session_breakout_xgb.joblib"

# Trade history file
HISTORY_FILE = BASE / "data" / "session_breakout_history.json"


# ── Data structures ─────────────────────────────────────────────────────

@dataclass
class LiveBar:
    """Bar from MT5."""
    time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int

    @property
    def range(self) -> float:
        return self.high - self.low

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open


@dataclass
class TradeRecord:
    """Record of a completed trade."""
    id: int
    type: str
    entry: float
    sl: float
    tp: float
    close_price: float
    pnl: float
    outcome: str  # WIN / LOSS
    session: str
    entry_type: str  # sweep / breakout
    confidence: float
    signal_bar: str
    claude_decision: str
    claude_reason: str
    open_time: str
    close_time: str


# ── MT5 Interface ───────────────────────────────────────────────────────

class MT5Interface:
    """Wrapper for MT5 operations."""

    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.connected = False

        if dry_run:
            log.info("DRY RUN mode — không đặt lệnh thật")
            return

        try:
            import MetaTrader5 as mt5
            self.mt5 = mt5
            if not mt5.initialize():
                log.error(f"MT5 init failed: {mt5.last_error()}")
                return
            info = mt5.account_info()
            if info:
                log.info(f"MT5 connected: #{info.login} balance=${info.balance:.2f}")
                self.connected = True
            else:
                log.error("MT5 account info failed")
        except ImportError:
            log.error("MetaTrader5 chưa cài. Chạy: pip install MetaTrader5")

    def get_bars(self, symbol: str, timeframe: str, count: int) -> List[LiveBar]:
        """Get OHLCV bars from MT5."""
        if self.dry_run:
            return []

        tf_map = {
            "M1": self.mt5.TIMEFRAME_M1, "M5": self.mt5.TIMEFRAME_M5,
            "M15": self.mt5.TIMEFRAME_M15, "H1": self.mt5.TIMEFRAME_H1,
            "H4": self.mt5.TIMEFRAME_H4, "D1": self.mt5.TIMEFRAME_D1,
        }
        tf = tf_map.get(timeframe, self.mt5.TIMEFRAME_H1)

        rates = self.mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None:
            log.error(f"Failed to get bars: {self.mt5.last_error()}")
            return []

        return [
            LiveBar(
                time=datetime.fromtimestamp(r["time"], tz=timezone.utc),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=int(r["tick_volume"]),
            )
            for r in rates
        ]

    def get_balance(self) -> float:
        if self.dry_run:
            return 10_000.0
        info = self.mt5.account_info()
        return info.balance if info else 0.0

    def get_open_positions(self, symbol: str, magic: int) -> list:
        """Get open positions for this bot."""
        if self.dry_run:
            return []
        positions = self.mt5.positions_get(symbol=symbol)
        if positions is None:
            return []
        return [p for p in positions if p.magic == magic]

    def place_order(self, symbol: str, order_type: str, volume: float,
                    sl: float, tp: float, comment: str) -> Optional[int]:
        """Place market order. Returns ticket or None."""
        if self.dry_run:
            log.info(f"  [DRY] {order_type} {volume} {symbol} SL={sl:.2f} TP={tp:.2f}")
            return 999999

        tick = self.mt5.symbol_info_tick(symbol)
        if tick is None:
            log.error(f"No tick data for {symbol}")
            return None

        if order_type == "BUY":
            price = tick.ask
            mt5_type = self.mt5.ORDER_TYPE_BUY
        else:
            price = tick.bid
            mt5_type = self.mt5.ORDER_TYPE_SELL

        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": volume,
            "type": mt5_type,
            "price": price,
            "sl": sl,
            "tp": tp,
            "magic": BOT_MAGIC,
            "comment": comment,
            "type_filling": self.mt5.ORDER_FILLING_IOC,
        }

        result = self.mt5.order_send(request)
        if result is None or result.retcode != self.mt5.TRADE_RETCODE_DONE:
            log.error(f"Order failed: {result}")
            return None

        log.info(f"  Order OK: ticket={result.order} {order_type} {volume} @ {price:.2f}")
        return result.order

    def modify_sl(self, ticket: int, new_sl: float, symbol: str) -> bool:
        """Modify SL of an open position."""
        if self.dry_run:
            return True

        position = None
        positions = self.mt5.positions_get(ticket=ticket)
        if positions and len(positions) > 0:
            position = positions[0]
        else:
            return False

        request = {
            "action": self.mt5.TRADE_ACTION_SLTP,
            "position": ticket,
            "symbol": symbol,
            "sl": new_sl,
            "tp": position.tp,
        }

        result = self.mt5.order_send(request)
        return result is not None and result.retcode == self.mt5.TRADE_RETCODE_DONE

    def close_position(self, ticket: int, symbol: str) -> bool:
        """Close a position."""
        if self.dry_run:
            return True

        position = None
        positions = self.mt5.positions_get(ticket=ticket)
        if positions and len(positions) > 0:
            position = positions[0]
        else:
            return False

        tick = self.mt5.symbol_info_tick(symbol)
        if tick is None:
            return False

        if position.type == 0:  # BUY
            price = tick.bid
            close_type = self.mt5.ORDER_TYPE_SELL
        else:
            price = tick.ask
            close_type = self.mt5.ORDER_TYPE_BUY

        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "position": ticket,
            "symbol": symbol,
            "volume": position.volume,
            "type": close_type,
            "price": price,
            "magic": BOT_MAGIC,
            "comment": "BOT_CLOSE",
            "type_filling": self.mt5.ORDER_FILLING_IOC,
        }

        result = self.mt5.order_send(request)
        return result is not None and result.retcode == self.mt5.TRADE_RETCODE_DONE


# ── Claude Brain (simplified for session breakout) ──────────────────────

class SessionClaudeBrain:
    """Claude AI reviews breakout/sweep signals."""

    def __init__(self, api_key: str, model: str = CLAUDE_MODEL):
        self.enabled = bool(api_key)
        if not self.enabled:
            log.warning("Claude disabled — no API key")
            return
        try:
            import anthropic
            self._client = anthropic.Anthropic(api_key=api_key)
            self.model = model
            log.info(f"Claude AI enabled: {model}")
        except ImportError:
            log.warning("anthropic package not installed")
            self.enabled = False

    def review(self, signal: dict, bars: List[LiveBar],
               history: list) -> dict:
        """Review a signal. Returns {decision, confidence, reason}."""
        if not self.enabled:
            return {"decision": "TAKE", "confidence": 75, "reason": "Claude disabled"}

        bar_text = "\n".join(
            f"  {'▲' if b.is_bullish else '▼'} {b.time:%H:%M} "
            f"O={b.open:.2f} H={b.high:.2f} L={b.low:.2f} C={b.close:.2f}"
            for b in bars[-10:]
        )

        wins = sum(1 for t in history[-20:] if t.get("outcome") == "WIN")
        total = len(history[-20:])
        wr = f"{100*wins/total:.0f}%" if total else "N/A"

        prompt = f"""Đánh giá tín hiệu XAUUSD Session Breakout:

SIGNAL: {signal['type']} | Session: {signal['session']} | Entry type: {signal['entry_type']}
Entry: ${signal['entry']:.2f} | SL: ${signal['sl']:.2f} | TP: ${signal['tp']:.2f}
R:R: {signal.get('rr', 0):.1f} | ML Confidence: {signal.get('ml_confidence', 0):.0%}
Range: ${signal.get('range_high',0):.2f} - ${signal.get('range_low',0):.2f}

10 BARS GẦN NHẤT:
{bar_text}

LỊCH SỬ: {total} lệnh, WR={wr}

Trả lời JSON: {{"decision":"TAKE/SKIP","confidence":0-100,"reason":"..."}}"""

        try:
            msg = self._client.messages.create(
                model=self.model,
                max_tokens=256,
                system="Bạn là XAU trader chuyên session breakout. Đánh giá signal ngắn gọn. JSON only.",
                messages=[{"role": "user", "content": prompt}],
            )
            raw = msg.content[0].text.strip()
            start = raw.find("{")
            end = raw.rfind("}") + 1
            if start >= 0 and end > start:
                data = json.loads(raw[start:end])
                return {
                    "decision": str(data.get("decision", "TAKE")).upper(),
                    "confidence": int(data.get("confidence", 70)),
                    "reason": str(data.get("reason", "")),
                }
        except Exception as e:
            log.error(f"Claude error: {e}")

        return {"decision": "TAKE", "confidence": 60, "reason": "Claude fallback"}


# ── Main Bot ────────────────────────────────────────────────────────────

class SessionBreakoutBot:
    """Live trading bot for XAUUSD Session Breakout."""

    def __init__(self, dry_run: bool = False, use_ai: bool = True):
        self.mt5 = MT5Interface(dry_run=dry_run)
        self.dry_run = dry_run

        # AI Brain with learning
        self.ai = None
        if use_ai:
            try:
                from ai_learning import AIBrain
                self.ai = AIBrain(api_key=ANTHROPIC_API_KEY, model=CLAUDE_MODEL)
                if self.ai.enabled:
                    log.info(f"AI Brain enabled with learning. Memory: {self.ai.memory.data['trade_count']} trades learned")
                    rules = self.ai.memory.get_rules()
                    log.info(f"  Learned rules: blacklist_hours={rules['hour_blacklist']}, bias={rules['bias']}, risk_mult={rules['risk_multiplier']}")
            except Exception as e:
                log.warning(f"AI Brain init failed: {e}")
                self.ai = None

        # State
        self._today: str = ""
        self._asian_high: float = 0.0
        self._asian_low: float = float("inf")
        self._london_high: float = 0.0
        self._london_low: float = float("inf")
        self._trades_today: int = 0
        self._daily_pnl: float = 0.0
        self._daily_stopped: bool = False
        self._last_bar_time: Optional[datetime] = None

        # History
        self._history: list = self._load_history()

    def run_once(self):
        """Check current bar and trade if signal found."""
        # MT5 reconnection
        if not self.dry_run and not self.mt5.connected:
            log.warning("MT5 disconnected — attempting reconnect...")
            self.mt5 = MT5Interface(dry_run=self.dry_run)
            if not self.mt5.connected:
                log.error("MT5 reconnect failed")
                return

        bars = self.mt5.get_bars(SYMBOL, TIMEFRAME, BARS_LOAD)
        if not bars:
            log.warning("No bar data")
            return

        bar = bars[-1]
        now_utc = bar.time if bar.time.tzinfo else bar.time.replace(tzinfo=timezone.utc)
        h = now_utc.hour
        day = now_utc.strftime("%Y-%m-%d")

        # Weekend check
        if now_utc.weekday() >= 5:  # Saturday=5, Sunday=6
            return

        # Skip if same bar
        if self._last_bar_time and bar.time <= self._last_bar_time:
            return
        self._last_bar_time = bar.time

        log.info(f"━━━ {bar.time:%Y-%m-%d %H:%M} UTC | "
                 f"O={bar.open:.2f} H={bar.high:.2f} L={bar.low:.2f} C={bar.close:.2f}")

        # New day
        if day != self._today:
            self._new_day(day)

        if self._daily_stopped:
            log.info("  Daily loss limit reached — skipping")
            return

        # Close all before end of day
        if h >= CLOSE_ALL_HOUR:
            self._close_all_positions()
            return

        # ATR
        atr = self._calc_atr(bars, 14)
        if atr <= 0:
            return

        # Session logic
        if ASIAN_START <= h < ASIAN_END:
            self._asian_high = max(self._asian_high, bar.high)
            self._asian_low = min(self._asian_low, bar.low)
            log.info(f"  Asian range: {self._asian_low:.2f} — {self._asian_high:.2f}")
            return

        if LONDON_ENTRY_START <= h < LONDON_ENTRY_END:
            self._london_high = max(self._london_high, bar.high)
            self._london_low = min(self._london_low, bar.low)

            if self._can_trade():
                self._check_signal(bar, bars, self._asian_high, self._asian_low,
                                   atr, "london")
            return

        if LONDON_ENTRY_END <= h < NY_ENTRY_START:
            self._london_high = max(self._london_high, bar.high)
            self._london_low = min(self._london_low, bar.low)
            return

        if NY_ENTRY_START <= h < NY_ENTRY_END:
            if self._can_trade():
                self._check_signal(bar, bars, self._london_high, self._london_low,
                                   atr, "ny")
            return

    def run_loop(self, interval_sec: int = 60):
        """Run continuously, checking every interval."""
        log.info(f"\n{'='*60}")
        log.info(f"  SESSION BREAKOUT BOT — XAUUSD")
        log.info(f"  Mode: {'DRY RUN' if self.dry_run else 'LIVE'}")
        log.info(f"  AI Brain: {'ON' if self.ai and self.ai.enabled else 'OFF'}")
        log.info(f"  Risk: {BASE_RISK_PCT}% base, {MAX_RISK_PCT}% max")
        log.info(f"  Max trades/day: {MAX_TRADES_PER_DAY}")
        log.info(f"{'='*60}\n")

        while True:
            try:
                self.run_once()
                self._manage_open_positions()
            except KeyboardInterrupt:
                log.info("\nBot stopped by user")
                break
            except Exception as e:
                log.error(f"Error: {e}", exc_info=True)

            time.sleep(interval_sec)

    # ── Signal Detection ─────────────────────────────────────────────

    def _check_signal(self, bar: LiveBar, bars: List[LiveBar],
                      range_high: float, range_low: float,
                      atr: float, session: str):
        """Check for breakout or sweep signal."""
        if range_high <= 0 or range_low >= float("inf") or range_high <= range_low:
            return

        session_range = range_high - range_low
        if session_range < atr * 0.4 or session_range > atr * 2.5:
            return

        rng = bar.range
        if rng <= 0:
            return

        body_ratio = bar.body / rng
        upper_wick = bar.high - max(bar.close, bar.open)
        lower_wick = min(bar.close, bar.open) - bar.low

        sweep_threshold = atr * 0.25

        # ── SWEEP SELL ──
        if (bar.high > range_high + sweep_threshold
                and bar.close < range_high
                and upper_wick / rng >= 0.50):

            sl = bar.high + atr * 0.15
            sl_dist = sl - bar.close
            tp = bar.close - sl_dist * 2.0
            tp = max(tp, bar.close - atr * 3.5)

            self._execute_signal(
                bar, bars, "SELL", sl, tp, range_high, range_low,
                atr, session, "sweep"
            )
            return

        # ── SWEEP BUY ──
        if (bar.low < range_low - sweep_threshold
                and bar.close > range_low
                and lower_wick / rng >= 0.50):

            sl = bar.low - atr * 0.15
            sl_dist = bar.close - sl
            tp = bar.close + sl_dist * 2.0
            tp = min(tp, bar.close + atr * 3.5)

            self._execute_signal(
                bar, bars, "BUY", sl, tp, range_high, range_low,
                atr, session, "sweep"
            )
            return

        # ── BREAKOUT SELL ──
        if bar.close < range_low and body_ratio >= 0.55:
            from backtest.gold_candle import GoldCandleAnalyzer
            if GoldCandleAnalyzer.is_momentum_breakout(bar, atr):
                sl = range_high + atr * 0.15
                sl_dist = sl - bar.close
                if sl_dist > atr * 2.0:
                    sl = bar.close + atr * 2.0
                    sl_dist = atr * 2.0
                tp = bar.close - sl_dist * 2.0

                self._execute_signal(
                    bar, bars, "SELL", sl, tp, range_high, range_low,
                    atr, session, "breakout"
                )
                return

        # ── BREAKOUT BUY ──
        if bar.close > range_high and body_ratio >= 0.55:
            from backtest.gold_candle import GoldCandleAnalyzer
            if GoldCandleAnalyzer.is_momentum_breakout(bar, atr):
                sl = range_low - atr * 0.15
                sl_dist = bar.close - sl
                if sl_dist > atr * 2.0:
                    sl = bar.close - atr * 2.0
                    sl_dist = atr * 2.0
                tp = bar.close + sl_dist * 2.0

                self._execute_signal(
                    bar, bars, "BUY", sl, tp, range_high, range_low,
                    atr, session, "breakout"
                )
                return

    def _execute_signal(self, bar: LiveBar, bars: List[LiveBar],
                        order_type: str, sl: float, tp: float,
                        range_high: float, range_low: float,
                        atr: float, session: str, entry_type: str):
        """Execute a detected signal with ML + Claude filters."""

        rr = abs(tp - bar.close) / abs(bar.close - sl) if abs(bar.close - sl) > 0 else 0

        signal = {
            "type": order_type,
            "entry": bar.close,
            "sl": sl,
            "tp": tp,
            "rr": rr,
            "session": session,
            "entry_type": entry_type,
            "range_high": range_high,
            "range_low": range_low,
        }

        log.info(f"  SIGNAL: {order_type} {entry_type} ({session}) "
                 f"SL={sl:.2f} TP={tp:.2f} R:R={rr:.1f}")

        # AI Brain filter (with learning memory)
        ai_decision = "TAKE"
        ai_confidence = 70
        ai_reason = ""

        if self.ai and self.ai.enabled:
            # Build context
            bar_text = "\n".join(
                f"  {'▲' if b.is_bullish else '▼'} {b.time:%H:%M} "
                f"O={b.open:.2f} H={b.high:.2f} L={b.low:.2f} C={b.close:.2f}"
                for b in bars[-10:]
            )

            signal["hour"] = bar.time.hour
            signal["sweep_depth"] = signal.get("sweep_depth", 0)

            review = self.ai.filter_signal(signal, f"10 BARS:\n{bar_text}")
            ai_decision = review.get("decision", "TAKE")
            ai_confidence = review.get("confidence", 70)
            ai_reason = review.get("reason", "")

            # Apply AI-adjusted SL/TP
            if review.get("sl") and isinstance(review["sl"], (int, float)):
                sl = review["sl"]
                signal["sl"] = sl
            if review.get("tp") and isinstance(review["tp"], (int, float)):
                tp = review["tp"]
                signal["tp"] = tp

            log.info(f"  AI: {ai_decision} ({ai_confidence}%) — {ai_reason}")

            if ai_decision == "SKIP":
                log.info(f"  SKIP — AI says no")
                return

        signal["ai_decision"] = ai_decision
        signal["ai_confidence"] = ai_confidence
        signal["ai_reason"] = ai_reason

        # Calculate lot size
        balance = self.mt5.get_balance()
        sl_distance = abs(bar.close - sl)
        lot = self._calc_lot(balance, sl_distance, ai_confidence)

        # Execute
        comment = f"SB-{entry_type[:3].upper()}-{session[:3].upper()}"
        ticket = self.mt5.place_order(SYMBOL, order_type, lot, sl, tp, comment)

        if ticket:
            self._trades_today += 1
            log.info(f"  EXECUTED: #{ticket} {order_type} {lot} lot")

            # Record
            record = {
                "ticket": ticket,
                "type": order_type,
                "entry": bar.close,
                "sl": sl,
                "tp": tp,
                "lot": lot,
                "session": session,
                "entry_type": entry_type,
                "ai_confidence": ai_confidence,
                "ai_decision": ai_decision,
                "ai_reason": ai_reason,
                "signal_bar": bar.time.isoformat(),
                "outcome": "OPEN",
                "pnl": 0,
            }
            self._history.append(record)
            self._save_history()

            self._send_telegram(
                f"{'🟢' if order_type == 'BUY' else '🔴'} {order_type} XAUUSD\n"
                f"Entry: ${bar.close:.2f}\n"
                f"SL: ${sl:.2f} | TP: ${tp:.2f}\n"
                f"R:R: {rr:.1f} | AI: {ai_confidence}%\n"
                f"Session: {session} | Type: {entry_type}"
            )

    # ── Position Management ──────────────────────────────────────────

    def _manage_open_positions(self):
        """Check and manage open positions (breakeven, trailing)."""
        positions = self.mt5.get_open_positions(SYMBOL, BOT_MAGIC)
        for pos in positions:
            # Find matching history record
            record = next(
                (r for r in self._history
                 if r.get("ticket") == pos.ticket and r.get("outcome") == "OPEN"),
                None
            )
            if record is None:
                continue

            entry = record["entry"]
            tp = record["tp"]

            if pos.type == 0:  # BUY
                tp_dist = tp - entry
                if tp_dist <= 0:
                    continue
                profit_dist = pos.price_current - entry

                # Breakeven at 50%
                if profit_dist >= tp_dist * 0.5 and pos.sl < entry:
                    if self.mt5.modify_sl(pos.ticket, entry + 0.50, SYMBOL):
                        log.info(f"  BE set: #{pos.ticket}")

            else:  # SELL
                tp_dist = entry - tp
                if tp_dist <= 0:
                    continue
                profit_dist = entry - pos.price_current

                # Breakeven at 50%
                if profit_dist >= tp_dist * 0.5 and pos.sl > entry:
                    if self.mt5.modify_sl(pos.ticket, entry - 0.50, SYMBOL):
                        log.info(f"  BE set: #{pos.ticket}")

    def _close_all_positions(self):
        """Close all open positions."""
        positions = self.mt5.get_open_positions(SYMBOL, BOT_MAGIC)
        for pos in positions:
            if self.mt5.close_position(pos.ticket, SYMBOL):
                log.info(f"  Closed: #{pos.ticket}")
                self._update_history(pos.ticket, pos.profit)

    # ── Helpers ──────────────────────────────────────────────────────

    def _new_day(self, day: str):
        self._today = day
        self._asian_high = 0.0
        self._asian_low = float("inf")
        self._london_high = 0.0
        self._london_low = float("inf")
        self._trades_today = 0
        self._daily_pnl = 0.0
        self._daily_stopped = False
        log.info(f"  New day: {day}")

    def _can_trade(self) -> bool:
        if self._daily_stopped:
            return False
        if self._trades_today >= MAX_TRADES_PER_DAY:
            return False
        positions = self.mt5.get_open_positions(SYMBOL, BOT_MAGIC)
        if len(positions) >= 2:
            return False
        return True

    def _calc_atr(self, bars: List[LiveBar], period: int) -> float:
        if len(bars) < period + 1:
            return 0.0
        trs = []
        for i in range(-1, -(period + 1), -1):
            b = bars[i]
            prev = bars[i - 1]
            tr = max(b.high - b.low, abs(b.high - prev.close), abs(b.low - prev.close))
            trs.append(tr)
        return sum(trs) / len(trs)

    def _calc_lot(self, balance: float, sl_distance: float,
                  confidence: float) -> float:
        """Calculate lot size based on risk, confidence, and AI-learned multiplier."""
        if sl_distance <= 0:
            return 0.01

        risk_pct = BASE_RISK_PCT
        if confidence >= 80:
            risk_pct = MAX_RISK_PCT
        elif confidence >= 60:
            risk_pct = BASE_RISK_PCT
        else:
            risk_pct = BASE_RISK_PCT * 0.5

        # Apply AI-learned risk multiplier
        if self.ai and self.ai.memory:
            risk_mult = self.ai.memory.get_rules().get("risk_multiplier", 1.0)
            risk_pct *= risk_mult

        risk_amount = balance * risk_pct / 100
        lot = risk_amount / (sl_distance * 100)
        lot = round(max(0.01, min(lot, 5.0)), 2)
        return lot

    def _build_ml_features(self, bar: LiveBar, bars: List[LiveBar],
                           range_high: float, range_low: float,
                           atr: float, session: str, entry_type: str,
                           order_type: str) -> dict:
        """Build feature dict for ML prediction."""
        rng = bar.range
        body = bar.body
        session_range = range_high - range_low

        # EMA approximation
        closes = [b.close for b in bars[-50:]]
        ema_21 = sum(closes[-21:]) / 21 if len(closes) >= 21 else bar.close
        ema_50 = sum(closes[-50:]) / 50 if len(closes) >= 50 else bar.close

        return {
            "asian_range_atr_ratio": session_range / atr if atr > 0 else 0,
            "range_position": (bar.close - range_low) / session_range if session_range > 0 else 0.5,
            "breakout_body_ratio": body / rng if rng > 0 else 0,
            "breakout_upper_wick": (bar.high - max(bar.close, bar.open)) / rng if rng > 0 else 0,
            "breakout_lower_wick": (min(bar.close, bar.open) - bar.low) / rng if rng > 0 else 0,
            "breakout_range_vs_atr": rng / atr if atr > 0 else 0,
            "pin_bar_score": 0,  # Simplified for live
            "momentum_score": body / rng if rng > 0 else 0,
            "rejection_score": 0,
            "engulfing_score": 0,
            "doji_score": 0,
            "ema_spread": (ema_21 - ema_50) / atr if atr > 0 else 0,
            "rsi": 50,  # Simplified
            "atr_ratio_7_14": 1.0,
            "high_touches": 0,
            "low_touches": 0,
            "hour": bar.time.hour,
            "day_of_week": bar.time.weekday(),
            "hour_sin": math.sin(2 * math.pi * bar.time.hour / 24),
            "hour_cos": math.cos(2 * math.pi * bar.time.hour / 24),
            "is_sweep": 1 if entry_type == "sweep" else 0,
            "is_breakout": 1 if entry_type == "breakout" else 0,
            "is_buy": 1 if order_type == "BUY" else 0,
            "is_london": 1 if session == "london" else 0,
        }

    def _update_history(self, ticket: int, pnl: float):
        """Update trade history with outcome + AI learning."""
        for record in self._history:
            if record.get("ticket") == ticket and record.get("outcome") == "OPEN":
                record["outcome"] = "WIN" if pnl > 0 else "LOSS"
                record["pnl"] = pnl
                record["close_time"] = datetime.now(timezone.utc).isoformat()

                # Record in AI learning system
                if self.ai:
                    self.ai.trade_log.add(record)
                    self.ai.memory.record_trade(record)
                    log.info(f"  AI learned: {'WIN' if pnl > 0 else 'LOSS'} ${pnl:+.2f}")
                break
        self._save_history()

    def _load_history(self) -> list:
        if HISTORY_FILE.exists():
            with open(HISTORY_FILE) as f:
                return json.load(f)
        return []

    def _save_history(self):
        os.makedirs(HISTORY_FILE.parent, exist_ok=True)
        with open(HISTORY_FILE, "w") as f:
            json.dump(self._history, f, indent=2, default=str)

    def _send_telegram(self, message: str):
        """Send Telegram notification (if configured)."""
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
        if not bot_token or not chat_id:
            return
        try:
            import requests
            requests.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={"chat_id": chat_id, "text": message},
                timeout=10,
            )
        except Exception:
            pass


# ── Entry point ──────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Session Breakout Bot — XAUUSD + AI Learning")
    parser.add_argument("--dry-run", action="store_true", help="Test mode")
    parser.add_argument("--once", action="store_true", help="Run once and exit")
    parser.add_argument("--no-ai", action="store_true", help="Disable AI brain")
    parser.add_argument("--interval", type=int, default=60, help="Check interval (sec)")
    parser.add_argument("--daily-review", action="store_true", help="Run daily review")
    parser.add_argument("--weekly-review", action="store_true", help="Run weekly evolution")
    parser.add_argument("--show-memory", action="store_true", help="Show AI memory")

    args = parser.parse_args()

    bot = SessionBreakoutBot(
        dry_run=args.dry_run,
        use_ai=not args.no_ai,
    )

    if args.show_memory and bot.ai:
        print(bot.ai.memory.get_context_summary())
        return

    if args.daily_review and bot.ai:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        log.info(f"Running daily review for {today}...")
        result = bot.ai.daily_review(today)
        log.info(f"Daily review result: {json.dumps(result, indent=2, ensure_ascii=False)}")
        return

    if args.weekly_review and bot.ai:
        log.info("Running weekly evolution...")
        result = bot.ai.weekly_evolution()
        log.info(f"Weekly evolution result: {json.dumps(result, indent=2, ensure_ascii=False)}")
        return

    if args.once:
        bot.run_once()
    else:
        bot.run_loop(interval_sec=args.interval)


if __name__ == "__main__":
    main()
