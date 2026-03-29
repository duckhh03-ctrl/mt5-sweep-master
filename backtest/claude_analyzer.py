"""
Claude Analyzer — Claude AI phân tích kết quả backtest và đề xuất cải tiến
"""
import json
import anthropic
from typing import List, Optional, Iterator
from config import ANTHROPIC_API_KEY, CLAUDE_MODEL
from .metrics import PerformanceMetrics
from .optimizer import OptimizeResult, StrategyOptimizer


ANALYSIS_SYSTEM = """Bạn là chuyên gia phân tích chiến lược giao dịch và quant trader.
Nhiệm vụ của bạn là phân tích kết quả backtest và đưa ra nhận xét chuyên sâu.

Khi phân tích, hãy xem xét:
1. **Hiệu suất tổng thể**: Return, drawdown, risk-adjusted return
2. **Chất lượng lệnh**: Win rate, profit factor, R:R ratio
3. **Rủi ro**: Max drawdown, chuỗi thua, volatility
4. **Tính nhất quán**: So sánh BUY vs SELL, phân bố profit
5. **Điểm yếu**: Những vấn đề cần khắc phục
6. **Đề xuất cụ thể**: Cách cải thiện chiến lược

Trả lời bằng tiếng Việt, chuyên nghiệp, dùng số liệu cụ thể."""


class ClaudeBacktestAnalyzer:

    def __init__(self):
        self.client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        self.conversation: list = []

    def analyze(self, metrics: PerformanceMetrics, strategy_name: str = "Strategy") -> Iterator[str]:
        """Stream phân tích chiến lược từ Claude."""
        metrics_json = json.dumps(metrics.to_dict(), ensure_ascii=False, indent=2)

        prompt = f"""Hãy phân tích chi tiết kết quả backtest của chiến lược **{strategy_name}**:

```json
{metrics_json}
```

Đưa ra:
1. Đánh giá tổng thể (điểm mạnh/yếu)
2. Các chỉ số đáng lo ngại
3. So sánh với benchmark (ví dụ: Profit Factor tốt > 1.5, Win Rate > 45%, Drawdown < 20%)
4. Đề xuất cải tiến cụ thể (tham số, logic entry/exit, quản lý vốn)
5. Kết luận: Chiến lược này có nên trade live không?"""

        self.conversation.append({"role": "user", "content": prompt})

        with self.client.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=3000,
            thinking={"type": "adaptive"},
            system=ANALYSIS_SYSTEM,
            messages=self.conversation,
        ) as stream:
            full_text = ""
            for event in stream:
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    full_text += event.delta.text
                    yield event.delta.text

            final = stream.get_final_message()

        self.conversation.append({"role": "assistant", "content": final.content})

    def compare_strategies(
        self,
        results: List[dict],
        context: str = "",
    ) -> Iterator[str]:
        """So sánh nhiều chiến lược và chọn chiến lược tốt nhất."""
        results_json = json.dumps(results, ensure_ascii=False, indent=2)

        prompt = f"""So sánh {len(results)} chiến lược giao dịch sau đây và xếp hạng từ tốt nhất đến tệ nhất:

```json
{results_json}
```

{context}

Hãy:
1. Xếp hạng và giải thích lý do
2. Chỉ ra ưu/nhược điểm của từng chiến lược
3. Đề xuất chiến lược nào phù hợp nhất để trade live
4. Nếu kết hợp các chiến lược (portfolio), nên kết hợp thế nào?"""

        self.conversation.append({"role": "user", "content": prompt})

        with self.client.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=3000,
            thinking={"type": "adaptive"},
            system=ANALYSIS_SYSTEM,
            messages=self.conversation,
        ) as stream:
            full_text = ""
            for event in stream:
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    full_text += event.delta.text
                    yield event.delta.text

            final = stream.get_final_message()

        self.conversation.append({"role": "assistant", "content": final.content})

    def suggest_improvements(self, metrics: PerformanceMetrics) -> Iterator[str]:
        """Đề xuất cải tiến chiến lược dựa trên kết quả backtest."""
        prompt = f"""Dựa trên kết quả backtest:
- Win Rate: {metrics.win_rate:.1f}%
- Profit Factor: {metrics.profit_factor:.2f}
- Max Drawdown: {metrics.max_drawdown_pct:.1f}%
- Sharpe: {metrics.sharpe_ratio:.2f}
- Chuỗi thua dài nhất: {metrics.max_consecutive_losses}
- R:R ratio: {metrics.reward_risk:.2f}

Đề xuất **5 cải tiến cụ thể và có thể triển khai ngay** để cải thiện hiệu suất.
Mỗi cải tiến phải kèm theo:
- Lý do tại sao nó sẽ hiệu quả
- Cách triển khai (code/logic cụ thể)
- Rủi ro có thể phát sinh"""

        self.conversation.append({"role": "user", "content": prompt})

        with self.client.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=2500,
            thinking={"type": "adaptive"},
            system=ANALYSIS_SYSTEM,
            messages=self.conversation,
        ) as stream:
            for event in stream:
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    yield event.delta.text

            final = stream.get_final_message()

        self.conversation.append({"role": "assistant", "content": final.content})

    def analyze_optimize_results(
        self,
        top_results: List[OptimizeResult],
        strategy_name: str,
    ) -> Iterator[str]:
        """Phân tích kết quả optimization và đề xuất bộ tham số tốt nhất."""
        results_data = []
        for i, r in enumerate(top_results[:10]):
            results_data.append({
                "rank": i + 1,
                "params": r.params,
                "score": round(r.score, 4),
                "metrics": {
                    "net_profit": round(r.metrics.net_profit, 2),
                    "win_rate": round(r.metrics.win_rate, 1),
                    "profit_factor": round(r.metrics.profit_factor, 2),
                    "max_drawdown_pct": r.metrics.max_drawdown_pct,
                    "sharpe": r.metrics.sharpe_ratio,
                    "total_trades": r.metrics.total_trades,
                },
            })

        prompt = f"""Tôi vừa chạy optimization cho chiến lược **{strategy_name}** và có top {len(results_data)} kết quả:

```json
{json.dumps(results_data, ensure_ascii=False, indent=2)}
```

Hãy phân tích:
1. Bộ tham số nào nên dùng cho live trading? (Không nhất thiết phải là #1)
2. Có dấu hiệu overfitting không?
3. Tham số nào ảnh hưởng nhiều nhất đến hiệu suất?
4. Đề xuất range tham số an toàn cho walk-forward test"""

        self.conversation.append({"role": "user", "content": prompt})

        with self.client.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=2000,
            thinking={"type": "adaptive"},
            system=ANALYSIS_SYSTEM,
            messages=self.conversation,
        ) as stream:
            for event in stream:
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    yield event.delta.text

            final = stream.get_final_message()

        self.conversation.append({"role": "assistant", "content": final.content})

    def chat(self, message: str) -> Iterator[str]:
        """Chat tự do với Claude về backtest."""
        self.conversation.append({"role": "user", "content": message})

        with self.client.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=2000,
            thinking={"type": "adaptive"},
            system=ANALYSIS_SYSTEM,
            messages=self.conversation,
        ) as stream:
            for event in stream:
                if event.type == "content_block_delta" and event.delta.type == "text_delta":
                    yield event.delta.text

            final = stream.get_final_message()

        self.conversation.append({"role": "assistant", "content": final.content})

    def clear(self):
        self.conversation = []
