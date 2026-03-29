"""
AI Learning Engine — Claude LEARNS from every trade
====================================================
Không phải AI advisor tĩnh. Đây là CLOSED-LOOP LEARNING:

  Trade → Win/Loss → Analyze pattern → Update rules → Better trades

3 tầng learning:

TẦNG 1: REAL-TIME FILTER (mỗi signal)
  Claude xem signal + 10 bars + 30 lệnh gần nhất
  → TAKE/SKIP + confidence + adjusted SL/TP

TẦNG 2: DAILY REVIEW (cuối ngày)
  Claude phân tích trades trong ngày
  → Điều chỉnh: hours to avoid, min wick ratio, bias direction

TẦNG 3: WEEKLY EVOLUTION (cuối tuần)
  Claude phân tích toàn bộ tuần
  → Thay đổi params lên tới 20% + blacklist patterns
  → Lưu "memory" để ngày càng tốt hơn

KEY: Memory file — Claude nhớ ACROSS sessions.
Không phải mỗi lần gọi API là start from zero.
"""

import os
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, List

BASE = Path(__file__).parent
MEMORY_FILE = BASE / "data" / "ai_memory.json"
TRADE_LOG_FILE = BASE / "data" / "trade_log.json"


class AIMemory:
    """
    Persistent memory for AI learning.
    Survives across bot restarts.
    """

    def __init__(self, filepath: str = str(MEMORY_FILE)):
        self.filepath = filepath
        self.data = self._load()

    def _load(self) -> dict:
        if os.path.exists(self.filepath):
            with open(self.filepath) as f:
                return json.load(f)
        return {
            "version": 1,
            "created": datetime.now(timezone.utc).isoformat(),
            "trade_count": 0,
            "total_pnl": 0.0,
            "win_count": 0,
            "loss_count": 0,

            # Learned rules (updated by Claude)
            "rules": {
                "hour_blacklist": [],           # Hours to NEVER trade
                "hour_best": [8, 9, 14, 15],   # Best hours
                "min_sweep_pips": 1.5,
                "min_confirm_body": 0.30,
                "sl_buffer": 1.0,
                "bias": "neutral",              # "bullish", "bearish", "neutral"
                "avoid_patterns": [],            # Patterns that keep losing
                "preferred_patterns": [],        # Patterns that keep winning
                "risk_multiplier": 1.0,         # 0.5-1.5 based on recent performance
                "notes": "",
            },

            # Pattern stats
            "patterns": {
                "sweep_bsl_london": {"wins": 0, "losses": 0},
                "sweep_ssl_london": {"wins": 0, "losses": 0},
                "sweep_bsl_ny": {"wins": 0, "losses": 0},
                "sweep_ssl_ny": {"wins": 0, "losses": 0},
            },

            # Daily performance
            "daily_history": [],  # Last 30 days

            # Evolution log
            "evolution_log": [],  # What Claude changed and when
        }

    def save(self):
        os.makedirs(os.path.dirname(self.filepath), exist_ok=True)
        with open(self.filepath, "w") as f:
            json.dump(self.data, f, indent=2, default=str, ensure_ascii=False)

    def record_trade(self, trade: dict):
        """Record a completed trade."""
        self.data["trade_count"] += 1
        self.data["total_pnl"] += trade.get("pnl", 0)

        if trade.get("pnl", 0) > 0:
            self.data["win_count"] += 1
        else:
            self.data["loss_count"] += 1

        # Update pattern stats
        pattern_key = self._get_pattern_key(trade)
        if pattern_key in self.data["patterns"]:
            if trade.get("pnl", 0) > 0:
                self.data["patterns"][pattern_key]["wins"] += 1
            else:
                self.data["patterns"][pattern_key]["losses"] += 1

        self.save()

    def update_rules(self, new_rules: dict):
        """Update learned rules from Claude."""
        old_rules = self.data["rules"].copy()
        self.data["rules"].update(new_rules)

        # Log evolution
        self.data["evolution_log"].append({
            "time": datetime.now(timezone.utc).isoformat(),
            "changes": {k: {"old": old_rules.get(k), "new": v}
                        for k, v in new_rules.items()
                        if old_rules.get(k) != v},
        })

        # Keep last 20 evolutions
        self.data["evolution_log"] = self.data["evolution_log"][-20:]
        self.save()

    def add_daily_summary(self, summary: dict):
        self.data["daily_history"].append(summary)
        self.data["daily_history"] = self.data["daily_history"][-30:]
        self.save()

    def get_rules(self) -> dict:
        return self.data["rules"]

    def get_pattern_stats(self) -> dict:
        return self.data["patterns"]

    def get_context_summary(self) -> str:
        """Summary for Claude prompts."""
        d = self.data
        total = d["trade_count"]
        wr = 100 * d["win_count"] / total if total > 0 else 0

        patterns = ""
        for k, v in d["patterns"].items():
            t = v["wins"] + v["losses"]
            pwr = 100 * v["wins"] / t if t > 0 else 0
            if t > 0:
                patterns += f"  {k}: {t} trades, WR={pwr:.0f}%\n"

        rules = d["rules"]
        recent_days = d["daily_history"][-7:]
        recent_pnl = sum(day.get("pnl", 0) for day in recent_days)

        return f"""AI MEMORY ({total} trades total, WR={wr:.0f}%, PnL=${d['total_pnl']:+.2f}):

PATTERN STATS:
{patterns}
CURRENT RULES:
  Hour blacklist: {rules['hour_blacklist']}
  Best hours: {rules['hour_best']}
  Bias: {rules['bias']}
  Risk multiplier: {rules['risk_multiplier']}
  Avoid: {rules['avoid_patterns']}
  Prefer: {rules['preferred_patterns']}
  Notes: {rules['notes']}

LAST 7 DAYS PnL: ${recent_pnl:+.2f}"""

    def _get_pattern_key(self, trade: dict) -> str:
        sweep_type = "bsl" if "SELL" in trade.get("type", "") else "ssl"
        session = "london" if trade.get("hour", 0) < 13 else "ny"
        return f"sweep_{sweep_type}_{session}"


class TradeLog:
    """Persistent trade log for learning."""

    def __init__(self, filepath: str = str(TRADE_LOG_FILE)):
        self.filepath = filepath
        self.trades = self._load()

    def _load(self) -> list:
        if os.path.exists(self.filepath):
            with open(self.filepath) as f:
                return json.load(f)
        return []

    def save(self):
        os.makedirs(os.path.dirname(self.filepath), exist_ok=True)
        with open(self.filepath, "w") as f:
            json.dump(self.trades, f, indent=2, default=str, ensure_ascii=False)

    def add(self, trade: dict):
        self.trades.append(trade)
        self.save()

    def get_recent(self, n: int = 30) -> list:
        return self.trades[-n:]

    def get_today(self, date_str: str) -> list:
        return [t for t in self.trades if t.get("date", "")[:10] == date_str]

    def get_week(self) -> list:
        """Get trades from last 7 days."""
        cutoff = datetime.now(timezone.utc).isoformat()[:10]
        # Simple: get last 50 trades (roughly a week)
        return self.trades[-50:]


class AIBrain:
    """
    Claude AI Brain with learning capabilities.
    3 modes: signal_filter, daily_review, weekly_evolution.
    """

    def __init__(self, api_key: str = "", model: str = "claude-sonnet-4-6"):
        self.enabled = bool(api_key)
        self.model = model
        self.memory = AIMemory()
        self.trade_log = TradeLog()

        if self.enabled:
            try:
                import anthropic
                self._client = anthropic.Anthropic(api_key=api_key)
            except ImportError:
                self.enabled = False

    # ═══════════════════════════════════════════════════════
    # TẦNG 1: REAL-TIME SIGNAL FILTER
    # ═══════════════════════════════════════════════════════

    def filter_signal(self, signal: dict, bars_context: str) -> dict:
        """
        Evaluate a sweep signal in real-time.
        Returns: {decision, confidence, sl, tp, reason}
        """
        if not self.enabled:
            return {"decision": "TAKE", "confidence": 70,
                    "reason": "AI disabled", "sl": None, "tp": None}

        memory_context = self.memory.get_context_summary()
        recent = self.trade_log.get_recent(20)
        recent_str = self._format_trades(recent)
        rules = self.memory.get_rules()

        # Quick rule check BEFORE calling API
        hour = signal.get("hour", 0)
        if hour in rules.get("hour_blacklist", []):
            return {"decision": "SKIP", "confidence": 95,
                    "reason": f"Hour {hour} in blacklist", "sl": None, "tp": None}

        prompt = f"""ĐÁNH GIÁ SIGNAL SWEEP XAUUSD:

{bars_context}

SIGNAL:
  Type: {signal['type']} | Session: {signal['session']}
  Sweep: {signal['sweep_type']} | Depth: ${signal.get('sweep_depth', 0):.2f}
  Entry: ${signal['entry']:.2f} | SL: ${signal['sl']:.2f} | TP: ${signal['tp']:.2f}
  R:R: {signal.get('rr', 0):.1f} | Hour: {hour}h UTC

{memory_context}

20 LỆNH GẦN NHẤT:
{recent_str}

Trả lời JSON:
{{"decision":"TAKE/SKIP","confidence":0-100,"sl":<adjusted or null>,"tp":<adjusted or null>,"reason":"..."}}"""

        try:
            msg = self._client.messages.create(
                model=self.model,
                max_tokens=300,
                system=self._system_prompt(),
                messages=[{"role": "user", "content": prompt}],
            )
            raw = msg.content[0].text.strip()
            return self._parse_json(raw)
        except Exception as e:
            return {"decision": "TAKE", "confidence": 60,
                    "reason": f"API error: {e}", "sl": None, "tp": None}

    # ═══════════════════════════════════════════════════════
    # TẦNG 2: DAILY REVIEW
    # ═══════════════════════════════════════════════════════

    def daily_review(self, date_str: str) -> dict:
        """
        End-of-day review. Claude analyzes today's trades
        and adjusts rules for tomorrow.
        """
        if not self.enabled:
            return {}

        today_trades = self.trade_log.get_today(date_str)
        if not today_trades:
            return {}

        wins = sum(1 for t in today_trades if t.get("pnl", 0) > 0)
        pnl = sum(t.get("pnl", 0) for t in today_trades)
        memory_context = self.memory.get_context_summary()
        trades_str = self._format_trades(today_trades)

        prompt = f"""DAILY REVIEW — {date_str}
Trades hôm nay: {len(today_trades)}, Wins: {wins}, PnL: ${pnl:+.2f}

{trades_str}

{memory_context}

Phân tích và trả về JSON:
{{
  "assessment": "good/average/bad",
  "hour_blacklist_add": [<hours to add to blacklist>],
  "hour_blacklist_remove": [<hours to remove>],
  "risk_multiplier": <0.5-1.5>,
  "bias": "bullish/bearish/neutral",
  "notes": "<what you learned today>",
  "avoid_patterns": [<patterns that lost today>],
  "preferred_patterns": [<patterns that won>]
}}"""

        try:
            msg = self._client.messages.create(
                model=self.model,
                max_tokens=500,
                system=self._learning_prompt(),
                messages=[{"role": "user", "content": prompt}],
            )
            raw = msg.content[0].text.strip()
            result = self._parse_json(raw)

            # Apply learned rules
            rules_update = {}
            current_rules = self.memory.get_rules()

            if result.get("hour_blacklist_add"):
                bl = list(set(current_rules["hour_blacklist"] + result["hour_blacklist_add"]))
                rules_update["hour_blacklist"] = bl

            if result.get("hour_blacklist_remove"):
                bl = [h for h in current_rules["hour_blacklist"]
                      if h not in result["hour_blacklist_remove"]]
                rules_update["hour_blacklist"] = bl

            if result.get("risk_multiplier"):
                rm = float(result["risk_multiplier"])
                rules_update["risk_multiplier"] = max(0.5, min(1.5, rm))

            if result.get("bias"):
                rules_update["bias"] = result["bias"]

            if result.get("notes"):
                rules_update["notes"] = result["notes"]

            if result.get("avoid_patterns"):
                rules_update["avoid_patterns"] = result["avoid_patterns"][-5:]

            if result.get("preferred_patterns"):
                rules_update["preferred_patterns"] = result["preferred_patterns"][-5:]

            if rules_update:
                self.memory.update_rules(rules_update)

            # Save daily summary
            self.memory.add_daily_summary({
                "date": date_str,
                "trades": len(today_trades),
                "wins": wins,
                "pnl": round(pnl, 2),
                "assessment": result.get("assessment", "unknown"),
            })

            return result

        except Exception as e:
            return {"error": str(e)}

    # ═══════════════════════════════════════════════════════
    # TẦNG 3: WEEKLY EVOLUTION
    # ═══════════════════════════════════════════════════════

    def weekly_evolution(self) -> dict:
        """
        Weekly deep analysis. Claude can make bigger changes.
        Max 20% param change per week.
        """
        if not self.enabled:
            return {}

        recent = self.trade_log.get_recent(50)
        if len(recent) < 10:
            return {}

        memory_context = self.memory.get_context_summary()
        pattern_stats = self.memory.get_pattern_stats()
        trades_str = self._format_trades(recent[-30:])
        daily_history = self.memory.data.get("daily_history", [])[-7:]

        daily_str = "\n".join(
            f"  {d['date']}: {d['trades']} trades, {d['wins']}W, ${d['pnl']:+.2f} ({d.get('assessment', '?')})"
            for d in daily_history
        )

        prompt = f"""WEEKLY EVOLUTION REVIEW

{memory_context}

PATTERN PERFORMANCE:
{json.dumps(pattern_stats, indent=2)}

DAILY HISTORY (last 7 days):
{daily_str}

30 LỆNH GẦN NHẤT:
{trades_str}

Phân tích SÂU và đề xuất EVOLUTION. Trả về JSON:
{{
  "min_sweep_pips": <adjusted, max ±20% từ current>,
  "min_confirm_body": <adjusted>,
  "sl_buffer": <adjusted>,
  "hour_blacklist": [<full updated list>],
  "hour_best": [<updated best hours>],
  "bias": "bullish/bearish/neutral",
  "risk_multiplier": <0.5-1.5>,
  "avoid_patterns": [<updated>],
  "preferred_patterns": [<updated>],
  "notes": "<what you learned this week, strategy adjustments>"
}}"""

        try:
            msg = self._client.messages.create(
                model="claude-opus-4-6",  # Use strongest model for evolution
                max_tokens=800,
                system=self._evolution_prompt(),
                messages=[{"role": "user", "content": prompt}],
            )
            raw = msg.content[0].text.strip()
            result = self._parse_json(raw)

            # Apply all learned rules
            self.memory.update_rules(result)
            return result

        except Exception as e:
            return {"error": str(e)}

    # ═══════════════════════════════════════════════════════
    # PROMPTS
    # ═══════════════════════════════════════════════════════

    def _system_prompt(self) -> str:
        return """Bạn là AI trader XAUUSD chuyên sweep reversal. Bạn CÓ MEMORY — nhớ được lịch sử trades và patterns đã học.

Quy tắc:
1. LUÔN xem xét AI MEMORY section — đây là kiến thức bạn đã tích lũy
2. Nếu pattern đang losing → SKIP confidence cao
3. Nếu hour trong blacklist → SKIP ngay
4. Nếu pattern đang winning → TAKE confidence cao
5. Điều chỉnh SL/TP nếu bạn thấy mức tốt hơn từ price action

Trả lời JSON only. Ngắn gọn."""

    def _learning_prompt(self) -> str:
        return """Bạn là AI trader đang HỌC từ kết quả trading hàng ngày.

Nhiệm vụ: Phân tích trades hôm nay, tìm PATTERN nào win/lose, điều chỉnh rules.

Quy tắc:
1. Nếu 1 hour thua >= 3 lần liên tiếp → thêm vào blacklist
2. Nếu 1 pattern WR < 40% sau 5+ trades → thêm vào avoid
3. risk_multiplier: giảm nếu ngày thua, tăng nếu ngày thắng (max ±0.2/ngày)
4. bias: dựa trên actual price movement, không đoán

Trả lời JSON only."""

    def _evolution_prompt(self) -> str:
        return """Bạn là quant trader senior đang EVOLVE chiến lược sweep reversal XAUUSD.

Bạn có toàn bộ data hiệu suất tuần. Nhiệm vụ: tối ưu DEEP.

Quy tắc:
1. Thay đổi params tối đa 20% mỗi tuần
2. Dựa trên DATA, không đoán
3. Nếu WR tuần < 50% → giảm risk_multiplier, tighten filters
4. Nếu WR tuần > 65% → có thể tăng risk_multiplier
5. notes field: ghi RÕ lý do thay đổi, để tuần sau còn nhớ

Trả lời JSON only."""

    # ═══════════════════════════════════════════════════════
    # HELPERS
    # ═══════════════════════════════════════════════════════

    def _format_trades(self, trades: list) -> str:
        if not trades:
            return "  (không có trades)\n"
        lines = []
        for t in trades:
            icon = "✅" if t.get("pnl", 0) > 0 else "❌"
            lines.append(
                f"  {icon} {t.get('date', '?')[:16]} "
                f"{t.get('type', '?'):4s} "
                f"${t.get('entry', 0):.1f} → ${t.get('close', 0):.1f} "
                f"pnl=${t.get('pnl', 0):+.2f} "
                f"{t.get('session', '')} {t.get('sweep_type', '')} "
                f"h={t.get('hour', '?')}"
            )
        return "\n".join(lines)

    def _parse_json(self, raw: str) -> dict:
        try:
            start = raw.find("{")
            end = raw.rfind("}") + 1
            if start >= 0 and end > start:
                return json.loads(raw[start:end])
        except json.JSONDecodeError:
            pass
        return {}
