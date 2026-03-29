"""
ML Advisor — Claude phân tích trade log, gợi ý điều chỉnh params
=================================================================
Gọi Claude API sau mỗi N lệnh đóng.
Trả về JSON:  param_updates, filter_hour_blacklist, filter_min_wick, notes
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

try:
    import anthropic
    from config import ANTHROPIC_API_KEY, CLAUDE_MODEL
    _HAS_ANTHROPIC = True
except Exception:
    _HAS_ANTHROPIC = False


SYSTEM = """Bạn là quant trader chuyên tối ưu chiến lược BOS+Fibonacci+VWAP trên XAUUSD H1.

Nhiệm vụ: Phân tích trade log (features + kết quả), tìm pattern phân biệt win/loss,
đề xuất điều chỉnh tham số để tăng winrate và profit factor.

QUAN TRỌNG: Trả lời CHÍNH XÁC bằng JSON hợp lệ, không thêm text bên ngoài JSON.
Format bắt buộc:
{
  "param_updates": {
    "wick_ratio": <float 0.25-0.55>,
    "body_min": <float 0.10-0.35>,
    "min_rr": <float 0.8-2.0>,
    "sl_buf": <float 0.15-0.50>,
    "session_start": <int 0-12>,
    "session_end": <int 14-23>,
    "cooldown": <int 2-8>
  },
  "filter_hour_blacklist": [<list of hours 0-23 với WR thấp>],
  "filter_min_wick": <float — ngưỡng wick tối thiểu mới>,
  "notes": "<1-2 câu giải thích ngắn>"
}

Chỉ thay đổi tham số CẦN THIẾT dựa trên dữ liệu thực.
Không thay đổi quá 20% so với giá trị hiện tại mỗi lần update.
Ưu tiên: tăng WR > tăng PF > giảm DD."""


class MLAdvisor:
    """
    Học máy từ trade history dùng Claude API.
    Mỗi lần gọi learn() = 1 API call → trả về param suggestions.
    """

    def __init__(self, model: str = None, verbose: bool = True):
        if not _HAS_ANTHROPIC:
            raise RuntimeError("anthropic package chưa cài hoặc config thiếu API key")
        self.client  = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        self.model   = model or "claude-haiku-4-5-20251001"   # nhanh + rẻ
        self.verbose = verbose
        self.call_count = 0

    def learn(self, trade_log: list, current_params: dict) -> dict:
        """
        Phân tích trade_log, trả về dict gợi ý.
        trade_log: list of feature dicts (xem ms_fib_vwap_strategy._log_entry_features)
        current_params: dict params hiện tại của strategy
        """
        if not trade_log:
            return {}

        wins   = [t for t in trade_log if t.get('result') == 'win']
        losses = [t for t in trade_log if t.get('result') == 'loss']
        n      = len(trade_log)
        wr     = len(wins) / n * 100 if n else 0

        # Hour stats
        hour_stats = {}
        for t in trade_log:
            h = t.get('hour', 0)
            if h not in hour_stats:
                hour_stats[h] = {'w': 0, 'l': 0}
            if t.get('result') == 'win':
                hour_stats[h]['w'] += 1
            else:
                hour_stats[h]['l'] += 1

        bad_hours = [
            h for h, s in hour_stats.items()
            if (s['w'] + s['l']) >= 3 and s['w'] / (s['w'] + s['l']) < 0.30
        ]

        # Wick ratio stats
        win_wick  = [t.get('wick_up_r', 0) + t.get('wick_dn_r', 0) for t in wins]
        loss_wick = [t.get('wick_up_r', 0) + t.get('wick_dn_r', 0) for t in losses]
        avg_win_wick  = sum(win_wick) / len(win_wick)   if win_wick  else 0
        avg_loss_wick = sum(loss_wick) / len(loss_wick) if loss_wick else 0

        summary = {
            "total": n,
            "win_rate_pct": round(wr, 1),
            "wins": len(wins),
            "losses": len(losses),
            "avg_win_wick":  round(avg_win_wick, 3),
            "avg_loss_wick": round(avg_loss_wick, 3),
            "bad_hours_detected": bad_hours,
            "hour_breakdown": {
                str(h): f"{s['w']}W/{s['l']}L"
                for h, s in sorted(hour_stats.items())
            },
        }

        recent = trade_log[-30:]  # gửi 30 lệnh gần nhất

        prompt = f"""Phân tích {n} lệnh BOS+Fib+VWAP XAUUSD H1:

THỐNG KÊ:
{json.dumps(summary, ensure_ascii=False, indent=2)}

PARAMS HIỆN TẠI:
{json.dumps(current_params, ensure_ascii=False, indent=2)}

30 LỆNH GẦN NHẤT:
{json.dumps(recent, ensure_ascii=False, indent=2)}

Trả về JSON điều chỉnh params để tăng win rate (hiện {wr:.0f}%)."""

        try:
            self.call_count += 1
            if self.verbose:
                print(f"\n  🤖  Claude ML #{self.call_count}: phân tích {n} lệnh (WR={wr:.0f}%)...", flush=True)

            resp = self.client.messages.create(
                model=self.model,
                max_tokens=600,
                system=SYSTEM,
                messages=[{"role": "user", "content": prompt}],
            )
            text = resp.content[0].text.strip()

            # Extract JSON
            m = re.search(r'\{[\s\S]*\}', text)
            if m:
                result = json.loads(m.group())
                if self.verbose:
                    notes = result.get('notes', '')
                    bl    = result.get('filter_hour_blacklist', [])
                    pu    = result.get('param_updates', {})
                    print(f"     → {notes}")
                    if bl:
                        print(f"     → Blacklist hours: {bl}")
                    if pu:
                        print(f"     → Params: {pu}")
                return result
            else:
                if self.verbose:
                    print(f"     ⚠️  Claude trả về text không parse được: {text[:100]}")
                return {}

        except Exception as e:
            if self.verbose:
                print(f"     ⚠️  ML advisor lỗi: {e}")
            return {}
