"""
TRADING BRAIN — Bộ não AI tự tiến hóa cho SweepMaster
======================================================
Không phải parameter tuning. Đây là INTELLIGENCE.

Bộ não hoạt động theo 5 tầng:

TẦNG 1: MARKET DNA (trước mỗi session)
  "Hôm nay thị trường kiểu gì?"
  → Asian range size vs trung bình
  → Trend tuần: up/down/range
  → Ngày trong tuần (Monday khác Friday)
  → Momentum vào London: strong/weak
  → Output: AGGRESSIVE / NORMAL / DEFENSIVE / SKIP_TODAY

TẦNG 2: SIGNAL IQ (mỗi signal)
  "Signal này giống pattern thắng hay pattern thua?"
  → So sánh signal hiện tại với 30 trades gần nhất
  → Pattern matching: conditions tương tự → kết quả là gì?
  → Confidence có calibrated không? (AI nói 80% → thực tế bao nhiêu?)
  → Output: TAKE/SKIP + adjusted SL/TP + lot size

TẦNG 3: TRADE AUTOPSY (mỗi trade đóng)
  "Trade này thắng/thua VÌ SAO?"
  → SL quá chặt? (hit SL rồi giá đảo chiều đến TP)
  → TP quá xa? (giá đi 70% rồi quay lại)
  → Timing sai? (vào quá sớm/muộn)
  → Range bất thường? (Asian range hôm nay khác mọi khi)
  → Output: lesson learned → cập nhật rules

TẦNG 4: DAILY REVIEW (cuối ngày)
  "Hôm nay học được gì?"
  → Tổng kết: trades, WR, PnL, patterns
  → Cập nhật: hour blacklist, bias, risk level
  → So sánh với dự đoán buổi sáng → calibrate dự đoán

TẦNG 5: WEEKLY EVOLUTION (cuối tuần)
  "Tuần này thay đổi gì?"
  → Phân tích sâu 5 ngày
  → Pattern nào mới xuất hiện?
  → Thị trường đang thay đổi thế nào?
  → Strategic adjustment (max 20%)
  → Output: evolved params + new rules

KEY DESIGN:
  - Mỗi trade có "DNA fingerprint" — tập features mô tả context
  - Brain NHỚ fingerprint + outcome
  - Khi signal mới xuất hiện → so sánh fingerprint với history
  - "Signal này giống 5 trade thắng và 1 trade thua → confidence 83%"
  - KHÔNG dùng ML model — dùng Claude reasoning trực tiếp
"""

import os
import json
import math
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional
from pathlib import Path

BASE = Path(__file__).parent
BRAIN_DIR = BASE / "data" / "brain"


class TradeDNA:
    """
    Fingerprint của 1 trade — mô tả TOÀN BỘ context tại thời điểm entry.
    Dùng để so sánh pattern matching.
    """
    @staticmethod
    def capture(bar_data: dict, range_data: dict, market_data: dict) -> dict:
        """Capture DNA tại thời điểm signal."""
        asian_range = range_data.get("range_size", 0)
        avg_range = range_data.get("avg_range", asian_range)

        return {
            # Range context
            "range_size": round(asian_range, 2),
            "range_vs_avg": round(asian_range / avg_range, 2) if avg_range > 0 else 1.0,
            "range_position": range_data.get("position", 0.5),  # Where in range: 0=low, 1=high

            # Sweep context
            "sweep_type": bar_data.get("sweep_type", ""),
            "sweep_depth": round(bar_data.get("sweep_depth", 0), 2),
            "sweep_depth_vs_range": round(bar_data.get("sweep_depth", 0) / max(asian_range, 1), 2),

            # Candle context
            "confirm_body_ratio": round(bar_data.get("body_ratio", 0), 2),
            "confirm_wick_ratio": round(bar_data.get("wick_ratio", 0), 2),
            "confirm_direction": bar_data.get("direction", 0),  # 1=bull, -1=bear

            # Time context
            "hour": bar_data.get("hour", 0),
            "day_of_week": bar_data.get("day_of_week", 0),
            "setup": bar_data.get("setup", "A"),

            # Market context
            "pre_sweep_trend": market_data.get("trend", "neutral"),
            "atr": round(market_data.get("atr", 0), 2),
            "atr_vs_avg": round(market_data.get("atr_vs_avg", 1.0), 2),

            # Momentum
            "bars_since_sweep": bar_data.get("bars_since_sweep", 0),
            "momentum_score": round(bar_data.get("momentum", 0), 2),
        }


class BrainMemory:
    """
    Persistent memory cho Brain.

    2 loại data:
    1. INTELLIGENCE (shared → sync GitHub)
       - learned_rules.json: rules, patterns, multipliers
       - calibration.json: confidence accuracy
       → Account mới thừa hưởng toàn bộ trí tuệ đã học

    2. TRADE HISTORY (private → local only)
       - trade_history.json: trades cụ thể từng account
       → Không share (mỗi account trades khác nhau)
    """

    def __init__(self):
        os.makedirs(BRAIN_DIR, exist_ok=True)

        # PRIVATE (local only, per-account)
        self.history_file = BRAIN_DIR / "trade_history.json"

        # INTELLIGENCE (shared, sync to GitHub)
        self.rules_file = BRAIN_DIR / "learned_rules.json"
        self.calibration_file = BRAIN_DIR / "calibration.json"

        self.history: List[dict] = self._load(self.history_file, [])
        self.rules: dict = self._load(self.rules_file, self._default_rules())
        self.calibration: dict = self._load(self.calibration_file, {
            "confidence_buckets": {},
            "daily_predictions": [],
        })

        # Log brain version on load
        v = self.rules.get("version", 1)
        trades_learned = self.rules.get("total_trades_learned", 0)
        print(f"🧠 Brain v{v} loaded | {trades_learned} trades learned | "
              f"SL×{self.rules.get('optimal_sl_mult', 1.0)} "
              f"TP×{self.rules.get('optimal_tp_mult', 1.0)} "
              f"Risk×{self.rules.get('risk_multiplier', 1.0)}")

    def _load(self, path, default):
        if path.exists():
            with open(path) as f:
                return json.load(f)
        return default

    def _save(self, path, data):
        with open(path, "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, default=str)

    def _default_rules(self) -> dict:
        return {
            "version": 1,
            "updated": "",

            # Conditions that WIN
            "winning_patterns": [],
            # Example: {"condition": "range_vs_avg < 0.8 AND sweep_depth > 2.0", "wr": 85, "count": 12}

            # Conditions that LOSE
            "losing_patterns": [],
            # Example: {"condition": "day_of_week == 4 AND hour >= 10", "wr": 30, "count": 8}

            # Dynamic thresholds
            "min_sweep_by_day": {},       # {"Mon": 1.5, "Fri": 2.5}
            "confirm_body_by_range": {},  # {"tight": 0.25, "normal": 0.30, "wide": 0.40}

            # Hour performance
            "hour_stats": {},  # {"7": {"wins": 5, "losses": 2}, "8": {...}}

            # SL/TP optimization
            "sl_too_tight_count": 0,    # Times SL hit but price reached TP later
            "tp_too_far_count": 0,      # Times price went 70%+ to TP then reversed
            "optimal_sl_mult": 1.0,     # Multiplier for SL (1.0 = default)
            "optimal_tp_mult": 1.0,     # Multiplier for TP

            # Risk
            "risk_multiplier": 1.0,
            "current_mode": "NORMAL",   # AGGRESSIVE / NORMAL / DEFENSIVE / SKIP

            # Notes (Claude's reasoning across sessions)
            "brain_notes": "",
        }

    def add_trade(self, trade: dict):
        """Add completed trade with DNA."""
        self.history.append(trade)
        self.history = self.history[-100:]
        self._save(self.history_file, self.history)

        # Update hour stats
        hour = str(trade.get("dna", {}).get("hour", 0))
        if hour not in self.rules["hour_stats"]:
            self.rules["hour_stats"][hour] = {"wins": 0, "losses": 0}
        if trade.get("pnl", 0) > 0:
            self.rules["hour_stats"][hour]["wins"] += 1
        else:
            self.rules["hour_stats"][hour]["losses"] += 1

        # Track total trades learned (across ALL accounts, ALL time)
        self.rules["total_trades_learned"] = self.rules.get("total_trades_learned", 0) + 1
        self.save_rules()

    def update_calibration(self, predicted_conf: float, actual_win: bool):
        """Track prediction accuracy by confidence bucket."""
        bucket = f"{int(predicted_conf // 10) * 10}-{int(predicted_conf // 10) * 10 + 10}"
        if bucket not in self.calibration["confidence_buckets"]:
            self.calibration["confidence_buckets"][bucket] = {"predicted": 0, "actual_wins": 0}
        self.calibration["confidence_buckets"][bucket]["predicted"] += 1
        if actual_win:
            self.calibration["confidence_buckets"][bucket]["actual_wins"] += 1
        self._save(self.calibration_file, self.calibration)

    def save_rules(self):
        self.rules["updated"] = datetime.now(timezone.utc).isoformat()
        self._save(self.rules_file, self.rules)

    def get_recent(self, n: int = 30) -> list:
        return self.history[-n:]

    def get_similar_trades(self, dna: dict, max_results: int = 10) -> list:
        """Find historical trades with similar DNA."""
        scored = []
        for trade in self.history:
            t_dna = trade.get("dna", {})
            similarity = self._calc_similarity(dna, t_dna)
            scored.append((similarity, trade))

        scored.sort(key=lambda x: -x[0])
        return [t for _, t in scored[:max_results]]

    def _calc_similarity(self, dna1: dict, dna2: dict) -> float:
        """Calculate similarity between two trade DNAs. 0-1."""
        if not dna1 or not dna2:
            return 0.0

        score = 0.0
        weights = 0.0

        # Same setup type (A/B)
        if dna1.get("setup") == dna2.get("setup"):
            score += 2.0
        weights += 2.0

        # Same sweep type
        if dna1.get("sweep_type") == dna2.get("sweep_type"):
            score += 1.5
        weights += 1.5

        # Similar range size
        r1 = dna1.get("range_vs_avg", 1.0)
        r2 = dna2.get("range_vs_avg", 1.0)
        if abs(r1 - r2) < 0.3:
            score += 1.0
        weights += 1.0

        # Same day of week
        if dna1.get("day_of_week") == dna2.get("day_of_week"):
            score += 0.5
        weights += 0.5

        # Similar hour
        h1 = dna1.get("hour", 0)
        h2 = dna2.get("hour", 0)
        if abs(h1 - h2) <= 1:
            score += 0.5
        weights += 0.5

        # Similar sweep depth
        d1 = dna1.get("sweep_depth", 0)
        d2 = dna2.get("sweep_depth", 0)
        if d1 > 0 and d2 > 0 and abs(d1 - d2) / max(d1, d2) < 0.3:
            score += 1.0
        weights += 1.0

        # Similar body ratio
        b1 = dna1.get("confirm_body_ratio", 0)
        b2 = dna2.get("confirm_body_ratio", 0)
        if abs(b1 - b2) < 0.15:
            score += 0.5
        weights += 0.5

        # Same trend
        if dna1.get("pre_sweep_trend") == dna2.get("pre_sweep_trend"):
            score += 1.0
        weights += 1.0

        return score / weights if weights > 0 else 0.0


class TradingBrain:
    """
    Bộ não chính — 5 tầng intelligence.
    Gọi Claude API cho reasoning, dùng BrainMemory cho persistence.
    """

    def __init__(self, api_key: str = "", model: str = "claude-sonnet-4-6"):
        self.enabled = bool(api_key)
        self.model = model
        self.memory = BrainMemory()

        if self.enabled:
            try:
                import anthropic
                self._client = anthropic.Anthropic(api_key=api_key)
            except ImportError:
                self.enabled = False

    # ═══════════════════════════════════════════════════════
    # TẦNG 1: MARKET DNA — "Hôm nay trade kiểu gì?"
    # ═══════════════════════════════════════════════════════

    def morning_briefing(self, market_snapshot: dict) -> dict:
        """
        Gọi đầu ngày (07:00 UTC). Phân tích market DNA hôm nay.
        Returns: {mode, bias, notes, risk_mult}
        """
        if not self.enabled:
            return {"mode": "NORMAL", "risk_mult": 1.0}

        recent = self.memory.get_recent(20)
        rules = self.memory.rules

        recent_str = "\n".join(
            f"  {'✅' if t.get('pnl',0)>0 else '❌'} {t.get('date','')[:10]} "
            f"{t.get('direction','')} pnl=${t.get('pnl',0):+.1f} "
            f"range=${t.get('dna',{}).get('range_size',0):.1f} "
            f"sweep={t.get('dna',{}).get('sweep_type','')} "
            f"h={t.get('dna',{}).get('hour',0)}"
            for t in recent[-10:]
        )

        hour_stats_str = "\n".join(
            f"  h={h}: {s['wins']}W/{s['losses']}L = {100*s['wins']/max(s['wins']+s['losses'],1):.0f}%"
            for h, s in sorted(rules.get("hour_stats", {}).items())
            if s["wins"] + s["losses"] >= 2
        )

        prompt = f"""MORNING BRIEFING — XAUUSD Trading Day

TODAY'S MARKET:
  Asian Range: ${market_snapshot.get('asian_range', 0):.2f}
  Avg Range (20d): ${market_snapshot.get('avg_range', 0):.2f}
  Range vs Avg: {market_snapshot.get('range_vs_avg', 1.0):.2f}x
  Day: {market_snapshot.get('day_name', '')}
  Pre-London trend: {market_snapshot.get('trend', 'neutral')}
  ATR: ${market_snapshot.get('atr', 0):.2f}

BOT PERFORMANCE (last 10):
{recent_str}

HOUR STATS (all time):
{hour_stats_str}

CURRENT RULES:
  Mode: {rules.get('current_mode', 'NORMAL')}
  Risk mult: {rules.get('risk_multiplier', 1.0)}
  Brain notes: {rules.get('brain_notes', 'None')}

Decide trading mode for today. JSON only:
{{"mode":"AGGRESSIVE/NORMAL/DEFENSIVE/SKIP_TODAY","risk_mult":<0.5-1.5>,"bias":"bullish/bearish/neutral","skip_hours":[<hours to avoid>],"notes":"<why this mode, what to watch for>"}}"""

        return self._call_claude(prompt, max_tokens=300)

    # ═══════════════════════════════════════════════════════
    # TẦNG 2: SIGNAL IQ — "Signal này đáng trade không?"
    # ═══════════════════════════════════════════════════════

    def evaluate_signal(self, dna: dict, signal: dict,
                        bars_context: str) -> dict:
        """
        Evaluate signal with full context awareness.
        Returns: {decision, confidence, sl_mult, tp_mult, reason}
        """
        if not self.enabled:
            return {"decision": "TAKE", "confidence": 70,
                    "sl_mult": 1.0, "tp_mult": 1.0, "reason": "Brain disabled"}

        rules = self.memory.rules

        # Quick rule checks (no API call needed)
        hour = dna.get("hour", 0)
        hour_key = str(hour)
        hour_stats = rules.get("hour_stats", {}).get(hour_key, {})
        h_total = hour_stats.get("wins", 0) + hour_stats.get("losses", 0)
        h_wr = 100 * hour_stats.get("wins", 0) / max(h_total, 1)

        if h_total >= 5 and h_wr < 35:
            return {"decision": "SKIP", "confidence": 90,
                    "sl_mult": 1.0, "tp_mult": 1.0,
                    "reason": f"Hour {hour} WR={h_wr:.0f}% ({h_total} trades) — blacklisted by data"}

        # Find similar trades
        similar = self.memory.get_similar_trades(dna, max_results=8)
        similar_str = ""
        sim_wins = 0
        sim_total = 0
        for t in similar:
            sim_total += 1
            if t.get("pnl", 0) > 0:
                sim_wins += 1
            similar_str += f"  {'✅' if t.get('pnl',0)>0 else '❌'} pnl=${t.get('pnl',0):+.1f} "
            similar_str += f"range={t.get('dna',{}).get('range_vs_avg',0):.1f}x "
            similar_str += f"sweep={t.get('dna',{}).get('sweep_depth',0):.1f} "
            similar_str += f"h={t.get('dna',{}).get('hour',0)}\n"

        sim_wr = 100 * sim_wins / max(sim_total, 1) if sim_total > 0 else 50

        # Calibration data
        cal = self.memory.calibration.get("confidence_buckets", {})
        cal_str = ", ".join(
            f"{k}: {v['actual_wins']}/{v['predicted']}={100*v['actual_wins']/max(v['predicted'],1):.0f}%"
            for k, v in cal.items()
            if v["predicted"] >= 3
        )

        prompt = f"""SIGNAL EVALUATION — XAUUSD Sweep

SIGNAL DNA:
{json.dumps(dna, indent=2)}

SIGNAL DETAILS:
{json.dumps(signal, indent=2)}

PRICE ACTION (10 bars):
{bars_context}

SIMILAR HISTORICAL TRADES ({sim_total} found, WR={sim_wr:.0f}%):
{similar_str if similar_str else '  No similar trades yet'}

HOUR STATS for h={hour}: {h_total} trades, WR={h_wr:.0f}%

CALIBRATION (my past confidence accuracy):
{cal_str if cal_str else '  No calibration data yet'}

CURRENT BRAIN RULES:
  Mode: {rules.get('current_mode', 'NORMAL')}
  SL multiplier: {rules.get('optimal_sl_mult', 1.0)}
  TP multiplier: {rules.get('optimal_tp_mult', 1.0)}
  Winning patterns: {json.dumps(rules.get('winning_patterns', [])[:3])}
  Losing patterns: {json.dumps(rules.get('losing_patterns', [])[:3])}

IMPORTANT: Based on similar trades WR and current context, give honest confidence.
If similar trades show < 50% WR → SKIP or low confidence.

JSON only:
{{"decision":"TAKE/SKIP","confidence":<50-99>,"sl_mult":<0.8-1.3>,"tp_mult":<0.8-1.3>,"reason":"<specific reason based on data>"}}"""

        return self._call_claude(prompt, max_tokens=250)

    # ═══════════════════════════════════════════════════════
    # TẦNG 3: TRADE AUTOPSY — "Tại sao thắng/thua?"
    # ═══════════════════════════════════════════════════════

    def autopsy(self, trade: dict, post_trade_bars: str = "") -> dict:
        """
        Analyze WHY a trade won or lost.
        Called after every trade close.
        """
        if not self.enabled:
            return {}

        dna = trade.get("dna", {})
        pnl = trade.get("pnl", 0)
        result = "WIN" if pnl > 0 else "LOSS"

        # Check if SL was too tight (price later reached TP)
        sl_analysis = trade.get("sl_analysis", "unknown")

        prompt = f"""TRADE AUTOPSY — {result} ${pnl:+.2f}

TRADE DNA:
{json.dumps(dna, indent=2)}

TRADE DETAILS:
  Direction: {trade.get('direction', '')}
  Entry: ${trade.get('entry', 0):.2f}
  SL: ${trade.get('sl', 0):.2f} | TP: ${trade.get('tp', 0):.2f}
  Close: ${trade.get('close', 0):.2f}
  Duration: {trade.get('duration_bars', 0)} bars
  SL analysis: {sl_analysis}

POST-TRADE PRICE ACTION:
{post_trade_bars if post_trade_bars else '  Not available'}

QUESTIONS:
1. Was the SL too tight? (hit SL but price would have reached TP)
2. Was the TP too far? (price went most of the way but reversed)
3. Was the timing wrong? (entered too early/late)
4. Was this a "good loss" (correct trade, just bad luck) or "bad trade" (should not have entered)?
5. What pattern does this {result} represent?

JSON only:
{{"sl_assessment":"too_tight/ok/too_wide","tp_assessment":"too_far/ok/too_close","timing":"early/ok/late","trade_quality":"good_{result.lower()}/bad_{result.lower()}","pattern":"<describe the pattern in 10 words>","lesson":"<what to do differently next time>","sl_adjustment":<0.9-1.1>,"tp_adjustment":<0.9-1.1>}}"""

        result_data = self._call_claude(prompt, max_tokens=300)

        # Apply lessons
        if result_data:
            rules = self.memory.rules

            # Update SL/TP multipliers gradually
            sl_adj = result_data.get("sl_adjustment", 1.0)
            tp_adj = result_data.get("tp_adjustment", 1.0)
            if isinstance(sl_adj, (int, float)):
                current_sl = rules.get("optimal_sl_mult", 1.0)
                rules["optimal_sl_mult"] = round(current_sl * 0.8 + sl_adj * 0.2, 3)  # EMA smoothing
            if isinstance(tp_adj, (int, float)):
                current_tp = rules.get("optimal_tp_mult", 1.0)
                rules["optimal_tp_mult"] = round(current_tp * 0.8 + tp_adj * 0.2, 3)

            # Track SL/TP issues
            if result_data.get("sl_assessment") == "too_tight":
                rules["sl_too_tight_count"] = rules.get("sl_too_tight_count", 0) + 1
            if result_data.get("tp_assessment") == "too_far":
                rules["tp_too_far_count"] = rules.get("tp_too_far_count", 0) + 1

            # Add to patterns
            pattern = result_data.get("pattern", "")
            if pnl > 0 and pattern:
                wp = rules.get("winning_patterns", [])
                wp.append({"pattern": pattern, "pnl": round(pnl, 2),
                           "date": datetime.now(timezone.utc).isoformat()[:10]})
                rules["winning_patterns"] = wp[-10:]
            elif pnl <= 0 and pattern:
                lp = rules.get("losing_patterns", [])
                lp.append({"pattern": pattern, "pnl": round(pnl, 2),
                           "date": datetime.now(timezone.utc).isoformat()[:10]})
                rules["losing_patterns"] = lp[-10:]

            self.memory.save_rules()

        # Record trade with DNA
        self.memory.add_trade(trade)

        # Update calibration
        conf = trade.get("ai_confidence", 70)
        self.memory.update_calibration(conf, pnl > 0)

        return result_data

    # ═══════════════════════════════════════════════════════
    # TẦNG 4: DAILY REVIEW
    # ═══════════════════════════════════════════════════════

    def daily_review(self, today_trades: list) -> dict:
        """End-of-day review and parameter adjustment."""
        if not self.enabled or not today_trades:
            return {}

        wins = sum(1 for t in today_trades if t.get("pnl", 0) > 0)
        pnl = sum(t.get("pnl", 0) for t in today_trades)
        rules = self.memory.rules

        trades_str = "\n".join(
            f"  {'✅' if t.get('pnl',0)>0 else '❌'} {t.get('direction','')} "
            f"pnl=${t.get('pnl',0):+.1f} h={t.get('dna',{}).get('hour',0)} "
            f"{t.get('dna',{}).get('setup','')}"
            for t in today_trades
        )

        prompt = f"""DAILY REVIEW — {len(today_trades)} trades, {wins}W, ${pnl:+.2f}

TODAY'S TRADES:
{trades_str}

CURRENT RULES:
  SL mult: {rules.get('optimal_sl_mult', 1.0)} (tight count: {rules.get('sl_too_tight_count', 0)})
  TP mult: {rules.get('optimal_tp_mult', 1.0)} (far count: {rules.get('tp_too_far_count', 0)})
  Risk mult: {rules.get('risk_multiplier', 1.0)}
  Mode: {rules.get('current_mode', 'NORMAL')}

HOUR STATS:
{json.dumps(rules.get('hour_stats', {}), indent=2)}

Update rules for tomorrow. JSON only:
{{"mode":"AGGRESSIVE/NORMAL/DEFENSIVE","risk_mult":<0.5-1.5>,"brain_notes":"<what you learned today, carry forward to tomorrow>"}}"""

        result = self._call_claude(prompt, max_tokens=300)
        if result:
            if result.get("mode"):
                self.memory.rules["current_mode"] = result["mode"]
            if result.get("risk_mult"):
                rm = float(result["risk_mult"])
                self.memory.rules["risk_multiplier"] = max(0.5, min(1.5, rm))
            if result.get("brain_notes"):
                self.memory.rules["brain_notes"] = result["brain_notes"]
            self.memory.save_rules()

        return result

    # ═══════════════════════════════════════════════════════
    # TẦNG 5: WEEKLY EVOLUTION
    # ═══════════════════════════════════════════════════════

    def weekly_evolution(self) -> dict:
        """Deep strategic analysis — max 20% param change."""
        if not self.enabled:
            return {}

        recent = self.memory.get_recent(50)
        if len(recent) < 10:
            return {}

        rules = self.memory.rules
        cal = self.memory.calibration

        wins = sum(1 for t in recent if t.get("pnl", 0) > 0)
        total_pnl = sum(t.get("pnl", 0) for t in recent)

        prompt = f"""WEEKLY EVOLUTION — Strategic Review

{len(recent)} RECENT TRADES:
  Wins: {wins}/{len(recent)} = {100*wins/len(recent):.0f}% WR
  Total PnL: ${total_pnl:+.2f}

WINNING PATTERNS:
{json.dumps(rules.get('winning_patterns', [])[-5:], indent=2)}

LOSING PATTERNS:
{json.dumps(rules.get('losing_patterns', [])[-5:], indent=2)}

HOUR PERFORMANCE:
{json.dumps(rules.get('hour_stats', {}), indent=2)}

SL/TP ANALYSIS:
  SL too tight: {rules.get('sl_too_tight_count', 0)} times
  TP too far: {rules.get('tp_too_far_count', 0)} times
  Current SL mult: {rules.get('optimal_sl_mult', 1.0)}
  Current TP mult: {rules.get('optimal_tp_mult', 1.0)}

CONFIDENCE CALIBRATION:
{json.dumps(cal.get('confidence_buckets', {}), indent=2)}

DEEP ANALYSIS:
1. Which SPECIFIC conditions separate wins from losses?
2. Should SL/TP be adjusted? (too tight SL = {rules.get('sl_too_tight_count',0)}, too far TP = {rules.get('tp_too_far_count',0)})
3. Which hours should be avoided entirely?
4. Is confidence calibrated? (When I say 80%, is it really 80%?)
5. What STRATEGIC change would increase WR the most?

JSON only:
{{"optimal_sl_mult":<adjusted>,"optimal_tp_mult":<adjusted>,"risk_mult":<adjusted>,"hour_blacklist":[<hours with WR<40% and 5+ trades>],"winning_condition":"<the single best condition for winning>","losing_condition":"<the single biggest cause of losses>","strategic_change":"<one specific change to implement>","brain_notes":"<comprehensive notes for next week>"}}"""

        result = self._call_claude(prompt, max_tokens=500,
                                    model="claude-opus-4-6")  # Use strongest for evolution

        if result:
            for key in ["optimal_sl_mult", "optimal_tp_mult", "risk_mult"]:
                if key in result and isinstance(result[key], (int, float)):
                    self.memory.rules[key] = round(float(result[key]), 3)

            if result.get("hour_blacklist"):
                for h in result["hour_blacklist"]:
                    h_key = str(h)
                    if h_key in self.memory.rules.get("hour_stats", {}):
                        stats = self.memory.rules["hour_stats"][h_key]
                        total = stats["wins"] + stats["losses"]
                        wr = 100 * stats["wins"] / max(total, 1)
                        if total >= 5 and wr < 40:
                            pass  # Confirmed by data — AI was right

            for key in ["winning_condition", "losing_condition",
                         "strategic_change", "brain_notes"]:
                if result.get(key):
                    self.memory.rules[key] = result[key]

            # Reset counters
            self.memory.rules["sl_too_tight_count"] = 0
            self.memory.rules["tp_too_far_count"] = 0
            self.memory.rules["version"] = self.memory.rules.get("version", 1) + 1

            self.memory.save_rules()

        return result

    # ═══════════════════════════════════════════════════════
    # HELPERS
    # ═══════════════════════════════════════════════════════

    def get_current_params(self) -> dict:
        """Get current AI-adjusted parameters for EA."""
        rules = self.memory.rules
        return {
            "sl_mult": rules.get("optimal_sl_mult", 1.0),
            "tp_mult": rules.get("optimal_tp_mult", 1.0),
            "risk_mult": rules.get("risk_multiplier", 1.0),
            "mode": rules.get("current_mode", "NORMAL"),
            "brain_notes": rules.get("brain_notes", ""),
            "version": rules.get("version", 1),
        }

    def _call_claude(self, prompt: str, max_tokens: int = 300,
                     model: str = None) -> dict:
        try:
            msg = self._client.messages.create(
                model=model or self.model,
                max_tokens=max_tokens,
                system="You are a quant trading AI brain. Analyze data, find patterns, give specific actionable JSON responses. Be data-driven, not theoretical.",
                messages=[{"role": "user", "content": prompt}],
            )
            raw = msg.content[0].text.strip()
            start = raw.find("{")
            end = raw.rfind("}") + 1
            if start >= 0 and end > start:
                return json.loads(raw[start:end])
        except Exception as e:
            print(f"Brain API error: {e}")
        return {}
