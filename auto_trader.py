"""
SMC v4 + Claude AI Full Auto Trader — XAUUSD H1
═══════════════════════════════════════════════════════════════════
Kiến trúc:
  [1] SMC Scanner   — technical pre-filter tìm liquidity sweep setups
  [2] Claude Agent  — AI decision maker với tool use:
        • Tự lấy D1/H4/H1 data, account state, positions
        • Phân tích multi-timeframe + market regime
        • Quyết định TAKE/SKIP/WAIT + tính lot, entry, SL, TP
        • Market entry (market order) hoặc limit order
  [3] Trade Manager — Claude theo dõi lệnh mở mỗi 15 phút:
        • Move SL to breakeven khi đạt 50% TP
        • Partial close khi đạt TP1
        • Đóng sớm nếu cấu trúc thị trường đảo chiều
  [4] Risk Manager  — Hard limits:
        • Max daily loss: 2% account
        • Max drawdown: 5% account
        • Max concurrent positions: 2
  [5] Trade Memory  — Log lệnh với full context để Claude học
  [6] Weekly Review — Claude phân tích hiệu suất + tối ưu params

Chạy:
  python auto_trader.py --dry-run          # test mode
  python auto_trader.py --once             # chạy 1 lần
  python auto_trader.py                    # live trading
  python auto_trader.py --review           # weekly review
  python auto_trader.py --manage-only      # chỉ quản lý lệnh đang mở
"""
import os, sys, json, time, logging, argparse, threading
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE))

import mt5_client as mt5_api
from config import ANTHROPIC_API_KEY, CLAUDE_MODEL, BOT_MAGIC, BOT_MAX_RISK_PCT
from tools import TOOLS, execute_tool

# ── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-5s  %(message)s",
    handlers=[
        logging.FileHandler(BASE / "auto_trader.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("auto_trader")


# ── Config ────────────────────────────────────────────────────────────────────

SYMBOL         = "XAUUSD"
BARS_LOAD      = 600          # H1 bars cho SMC scanner
MANAGE_INTERVAL= 15 * 60      # Trade manager: mỗi 15 phút
MAX_DAILY_LOSS_PCT   = 2.0    # Dừng trading nếu lỗ > 2% trong ngày
MAX_DRAWDOWN_PCT     = 5.0    # Dừng trading nếu DD > 5%
MAX_POSITIONS        = 2      # Max lệnh đồng thời

# SMC Scanner params (H1, đã tối ưu)
SMC_PARAMS = dict(
    swing_strength=5, ms_lookback=100, liq_lookback=25,
    liq_tolerance=0.025, liq_min_touches=2, lot=0.1,
    tp_atr=0.8, sl_atr=1.2, atr_regime_factor=0.7,
    min_atr_factor=0.3, displacement_factor=0.15,
    candle_min_strength=0.55, fvg_lookback=5,
    expiry_bars=5, trend_strict=True,
    session_start_utc=0, session_end_utc=22,
    body_strength=0.45, min_sweep_atr=0.35,
    cooldown=5, min_opt_confirmations=1,
)


# ── Claude Agent System Prompt ────────────────────────────────────────────────

AGENT_SYSTEM = """Bạn là SMC Auto Trader AI — bot giao dịch tự động chuyên XAUUSD H1.

## VAI TRÒ
Bạn nhận được cảnh báo từ SMC scanner khi phát hiện liquidity sweep setup.
Nhiệm vụ: phân tích toàn diện và quyết định có nên vào lệnh không.

## QUY TRÌNH PHÂN TÍCH (bắt buộc theo thứ tự)

### BƯỚC 1 — Kiểm tra tài khoản & rủi ro
- Gọi get_account_info() → kiểm tra balance, equity, margin_level
- Gọi get_positions() → xem đang có bao nhiêu lệnh mở
- Nếu margin_level < 200% hoặc đang có ≥ 2 lệnh → SKIP ngay

### BƯỚC 2 — Phân tích Multi-Timeframe
- Gọi get_ohlcv(XAUUSD, D1, 10) → xu hướng dài hạn, key levels
- Gọi get_ohlcv(XAUUSD, H4, 20) → xu hướng trung hạn, swing structure
- Gọi get_ohlcv(XAUUSD, H1, 30) → chi tiết setup, entry bar

### BƯỚC 3 — Xác nhận setup
Đánh giá 5 yếu tố:
  [A] D1 + H4 trend alignment với tín hiệu H1?
  [B] Setup có nằm ở key level D1/H4 không?
  [C] Market regime: trending / ranging / volatile?
  [D] Session: London (07-12h) / NY (13-20h) > Asia
  [E] ATR H1 so với bình thường (active market?)

### BƯỚC 4 — Tính position sizing
- Gọi calculate_lot_size(XAUUSD, risk_pct, sl_points)
- risk_pct: 1% nếu confidence < 70%, 1.5% nếu 70-85%, 2% nếu > 85%
- Không bao giờ vượt 2% risk/lệnh

### BƯỚC 5 — Quyết định entry
Chọn 1 trong 3:
  TAKE_MARKET  → Vào ngay giá thị trường (setup mạnh, sợ miss)
  TAKE_LIMIT   → Đặt limit order tại giá tốt hơn (entry chưa lý tưởng)
  SKIP         → Không vào (setup yếu, risk cao, không align)

### BƯỚC 6 — Nếu TAKE, tính SL/TP chính xác
- SL: dưới swing low/high gần nhất (không chỉ dùng ATR mechanical)
- TP1: 1:1 R:R (50% volume) — có thể partial close
- TP2: 1:2 R:R (50% còn lại)
- Kiểm tra không có obstacle (swing, key level) trước TP

### BƯỚC 7 — Thực thi
- Gọi place_order() để đặt lệnh
- Confirm kết quả và báo cáo

## NGUYÊN TẮC BẮT BUỘC
- LUÔN có SL, không bao giờ đặt lệnh không SL
- LUÔN kiểm tra tài khoản trước khi vào lệnh
- Max 2 lệnh XAUUSD đồng thời
- Ưu tiên chất lượng hơn số lượng lệnh
- Nếu không chắc → SKIP (bỏ lỡ lệnh tốt hơn lỗ)

## CHO TRADE MANAGEMENT (khi được gọi để quản lý lệnh)
- Gọi get_positions() → xem trạng thái
- Với mỗi lệnh: tính % tiến tới TP, bars đã mở
- Nếu lệnh đạt 50% TP → move SL to breakeven (gọi modify_position)
- Nếu lệnh lỗ và bars_open ≥ expiry_bars → đóng (gọi close_position)
- Nếu cấu trúc thị trường đảo chiều → cân nhắc đóng sớm

## FORMAT PHẢN HỒI
Luôn kết thúc bằng summary dạng:
DECISION: [TAKE_MARKET|TAKE_LIMIT|SKIP]
REASON: [1-2 câu lý do]
ACTION: [đã thực hiện gì hoặc không làm gì]
"""

MANAGER_SYSTEM = """Bạn là SMC Trade Manager AI — quản lý các lệnh đang mở.

Nhiệm vụ: kiểm tra lệnh đang mở và tối ưu để bảo vệ lợi nhuận / cắt lỗ đúng lúc.

QUY TRÌNH:
1. Gọi get_positions() → xem tất cả lệnh magic=20260324
2. Gọi get_ohlcv(XAUUSD, H1, 20) → xem cấu trúc thị trường hiện tại
3. Với mỗi lệnh, đánh giá:
   - Đang lãi bao nhiêu % so với TP?
   - SL còn hợp lý không? Có swing nào thay thế tốt hơn không?
   - Đã bao nhiêu bars? Có dấu hiệu momentum yếu không?
4. Hành động:
   - Đạt 50% TP và SL chưa ở breakeven → modify_position (SL = entry)
   - Lỗ và > expiry_bars H1 → close_position
   - Cấu trúc đảo chiều rõ ràng → close_position
5. Báo cáo ngắn gọn: đã làm gì, tại sao

NGUYÊN TẮC: Bảo vệ vốn trước, tối đa hóa lợi nhuận sau.
"""

WEEKLY_SYSTEM = """Bạn là SMC Strategy Analyst — phân tích hiệu suất và tối ưu chiến lược.

Phân tích lịch sử giao dịch được cung cấp và đưa ra khuyến nghị cụ thể.
Trả lời bằng tiếng Việt, ngắn gọn và actionable."""


# ── Claude Agent ──────────────────────────────────────────────────────────────

class ClaudeAgent:
    """Claude với tool use — agent giao dịch đầy đủ quyền hạn."""

    def __init__(self, api_key: str, dry_run: bool = False):
        self.dry_run = dry_run
        self.enabled = bool(api_key)
        if not self.enabled:
            log.warning("⚠  ANTHROPIC_API_KEY chưa set — Claude disabled")
            return
        try:
            import anthropic
            self._client = anthropic.Anthropic(api_key=api_key)
            log.info(f"🤖 Claude Agent ready  model={CLAUDE_MODEL}  dry_run={dry_run}")
        except ImportError:
            log.error("pip install anthropic")
            self.enabled = False

    def analyze_and_trade(self, signal: dict, trade_memory: list) -> dict:
        """
        Gửi signal cho Claude. Claude dùng tools để phân tích toàn diện
        và tự đặt lệnh nếu quyết định TAKE.
        """
        if not self.enabled:
            return {"decision": "SKIP", "reason": "Claude disabled"}

        history_str = self._format_history(trade_memory[-15:])
        prompt = self._build_signal_prompt(signal, history_str)

        log.info("🤖 Claude analyzing signal...")
        response = self._run_agent(prompt, AGENT_SYSTEM)
        result   = self._parse_decision(response)
        log.info(f"🤖 Claude: {result['decision']} — {result['reason']}")
        return result

    def manage_trades(self) -> str:
        """Claude kiểm tra và quản lý lệnh đang mở."""
        if not self.enabled:
            return "Claude disabled"

        prompt = (
            "Kiểm tra và quản lý tất cả lệnh XAUUSD đang mở. "
            "Áp dụng breakeven nếu cần, đóng lệnh stale. "
            "Báo cáo ngắn gọn những gì đã làm."
        )
        if self.dry_run:
            prompt += "\n\n⚠️ DRY RUN MODE: Phân tích nhưng KHÔNG thực thi lệnh thực."

        log.info("🤖 Claude managing open trades...")
        return self._run_agent(prompt, MANAGER_SYSTEM)

    def weekly_review(self, trade_memory: list) -> str:
        """Claude phân tích hiệu suất tuần + gợi ý cải thiện."""
        if not self.enabled or not trade_memory:
            return "Không có dữ liệu để review."

        closed  = [t for t in trade_memory if t.get("outcome") != "OPEN"]
        wins    = [t for t in closed if t.get("outcome") == "WIN"]
        losses  = [t for t in closed if t.get("outcome") == "LOSS"]
        total_pnl = sum(t.get("pnl", 0) for t in closed)

        # Lấy thêm trade history từ MT5
        mt5_history_str = ""
        try:
            h = mt5_api.get_trade_history(days=30)
            if h.get("deals"):
                mt5_history_str = f"\nMT5 History (30 ngày): {h['total']} deals, P&L=${h['total_profit']:+.2f}"
        except Exception:
            pass

        prompt = f"""Phân tích hiệu suất trading bot SMC v4 và đưa ra khuyến nghị cụ thể.

THỐNG KÊ ({len(closed)} lệnh đã đóng):
  Thắng  : {len(wins)} ({100*len(wins)/max(len(closed),1):.0f}%)
  Thua   : {len(losses)}
  P&L    : ${total_pnl:+.2f}
  WR mục tiêu: 70%+{mt5_history_str}

LỊCH SỬ CHI TIẾT:
{self._format_history(trade_memory[-30:])}

Phân tích:
1. Pattern thắng: session, direction, ATR level, market structure
2. Pattern thua: điểm chung của lệnh thua
3. Gợi ý params cụ thể (số cụ thể, không chung chung)
4. Risk management: có vấn đề gì cần sửa?
5. Điểm tổng thể (A/B/C/D) và next steps

Trả lời bằng tiếng Việt, cụ thể và actionable."""

        log.info("🤖 Claude weekly review...")
        try:
            msg = self._client.messages.create(
                model=CLAUDE_MODEL, max_tokens=2048,
                system=WEEKLY_SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            return msg.content[0].text
        except Exception as e:
            return f"Review error: {e}"

    # ── Internal ──────────────────────────────────────────────────────

    def _run_agent(self, user_prompt: str, system: str) -> str:
        """Chạy Claude với tool use loop — Claude tự gọi tools cho đến khi xong."""
        messages = [{"role": "user", "content": user_prompt}]
        full_text = ""
        iterations = 0
        max_iter = 10  # safety limit

        while iterations < max_iter:
            iterations += 1
            resp = self._client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=2048,
                system=system,
                tools=self._get_tools(),
                messages=messages,
            )

            # Thu thập text từ response
            for block in resp.content:
                if hasattr(block, "text"):
                    full_text += block.text

            messages.append({"role": "assistant", "content": resp.content})

            # Dừng nếu không còn tool calls
            if resp.stop_reason != "tool_use":
                break

            # Xử lý tool calls
            tool_results = []
            for block in resp.content:
                if block.type == "tool_use":
                    log.info(f"   🔧 Tool: {block.name}({json.dumps(block.input, ensure_ascii=False)[:60]})")
                    if self.dry_run and block.name == "place_order":
                        result_str = json.dumps({
                            "dry_run": True,
                            "message": f"DRY RUN — would place {block.input.get('order_type')} "
                                       f"{block.input.get('volume')} lot at market",
                            **block.input,
                        }, ensure_ascii=False)
                    else:
                        result_str = execute_tool(block.name, block.input)
                    log.info(f"   📋 Result: {result_str[:80]}...")
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result_str,
                    })

            messages.append({"role": "user", "content": tool_results})

        return full_text

    def _get_tools(self) -> list:
        """Tools cho Claude — bao gồm get_ohlcv, place_order, calculate_lot_size..."""
        return TOOLS

    def _build_signal_prompt(self, signal: dict, history_str: str) -> str:
        now_utc  = datetime.now(timezone.utc)
        hour_utc = now_utc.hour
        session  = "London" if 7 <= hour_utc < 12 else \
                   "New York" if 12 <= hour_utc < 21 else "Asia (low vol)"
        weekday  = now_utc.strftime("%A")

        dry_note = "\n\n⚠️ DRY RUN MODE: Phân tích đầy đủ nhưng KHÔNG đặt lệnh thực." if self.dry_run else ""

        return f"""SMC Scanner phát hiện setup tiềm năng. Phân tích và quyết định có nên vào lệnh không.

⏰ THỜI GIAN: {now_utc.strftime('%Y-%m-%d %H:%M')} UTC | {weekday} | {session} session

📡 TÍN HIỆU SMC:
  Direction  : {signal['type']}
  Entry ≈    : ${signal['entry']:.2f}
  Stop Loss  : ${signal['sl']:.2f}  (distance: ${abs(signal['entry']-signal['sl']):.2f})
  Take Profit: ${signal['tp']:.2f}  (distance: ${abs(signal['tp']-signal['entry']):.2f})
  R:R        : {abs(signal['tp']-signal['entry'])/max(abs(signal['entry']-signal['sl']),0.01):.2f}
  Comment    : {signal.get('comment', 'smc-v4')}
  Signal bar : {signal.get('signal_bar', 'N/A')}

📋 LỊCH SỬ GẦN NHẤT:
{history_str}

Hãy thực hiện đầy đủ quy trình phân tích 7 bước và đưa ra quyết định.{dry_note}"""

    def _format_history(self, trades: list) -> str:
        if not trades:
            return "  (chưa có lịch sử)\n"
        lines = []
        for t in trades:
            outcome = t.get("outcome", "OPEN")
            icon    = "✅" if outcome == "WIN" else ("❌" if outcome == "LOSS" else "⏳")
            pnl     = f"${t.get('pnl',0):+.2f}" if outcome != "OPEN" else "open"
            lines.append(
                f"  {icon} {t.get('signal_bar','?')[:13]}  "
                f"{t.get('type','?'):4s}  "
                f"entry={t.get('entry',0):.0f}  "
                f"pnl={pnl:8s}  "
                f"{t.get('claude_reason','')[:45]}"
            )
        closed = [t for t in trades if t.get("outcome") != "OPEN"]
        if closed:
            wr = 100 * sum(1 for t in closed if t.get("outcome")=="WIN") / len(closed)
            pnl_total = sum(t.get("pnl",0) for t in closed)
            lines.append(f"\n  → WR={wr:.0f}%  P&L tổng=${pnl_total:+.2f}  ({len(closed)} lệnh)")
        return "\n".join(lines)

    def _parse_decision(self, response: str) -> dict:
        decision = "SKIP"
        reason   = response[-200:] if len(response) > 200 else response

        resp_upper = response.upper()
        if "TAKE_MARKET" in resp_upper or "TAKE MARKET" in resp_upper:
            decision = "TAKE_MARKET"
        elif "TAKE_LIMIT" in resp_upper or "TAKE LIMIT" in resp_upper:
            decision = "TAKE_LIMIT"
        elif "TAKE" in resp_upper and "SKIP" not in resp_upper:
            decision = "TAKE_MARKET"

        # Extract REASON line
        for line in response.split("\n"):
            if line.strip().upper().startswith("REASON:"):
                reason = line.split(":", 1)[1].strip()
                break

        return {"decision": decision, "reason": reason, "full_response": response}


# ── SMC Signal Scanner ────────────────────────────────────────────────────────

class SMCScanner:
    """Pre-filter kỹ thuật — chỉ gọi Claude khi có potential setup."""

    def __init__(self, params: dict):
        self.params = params
        self._last_signal_bar = ""

    def scan(self, bars) -> dict:
        try:
            from backtest import BacktestEngine
            from backtest.smc_v4_strategy import SMCv4Strategy

            engine = BacktestEngine(initial_balance=100_000,
                                    commission_per_lot=7.0, point_value=0.001)
            result = engine.run(SMCv4Strategy(**self.params), bars)

            if not result.trades:
                return None

            last = result.trades[-1]
            if last.open_time != bars[-1].time:
                return None

            key = bars[-1].time.isoformat()
            if key == self._last_signal_bar:
                return None

            self._last_signal_bar = key
            return {
                "type":       last.type.name,
                "entry":      last.open_price,
                "sl":         last.stop_loss,
                "tp":         last.take_profit,
                "lot":        last.volume,
                "comment":    last.comment or "smc-v4",
                "signal_bar": key,
            }
        except Exception as e:
            log.error(f"SMC scan error: {e}")
            return None


# ── Risk Manager ──────────────────────────────────────────────────────────────

class RiskManager:
    """Hard limits — dừng bot khi vi phạm ngưỡng rủi ro."""

    def __init__(self):
        self._day_start_balance = None
        self._day_start_date    = None

    def check(self) -> tuple:
        """Trả về (ok: bool, reason: str)."""
        try:
            acc = mt5_api.get_account_info()
            if "error" in acc:
                return True, ""  # không check được thì cho qua

            balance = acc["balance"]
            equity  = acc["equity"]

            # Reset day tracker
            today = datetime.now().date()
            if self._day_start_date != today:
                self._day_start_balance = balance
                self._day_start_date    = today

            # Daily loss check
            if self._day_start_balance:
                daily_loss_pct = 100 * (self._day_start_balance - equity) / self._day_start_balance
                if daily_loss_pct > MAX_DAILY_LOSS_PCT:
                    return False, f"Daily loss {daily_loss_pct:.1f}% > {MAX_DAILY_LOSS_PCT}% limit"

            # Drawdown check
            dd_pct = 100 * (balance - equity) / balance
            if dd_pct > MAX_DRAWDOWN_PCT:
                return False, f"Drawdown {dd_pct:.1f}% > {MAX_DRAWDOWN_PCT}% limit"

            # Max positions check
            positions = mt5_api.get_positions(SYMBOL)
            if positions.get("total", 0) >= MAX_POSITIONS:
                return False, f"Max positions {MAX_POSITIONS} reached"

            return True, ""

        except Exception as e:
            log.warning(f"Risk check error: {e}")
            return True, ""


# ── Trade Memory ──────────────────────────────────────────────────────────────

class TradeMemory:
    """Lưu lịch sử lệnh để Claude học từ kinh nghiệm."""

    def __init__(self, path: Path):
        self.path = path
        self.data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            with open(self.path) as f:
                return json.load(f)
        return {"trades": [], "stats": {"total":0,"wins":0,"losses":0,"pnl":0.0}}

    def _save(self):
        self.path.parent.mkdir(exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(self.data, f, indent=2, default=str)

    def log_entry(self, signal: dict, claude: dict, ticket: int = 0) -> str:
        tid = f"{signal['signal_bar']}_{signal['type']}"
        self.data["trades"].append({
            "id": tid, "ticket": ticket,
            "type": signal["type"],
            "entry": signal["entry"], "sl": signal["sl"], "tp": signal["tp"],
            "signal_bar": signal["signal_bar"],
            "opened_at": datetime.now().isoformat(),
            "outcome": "OPEN", "pnl": 0.0,
            "claude_decision": claude.get("decision"),
            "claude_reason": claude.get("reason","")[:80],
        })
        self.data["stats"]["total"] += 1
        self._save()
        return tid

    def update_outcome(self, ticket: int, outcome: str, pnl: float):
        for t in self.data["trades"]:
            if t.get("ticket") == ticket and t.get("outcome") == "OPEN":
                t["outcome"]  = outcome
                t["pnl"]      = round(pnl, 2)
                t["closed_at"]= datetime.now().isoformat()
                s = self.data["stats"]
                if outcome == "WIN":   s["wins"]  += 1
                elif outcome == "LOSS": s["losses"] += 1
                s["pnl"] = round(s["pnl"] + pnl, 2)
                self._save()
                log.info(f"📊 {outcome}  ticket={ticket}  pnl=${pnl:+.2f}")
                return

    def sync_from_mt5(self, days: int = 7):
        """Cập nhật outcome từ lịch sử MT5 thực."""
        try:
            history = mt5_api.get_trade_history(days=days)
            for deal in history.get("deals", []):
                ticket = deal.get("ticket")
                pnl    = deal.get("profit", 0)
                outcome= "WIN" if pnl > 0 else "LOSS"
                self.update_outcome(ticket, outcome, pnl)
        except Exception as e:
            log.warning(f"Memory sync error: {e}")

    def get_all(self) -> list:
        return self.data["trades"]

    def print_stats(self):
        s = self.data["stats"]
        closed = [t for t in self.data["trades"] if t["outcome"] != "OPEN"]
        wr = 100*s["wins"]/max(len(closed),1)
        log.info("─"*60)
        log.info(f"  📊 STATS  total={s['total']}  WR={wr:.0f}%  "
                 f"wins={s['wins']}  losses={s['losses']}  P&L=${s['pnl']:+.2f}")


# ── MT5 Bars Loader ───────────────────────────────────────────────────────────

def load_bars(symbol: str, timeframe: str, count: int):
    """Load bars từ MT5 và convert sang backtest.Bar objects."""
    from backtest.strategy import Bar
    import MetaTrader5 as mt5lib

    tf_map = {"H1": mt5lib.TIMEFRAME_H1, "H4": mt5lib.TIMEFRAME_H4,
              "D1": mt5lib.TIMEFRAME_D1}
    tf = tf_map.get(timeframe, mt5lib.TIMEFRAME_H1)
    rates = mt5lib.copy_rates_from_pos(symbol, tf, 0, count)

    if rates is None or len(rates) == 0:
        return []

    return [
        Bar(time=datetime.fromtimestamp(r["time"]),
            open=float(r["open"]), high=float(r["high"]),
            low=float(r["low"]),   close=float(r["close"]),
            volume=int(r["tick_volume"]), index=i)
        for i, r in enumerate(rates)
    ]


# ── Main Bot ──────────────────────────────────────────────────────────────────

def run_scan_cycle(scanner: SMCScanner, agent: ClaudeAgent,
                   risk: RiskManager, memory: TradeMemory,
                   dry_run: bool) -> bool:
    """1 cycle: load bars → SMC scan → Claude analyze → execute."""

    log.info("─"*60)
    log.info(f"  🔍 Scanning {SYMBOL} H1  {datetime.now().strftime('%Y-%m-%d %H:%M')}")

    # Risk check
    ok, reason = risk.check()
    if not ok:
        log.warning(f"  ⛔ Risk limit: {reason}")
        return False

    # Load bars
    bars = load_bars(SYMBOL, "H1", BARS_LOAD)
    if not bars:
        log.warning("  No bars loaded")
        return False

    # SMC pre-filter
    signal = scanner.scan(bars)
    if signal is None:
        log.info("  No SMC signal this bar")
        return False

    log.info(f"  ⚡ SMC Signal: {signal['type']}  "
             f"entry≈{signal['entry']:.2f}  SL={signal['sl']:.2f}  TP={signal['tp']:.2f}")

    # Claude full analysis + auto-trade
    history  = memory.get_all()
    result   = agent.analyze_and_trade(signal, history)

    # Log to memory
    if result["decision"] in ("TAKE_MARKET", "TAKE_LIMIT"):
        # Lấy ticket từ MT5 sau khi đặt lệnh
        try:
            import MetaTrader5 as mt5lib
            positions = mt5lib.positions_get(symbol=SYMBOL)
            ticket = positions[-1].ticket if positions else 0
        except Exception:
            ticket = 0
        memory.log_entry(signal, result, ticket=ticket)
    else:
        log.info(f"  ⛔ Skipped by Claude: {result['reason']}")

    return result["decision"] != "SKIP"


def run_manage_cycle(agent: ClaudeAgent, memory: TradeMemory):
    """Claude kiểm tra và quản lý lệnh đang mở."""
    try:
        import MetaTrader5 as mt5lib
        positions = mt5lib.positions_get(symbol=SYMBOL)
        if not positions:
            return
        log.info(f"  🔧 Managing {len(positions)} open position(s)...")
        summary = agent.manage_trades()
        log.info(f"  📋 Manager: {summary[:120]}")

        # Sync outcomes từ MT5
        memory.sync_from_mt5(days=3)

    except Exception as e:
        log.error(f"Manage cycle error: {e}")


def management_loop(agent: ClaudeAgent, memory: TradeMemory,
                    stop_event: threading.Event):
    """Thread riêng: quản lý lệnh đang mở mỗi 15 phút."""
    while not stop_event.is_set():
        stop_event.wait(MANAGE_INTERVAL)
        if stop_event.is_set():
            break
        try:
            run_manage_cycle(agent, memory)
        except Exception as e:
            log.error(f"Management loop error: {e}")


def main():
    parser = argparse.ArgumentParser(description="SMC v4 + Claude AI Full Auto Trader")
    parser.add_argument("--dry-run",     action="store_true", help="Không đặt lệnh thực")
    parser.add_argument("--once",        action="store_true", help="Chạy 1 lần")
    parser.add_argument("--review",      action="store_true", help="Weekly review")
    parser.add_argument("--manage-only", action="store_true", help="Chỉ quản lý lệnh đang mở")
    args = parser.parse_args()

    log.info("="*60)
    log.info("  SMC v4 + Claude AI Full Auto Trader  —  XAUUSD H1")
    log.info("="*60)
    log.info(f"  Mode   : {'🟡 DRY-RUN' if args.dry_run else '🔴 LIVE TRADING'}")
    log.info(f"  Claude : {CLAUDE_MODEL}")
    log.info(f"  Risk   : max_daily={MAX_DAILY_LOSS_PCT}%  max_dd={MAX_DRAWDOWN_PCT}%  max_pos={MAX_POSITIONS}")
    log.info("="*60)

    if not args.dry_run and not args.review:
        log.warning("⚠  LIVE MODE — 10s để hủy (Ctrl+C)...")
        try:
            time.sleep(10)
        except KeyboardInterrupt:
            log.info("Cancelled.")
            return

    # ── Init MT5 ────────────────────────────────────────────────────
    conn = mt5_api.connect()
    if not conn.get("success"):
        log.error(f"MT5 connect failed: {conn.get('error')}")
        sys.exit(1)
    log.info(f"  MT5: account={conn['account']}  broker={conn['broker']}")

    # ── Init components ──────────────────────────────────────────────
    memory  = TradeMemory(BASE / "backtest_results" / "trade_memory.json")
    agent   = ClaudeAgent(ANTHROPIC_API_KEY, dry_run=args.dry_run)
    scanner = SMCScanner(SMC_PARAMS)
    risk    = RiskManager()

    # ── Weekly Review mode ───────────────────────────────────────────
    if args.review:
        log.info("📊 Weekly Review...")
        memory.sync_from_mt5(days=30)
        review = agent.weekly_review(memory.get_all())
        print("\n" + "="*60)
        print("  📊 CLAUDE WEEKLY REVIEW")
        print("="*60)
        print(review)
        print("="*60)
        mt5_api.disconnect()
        return

    # ── Manage only mode ─────────────────────────────────────────────
    if args.manage_only:
        run_manage_cycle(agent, memory)
        mt5_api.disconnect()
        return

    # ── Once mode ────────────────────────────────────────────────────
    if args.once:
        run_scan_cycle(scanner, agent, risk, memory, args.dry_run)
        memory.print_stats()
        mt5_api.disconnect()
        return

    # ── Live loop ─────────────────────────────────────────────────────
    stop_event = threading.Event()

    # Thread quản lý lệnh chạy song song
    mgr_thread = threading.Thread(
        target=management_loop,
        args=(agent, memory, stop_event),
        daemon=True, name="TradeManager",
    )
    mgr_thread.start()
    log.info(f"  ✅ Trade Manager thread started (interval={MANAGE_INTERVAL//60}m)")

    log.info("  ✅ Main scanner loop started (H1 bars)")

    try:
        while True:
            try:
                run_scan_cycle(scanner, agent, risk, memory, args.dry_run)
            except Exception as e:
                log.error(f"Scan cycle error: {e}", exc_info=True)

            # Smart wait đến H1 bar tiếp theo + 5s buffer
            now      = datetime.now()
            next_bar = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            wait_sec = (next_bar - now).total_seconds() + 5
            log.info(f"  ⏰ Next scan: {next_bar.strftime('%H:%M')} ({wait_sec:.0f}s)")
            time.sleep(wait_sec)

    except KeyboardInterrupt:
        log.info("\n⛔ Bot stopped by user.")
    finally:
        stop_event.set()
        mt5_api.disconnect()
        memory.sync_from_mt5(days=7)
        memory.print_stats()
        log.info("Bot shutdown complete.")


if __name__ == "__main__":
    main()
