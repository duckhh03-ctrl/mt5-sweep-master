"""
SMC v4 Auto Trading Bot — XAUUSD H1 + Claude AI Brain
═══════════════════════════════════════════════════════════════════
Flow:
  1. SMC rules scan signal (pre-filter kỹ thuật)
  2. Claude AI review: phân tích context + lịch sử → TAKE / SKIP
  3. Đặt lệnh nếu Claude xác nhận
  4. Log kết quả → Claude học từ lệnh thắng/thua

Backtest baseline (H1, 2 năm):
  ✅ Win Rate  : 73.5%   ✅ Profit Factor: 3.33
  ✅ Return    : +9.68%  ✅ Max DD: 1.69%

Chạy:
  python smc_bot.py --dry-run          # test, không đặt lệnh
  python smc_bot.py --once             # 1 lần (cron)
  python smc_bot.py                    # live mode
  python smc_bot.py --no-claude        # chỉ dùng SMC rules (không gọi Claude)
  python smc_bot.py --weekly-review    # Claude phân tích hiệu suất tuần
"""
import os, sys, time, json, logging, argparse
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE))

# ── Logging ──────────────────────────────────────────────────────────────────

LOG_FILE = BASE / "smc_bot.log"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-5s  %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("smc_bot")


# ── Config ────────────────────────────────────────────────────────────────────

SYMBOL    = "XAUUSD"
TIMEFRAME = "H1"
BARS_LOAD = 600       # 600 H1 bars (~25 ngày)

# Lấy API key từ env var (không hardcode trong code)
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL      = "claude-opus-4-5"   # Model mạnh nhất cho trading decisions

# Số lệnh lịch sử gửi cho Claude làm context
CLAUDE_HISTORY_CONTEXT = 20

# Best params từ grid search (H1, 2 năm, WR=73.5%, PF=3.33)
SMC_PARAMS = dict(
    swing_strength        = 5,
    ms_lookback           = 100,
    liq_lookback          = 25,
    liq_tolerance         = 0.025,
    liq_min_touches       = 2,
    lot                   = 0.1,
    tp_atr                = 0.8,
    sl_atr                = 1.2,
    atr_regime_factor     = 0.7,
    min_atr_factor        = 0.3,
    displacement_factor   = 0.15,
    candle_min_strength   = 0.55,
    fvg_lookback          = 5,
    expiry_bars           = 5,
    trend_strict          = True,
    session_start_utc     = 0,
    session_end_utc       = 22,
    body_strength         = 0.45,
    min_sweep_atr         = 0.35,
    cooldown              = 5,
    min_opt_confirmations = 1,
)


# ── Claude AI Brain ──────────────────────────────────────────────────────────

class ClaudeBrain:
    """
    Claude AI làm 2 việc:
    1. review_signal()  — quyết định TAKE/SKIP từng lệnh
    2. weekly_review()  — phân tích lịch sử, gợi ý tối ưu
    """

    def __init__(self, api_key: str, model: str = CLAUDE_MODEL):
        self.model   = model
        self.enabled = bool(api_key)
        if not self.enabled:
            log.warning("⚠  ANTHROPIC_API_KEY chưa set — Claude disabled, dùng SMC rules only")
            return
        try:
            import anthropic
            self._client = anthropic.Anthropic(api_key=api_key)
            log.info(f"🤖 Claude AI enabled  model={model}")
        except ImportError:
            log.warning("⚠  anthropic chưa cài: pip install anthropic")
            self.enabled = False

    def review_signal(self, signal: dict, bars, trade_history: list) -> dict:
        """
        Gửi signal + context cho Claude. Trả về:
        {
          "decision": "TAKE" | "SKIP",
          "confidence": 0-100,
          "reason": "...",
          "adjusted_sl": float | None,   # Claude có thể đề xuất chỉnh SL
          "adjusted_tp": float | None,   # Claude có thể đề xuất chỉnh TP
        }
        """
        if not self.enabled:
            return {"decision": "TAKE", "confidence": 70,
                    "reason": "Claude disabled — SMC rules only", "adjusted_sl": None, "adjusted_tp": None}

        prompt = self._build_signal_prompt(signal, bars, trade_history)

        try:
            msg = self._client.messages.create(
                model   = self.model,
                max_tokens = 512,
                system  = self._system_prompt(),
                messages = [{"role": "user", "content": prompt}],
            )
            raw = msg.content[0].text.strip()
            return self._parse_signal_response(raw, signal)

        except Exception as e:
            log.error(f"Claude API error: {e}")
            # Fallback: cho phép trade nếu API lỗi
            return {"decision": "TAKE", "confidence": 60,
                    "reason": f"API error fallback: {e}", "adjusted_sl": None, "adjusted_tp": None}

    def weekly_review(self, trade_history: list) -> str:
        """Claude phân tích hiệu suất + gợi ý cải thiện."""
        if not self.enabled or not trade_history:
            return "Claude disabled hoặc không có lịch sử."

        wins  = [t for t in trade_history if t.get("outcome") == "WIN"]
        losses= [t for t in trade_history if t.get("outcome") == "LOSS"]

        prompt = f"""Phân tích hiệu suất trading bot SMC v4 dưới đây và đưa ra khuyến nghị cụ thể.

THỐNG KÊ TỔNG QUAN:
- Tổng lệnh: {len(trade_history)}
- Thắng: {len(wins)} ({100*len(wins)/max(len(trade_history),1):.1f}%)
- Thua: {len(losses)}
- P&L tổng: ${sum(t.get('pnl',0) for t in trade_history):.2f}

LỆNH GẦN NHẤT (20 lệnh):
{self._format_history(trade_history[-20:])}

Hãy phân tích:
1. Pattern nào đang thắng nhiều nhất? (session, direction, ATR level)
2. Pattern nào đang thua? (điểm chung của các lệnh thua)
3. Gợi ý điều chỉnh params cụ thể (session hours, body_strength, min_sweep_atr)
4. Điểm rủi ro cần chú ý

Trả lời bằng tiếng Việt, cụ thể và actionable."""

        try:
            msg = self._client.messages.create(
                model      = self.model,
                max_tokens = 1024,
                messages   = [{"role": "user", "content": prompt}],
            )
            return msg.content[0].text.strip()
        except Exception as e:
            return f"Weekly review error: {e}"

    # ── Internal helpers ────────────────────────────────────────────

    def _system_prompt(self) -> str:
        return """Bạn là AI trading analyst chuyên về SMC (Smart Money Concept) cho XAUUSD.

Nhiệm vụ: Đánh giá từng tín hiệu giao dịch và quyết định TAKE hoặc SKIP.

Tiêu chí đánh giá:
- Chất lượng liquidity sweep (depth, clean reversal)
- Alignment với market structure (HH/HL hoặc LH/LL)
- Session timing (London 07-12h, NY 13-20h UTC tốt nhất)
- ATR regime (thị trường đang active hay flat)
- Pattern từ lịch sử: điều kiện tương tự đã thắng hay thua?
- Risk/Reward có hợp lý không

Luôn trả lời đúng format JSON được yêu cầu. Ngắn gọn, không giải thích dài."""

    def _build_signal_prompt(self, signal: dict, bars, history: list) -> str:
        # Context thị trường: 10 bar gần nhất
        bar_summary = ""
        for i, b in enumerate(bars[-10:]):
            direction = "▲" if b.close >= b.open else "▼"
            bar_summary += f"  [{i:2d}] {b.time.strftime('%m-%d %H:%M')} {direction} O={b.open:.2f} H={b.high:.2f} L={b.low:.2f} C={b.close:.2f}\n"

        # ATR estimate từ bars
        ranges = [b.high - b.low for b in bars[-14:]]
        atr_est = sum(ranges) / len(ranges) if ranges else 0

        # Lịch sử gần nhất
        recent = history[-CLAUDE_HISTORY_CONTEXT:] if history else []
        win_rate = 0
        if recent:
            wins = sum(1 for t in recent if t.get("outcome") == "WIN")
            win_rate = 100 * wins / len(recent)

        history_summary = self._format_history(recent[-10:])

        entry_time = bars[-1].time if bars else datetime.now()
        hour_utc   = entry_time.hour

        session = "London" if 7 <= hour_utc < 12 else \
                  "NY"     if 12 <= hour_utc < 21 else "Asia/Off"

        return f"""SIGNAL MỚI CẦN ĐÁNH GIÁ:

📊 MARKET CONTEXT:
  Symbol    : XAUUSD H1
  Time (UTC): {entry_time.strftime('%Y-%m-%d %H:%M')} [{session} session]
  ATR(14)   : ${atr_est:.2f}
  Direction : {signal['type']}

📈 10 BARS GẦN NHẤT:
{bar_summary}

🎯 TÍN HIỆU SMC:
  Type      : {signal['type']}
  Entry     : ${signal['entry']:.2f}
  Stop Loss : ${signal['sl']:.2f}  (distance: ${abs(signal['entry']-signal['sl']):.2f})
  Take Profit: ${signal['tp']:.2f}  (distance: ${abs(signal['tp']-signal['entry']):.2f})
  R:R       : {abs(signal['tp']-signal['entry'])/max(abs(signal['entry']-signal['sl']),0.01):.2f}
  Comment   : {signal.get('comment', '')}

📋 LỊCH SỬ {len(recent)} LỆNH GẦN NHẤT (WR={win_rate:.0f}%):
{history_summary}

Đánh giá tín hiệu này và trả về JSON:
{{
  "decision": "TAKE" hoặc "SKIP",
  "confidence": <0-100>,
  "reason": "<lý do ngắn gọn 1-2 câu>",
  "adjusted_sl": <số hoặc null>,
  "adjusted_tp": <số hoặc null>
}}"""

    def _format_history(self, trades: list) -> str:
        if not trades:
            return "  (chưa có lịch sử)\n"
        lines = []
        for t in trades:
            outcome = t.get("outcome", "OPEN")
            icon    = "✅" if outcome == "WIN" else ("❌" if outcome == "LOSS" else "⏳")
            pnl_str = f"${t.get('pnl', 0):+.2f}" if outcome != "OPEN" else "open"
            lines.append(
                f"  {icon} {t.get('signal_bar','?')[:16]}  "
                f"{t.get('type','?'):4s}  "
                f"entry={t.get('entry',0):.1f}  "
                f"pnl={pnl_str:8s}  "
                f"{t.get('claude_reason','')[:40]}"
            )
        return "\n".join(lines) + "\n"

    def _parse_signal_response(self, raw: str, signal: dict) -> dict:
        """Parse JSON response từ Claude."""
        try:
            # Tìm JSON block trong response
            start = raw.find("{")
            end   = raw.rfind("}") + 1
            if start >= 0 and end > start:
                data = json.loads(raw[start:end])
                return {
                    "decision":    str(data.get("decision", "TAKE")).upper(),
                    "confidence":  int(data.get("confidence", 70)),
                    "reason":      str(data.get("reason", "")),
                    "adjusted_sl": data.get("adjusted_sl"),
                    "adjusted_tp": data.get("adjusted_tp"),
                }
        except Exception as e:
            log.warning(f"Parse Claude response failed: {e}\nRaw: {raw[:200]}")

        # Fallback nếu không parse được
        decision = "TAKE" if "TAKE" in raw.upper() else "SKIP"
        return {"decision": decision, "confidence": 60,
                "reason": raw[:100], "adjusted_sl": None, "adjusted_tp": None}


# ── SMC Signal Scanner ────────────────────────────────────────────────────────

class SMCSignalScanner:
    """Chạy SMCv4Strategy trên live bars để detect signals."""

    def __init__(self, params: dict):
        self.params = params
        self._last_signal_bar: str = ""

    def scan(self, bars):
        from backtest import BacktestEngine
        from backtest.smc_v4_strategy import SMCv4Strategy

        engine = BacktestEngine(
            initial_balance=100_000,
            commission_per_lot=7.0,
            point_value=0.001,
        )
        strat  = SMCv4Strategy(**self.params)
        result = engine.run(strat, bars)

        if not result.trades:
            return None

        last_trade = result.trades[-1]
        last_bar   = bars[-1]

        if last_trade.open_time != last_bar.time:
            return None

        bar_key = last_bar.time.isoformat()
        if bar_key == self._last_signal_bar:
            return None

        self._last_signal_bar = bar_key
        return {
            "type":       last_trade.type.name,
            "entry":      last_trade.open_price,
            "sl":         last_trade.stop_loss,
            "tp":         last_trade.take_profit,
            "lot":        last_trade.volume,
            "comment":    last_trade.comment or "smc-v4",
            "signal_bar": bar_key,
        }


# ── MT5 Connector ────────────────────────────────────────────────────────────

class MT5Connector:

    def __init__(self):
        self._connected = False

    def connect(self) -> bool:
        try:
            import MetaTrader5 as mt5
            self._mt5 = mt5
            if not mt5.initialize():
                log.error(f"MT5 init failed: {mt5.last_error()}")
                return False
            info = mt5.account_info()
            if info is None:
                log.error("Cannot get account info")
                return False
            self._connected = True
            log.info(f"MT5 connected  account={info.login}  broker={info.company}  "
                     f"balance={info.balance:.2f} {info.currency}")
            return True
        except ImportError:
            log.error("MetaTrader5 chưa cài: pip install MetaTrader5")
            return False

    def disconnect(self):
        if self._connected:
            self._mt5.shutdown()
            self._connected = False

    def get_bars(self, symbol: str, timeframe: str, count: int):
        from backtest.strategy import Bar
        tf_map = {"M1":1,"M5":5,"M15":15,"M30":30,"H1":16385,"H4":16388,"D1":16408}
        mt5 = self._mt5
        tf  = tf_map.get(timeframe.upper(), 16385)
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None or len(rates) == 0:
            log.error(f"No data for {symbol}/{timeframe}: {mt5.last_error()}")
            return []
        bars = []
        for i, r in enumerate(rates):
            bars.append(Bar(
                time   = datetime.fromtimestamp(r["time"]),
                open   = float(r["open"]),
                high   = float(r["high"]),
                low    = float(r["low"]),
                close  = float(r["close"]),
                volume = int(r["tick_volume"]),
                index  = i,
            ))
        return bars

    def place_order(self, symbol: str, signal: dict, dry_run: bool = False) -> dict:
        mt5    = self._mt5
        action = mt5.ORDER_TYPE_BUY if signal["type"] == "BUY" else mt5.ORDER_TYPE_SELL
        tick   = mt5.symbol_info_tick(symbol)
        if tick is None:
            return {"success": False, "error": "No tick data"}
        price = tick.ask if signal["type"] == "BUY" else tick.bid

        request = {
            "action":       mt5.TRADE_ACTION_DEAL,
            "symbol":       symbol,
            "volume":       signal["lot"],
            "type":         action,
            "price":        price,
            "sl":           signal["sl"],
            "tp":           signal["tp"],
            "deviation":    20,
            "magic":        20240101,
            "comment":      signal["comment"],
            "type_time":    mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }

        if dry_run:
            log.info(f"[DRY-RUN] Would place {signal['type']} @ {price:.2f}  "
                     f"SL={signal['sl']:.2f}  TP={signal['tp']:.2f}")
            return {"success": True, "dry_run": True, "price": price}

        result = mt5.order_send(request)
        if result.retcode == mt5.TRADE_RETCODE_DONE:
            log.info(f"✅ ORDER PLACED  {signal['type']}  ticket={result.order}  "
                     f"price={result.price:.2f}  SL={signal['sl']:.2f}  TP={signal['tp']:.2f}")
            return {"success": True, "ticket": result.order, "price": result.price}
        else:
            log.error(f"Order failed  retcode={result.retcode}  {result.comment}")
            return {"success": False, "retcode": result.retcode}

    def check_expiry(self, symbol: str, expiry_bars: int = 5,
                     magic: int = 20240101, dry_run: bool = False):
        mt5 = self._mt5
        positions = mt5.positions_get(symbol=symbol)
        if positions is None:
            return
        now_utc      = datetime.now(timezone.utc)
        bar_duration = timedelta(hours=1)
        for pos in positions:
            if pos.magic != magic:
                continue
            open_time  = datetime.fromtimestamp(pos.time, tz=timezone.utc)
            bars_open  = int((now_utc - open_time) / bar_duration)
            if bars_open < expiry_bars:
                continue
            if pos.profit >= 0:
                continue
            log.info(f"⏱  Expiry close  ticket={pos.ticket}  bars={bars_open}  pnl={pos.profit:.2f}")
            if dry_run:
                continue
            close_type  = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
            tick        = mt5.symbol_info_tick(symbol)
            close_price = tick.bid if pos.type == 0 else tick.ask
            req = {
                "action": mt5.TRADE_ACTION_DEAL, "symbol": symbol,
                "volume": pos.volume, "type": close_type,
                "position": pos.ticket, "price": close_price,
                "deviation": 20, "magic": magic,
                "comment": "smc-v4-expiry",
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": mt5.ORDER_FILLING_IOC,
            }
            r = mt5.order_send(req)
            if r.retcode == mt5.TRADE_RETCODE_DONE:
                log.info(f"  ✅ Closed ticket={pos.ticket}  price={r.price:.2f}")


# ── Trade Memory (học từ lịch sử) ────────────────────────────────────────────

class TradeMemory:
    """
    Lưu mỗi lệnh với đầy đủ context để Claude học.
    File: backtest_results/trade_memory.json
    """

    def __init__(self, path: Path):
        self.path = path
        self.data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            with open(self.path) as f:
                return json.load(f)
        return {"trades": [], "stats": {"total": 0, "wins": 0, "losses": 0, "total_pnl": 0.0}}

    def _save(self):
        self.path.parent.mkdir(exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(self.data, f, indent=2, default=str)

    def log_entry(self, signal: dict, claude_decision: dict, ticket: int = 0) -> str:
        """Lưu lệnh mới vừa mở. Trả về trade_id."""
        trade_id = f"{signal['signal_bar']}_{signal['type']}"
        entry = {
            "id":             trade_id,
            "ticket":         ticket,
            "type":           signal["type"],
            "entry":          signal["entry"],
            "sl":             signal["sl"],
            "tp":             signal["tp"],
            "lot":            signal["lot"],
            "signal_bar":     signal["signal_bar"],
            "opened_at":      datetime.now().isoformat(),
            "outcome":        "OPEN",
            "pnl":            0.0,
            "close_price":    None,
            "closed_at":      None,
            "claude_decision": claude_decision.get("decision"),
            "claude_conf":     claude_decision.get("confidence"),
            "claude_reason":   claude_decision.get("reason", ""),
        }
        self.data["trades"].append(entry)
        self.data["stats"]["total"] += 1
        self._save()
        log.info(f"📝 Trade logged  id={trade_id}  claude={claude_decision['decision']}({claude_decision['confidence']}%)")
        return trade_id

    def update_outcome(self, ticket: int, outcome: str, pnl: float, close_price: float):
        """Cập nhật kết quả sau khi lệnh đóng."""
        for t in self.data["trades"]:
            if t.get("ticket") == ticket and t.get("outcome") == "OPEN":
                t["outcome"]    = outcome
                t["pnl"]        = round(pnl, 2)
                t["close_price"]= close_price
                t["closed_at"]  = datetime.now().isoformat()
                if outcome == "WIN":
                    self.data["stats"]["wins"] += 1
                elif outcome == "LOSS":
                    self.data["stats"]["losses"] += 1
                self.data["stats"]["total_pnl"] = round(
                    self.data["stats"]["total_pnl"] + pnl, 2)
                self._save()
                log.info(f"📊 Outcome updated  ticket={ticket}  {outcome}  pnl=${pnl:+.2f}")
                return

    def get_history(self) -> list:
        return self.data["trades"]

    def print_stats(self):
        s = self.data["stats"]
        trades = self.data["trades"]
        closed = [t for t in trades if t["outcome"] != "OPEN"]
        wr = 100 * s["wins"] / max(len(closed), 1)
        log.info("─" * 60)
        log.info(f"  📊 Bot Stats  total={s['total']}  "
                 f"wins={s['wins']}  losses={s['losses']}  "
                 f"WR={wr:.1f}%  PnL=${s['total_pnl']:+.2f}")
        # Recent 5
        recent = trades[-5:] if len(trades) >= 5 else trades
        for t in recent:
            icon = "✅" if t["outcome"]=="WIN" else ("❌" if t["outcome"]=="LOSS" else "⏳")
            log.info(f"    {icon} {t.get('signal_bar','?')[:16]}  "
                     f"{t['type']:4s}  entry={t['entry']:.1f}  "
                     f"pnl=${t['pnl']:+.2f}  "
                     f"claude={t.get('claude_decision','?')}({t.get('claude_conf','?')}%)")


# ── Main Loop ─────────────────────────────────────────────────────────────────

def run_once(scanner: SMCSignalScanner, mt5c: MT5Connector,
             memory: TradeMemory, claude: ClaudeBrain,
             bars, dry_run: bool, use_claude: bool) -> bool:

    log.info("─" * 60)
    log.info(f"  Scanning {SYMBOL} {TIMEFRAME}  {datetime.now().strftime('%Y-%m-%d %H:%M')}")

    if not bars:
        log.warning("No bars loaded")
        return False
    log.info(f"  Loaded {len(bars)} bars  [{bars[0].time} → {bars[-1].time}]")

    # Check expiry
    mt5c.check_expiry(SYMBOL, expiry_bars=SMC_PARAMS["expiry_bars"], dry_run=dry_run)

    # SMC scan
    signal = scanner.scan(bars)
    if signal is None:
        log.info("  No SMC signal on current bar")
        return False

    log.info(f"  🔍 SMC Signal: {signal['type']}  "
             f"entry≈{signal['entry']:.2f}  SL={signal['sl']:.2f}  TP={signal['tp']:.2f}")

    # ── Claude AI review ──────────────────────────────────────────
    if use_claude:
        log.info("  🤖 Asking Claude...")
        history  = memory.get_history()
        decision = claude.review_signal(signal, bars, history)

        log.info(f"  🤖 Claude: {decision['decision']} "
                 f"(confidence={decision['confidence']}%)  "
                 f"→ {decision['reason']}")

        if decision["decision"] == "SKIP":
            log.info("  ⛔ Signal SKIPPED by Claude")
            return False

        # Claude có thể điều chỉnh SL/TP
        if decision.get("adjusted_sl"):
            signal["sl"] = decision["adjusted_sl"]
            log.info(f"  🤖 Claude adjusted SL → {signal['sl']:.2f}")
        if decision.get("adjusted_tp"):
            signal["tp"] = decision["adjusted_tp"]
            log.info(f"  🤖 Claude adjusted TP → {signal['tp']:.2f}")
    else:
        decision = {"decision": "TAKE", "confidence": 70,
                    "reason": "Claude disabled", "adjusted_sl": None, "adjusted_tp": None}

    # ── Đặt lệnh ─────────────────────────────────────────────────
    result = mt5c.place_order(SYMBOL, signal, dry_run=dry_run)
    ticket = result.get("ticket", 0)

    # Lưu vào memory
    memory.log_entry(signal, decision, ticket=ticket)
    return result.get("success", False)


def main():
    parser = argparse.ArgumentParser(description="SMC v4 + Claude AI Trading Bot")
    parser.add_argument("--dry-run",       action="store_true", help="Không đặt lệnh thực")
    parser.add_argument("--once",          action="store_true", help="Chạy 1 lần rồi thoát")
    parser.add_argument("--no-claude",     action="store_true", help="Tắt Claude, dùng SMC rules only")
    parser.add_argument("--weekly-review", action="store_true", help="Claude review hiệu suất tuần")
    parser.add_argument("--interval",      type=int, default=3600, help="Interval (giây)")
    args = parser.parse_args()

    use_claude = not args.no_claude

    log.info("=" * 60)
    log.info("  SMC v4 + Claude AI Trading Bot  —  XAUUSD H1")
    log.info("=" * 60)
    log.info(f"  Mode   : {'DRY-RUN' if args.dry_run else '🔴 LIVE TRADING'}")
    log.info(f"  Claude : {'✅ ENABLED' if use_claude else '⛔ DISABLED'}")
    log.info(f"  Symbol : {SYMBOL}  TF: {TIMEFRAME}")
    log.info("=" * 60)

    if not args.dry_run and not args.weekly_review:
        log.warning("⚠  LIVE MODE — 10s để hủy (Ctrl+C)...")
        try:
            time.sleep(10)
        except KeyboardInterrupt:
            log.info("Cancelled. Dùng --dry-run để test trước.")
            return

    # Init components
    memory  = TradeMemory(BASE / "backtest_results" / "trade_memory.json")
    claude  = ClaudeBrain(ANTHROPIC_API_KEY) if use_claude else ClaudeBrain("")
    mt5c    = MT5Connector()
    scanner = SMCSignalScanner(SMC_PARAMS)

    # ── Weekly review mode ────────────────────────────────────────
    if args.weekly_review:
        log.info("📊 Claude Weekly Review...")
        review = claude.weekly_review(memory.get_history())
        print("\n" + "=" * 60)
        print("  CLAUDE WEEKLY REVIEW")
        print("=" * 60)
        print(review)
        print("=" * 60)
        return

    # Connect MT5
    if not mt5c.connect():
        log.error("Cannot connect to MT5. Hãy mở MetaTrader5 trước.")
        sys.exit(1)

    try:
        if args.once:
            bars = mt5c.get_bars(SYMBOL, TIMEFRAME, BARS_LOAD)
            run_once(scanner, mt5c, memory, claude, bars, args.dry_run, use_claude)
            memory.print_stats()
            return

        # Loop chính
        log.info(f"  Bot loop started  interval={args.interval}s")
        while True:
            try:
                bars = mt5c.get_bars(SYMBOL, TIMEFRAME, BARS_LOAD)
                run_once(scanner, mt5c, memory, claude, bars, args.dry_run, use_claude)
            except Exception as e:
                log.error(f"Scan error: {e}", exc_info=True)

            # Smart wait đến H1 bar tiếp theo
            if args.interval == 3600:
                now      = datetime.now()
                next_bar = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
                wait_sec = (next_bar - now).total_seconds() + 5
                log.info(f"  ⏰ Next scan at {next_bar.strftime('%H:%M')} ({wait_sec:.0f}s)")
                time.sleep(wait_sec)
            else:
                time.sleep(args.interval)

    except KeyboardInterrupt:
        log.info("\nBot stopped.")
    finally:
        mt5c.disconnect()
        memory.print_stats()


if __name__ == "__main__":
    main()
