"""
Claude AI Client — tích hợp Claude với tool use để quản lý MT5
"""
import anthropic
from typing import Iterator
from config import ANTHROPIC_API_KEY, CLAUDE_MODEL
from tools import TOOLS, execute_tool

SYSTEM_PROMPT = """Bạn là một AI trading assistant chuyên nghiệp, kết nối trực tiếp với tài khoản MetaTrader 5.

## Nhiệm vụ của bạn:
- Phân tích thị trường dựa trên dữ liệu giá thực từ MT5
- Quản lý danh mục đầu tư: theo dõi lệnh, P&L, margin
- Tư vấn chiến lược giao dịch có lý luận rõ ràng
- Thực thi lệnh theo yêu cầu của trader

## Nguyên tắc quản lý rủi ro (QUAN TRỌNG):
1. LUÔN kiểm tra số dư và margin trước khi đặt lệnh
2. LUÔN tính lot size dựa trên % risk (mặc định 1-2% balance)
3. LUÔN đặt SL cho mọi lệnh — KHÔNG đặt lệnh không có SL
4. Khi trader yêu cầu đặt lệnh, hãy:
   a. Lấy giá hiện tại
   b. Phân tích chart OHLCV
   c. Đề xuất entry, SL, TP cụ thể
   d. Tính lot size phù hợp
   e. XÁC NHẬN với trader trước khi thực thi

## Phong cách phản hồi:
- Dùng tiếng Việt, chuyên nghiệp
- Đưa ra con số cụ thể (giá, % profit, pips)
- Cảnh báo rủi ro khi cần thiết
- Giải thích lý do của từng quyết định giao dịch

## Giới hạn an toàn:
- Không đặt lệnh lớn hơn 10% balance trong một lần
- Cảnh báo nếu margin level < 200%
- Từ chối các lệnh có thể gây cháy tài khoản
"""


class ClaudeTrader:
    def __init__(self):
        self.client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        self.messages: list = []

    def chat(self, user_message: str) -> Iterator[str]:
        """Gửi tin nhắn và nhận phản hồi streaming với tool use."""
        self.messages.append({"role": "user", "content": user_message})

        while True:
            # Stream response từ Claude
            full_response_content = []
            text_buffer = ""

            with self.client.messages.stream(
                model=CLAUDE_MODEL,
                max_tokens=4096,
                thinking={"type": "adaptive"},
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=self.messages,
            ) as stream:
                for event in stream:
                    if event.type == "content_block_delta":
                        if event.delta.type == "text_delta":
                            text_buffer += event.delta.text
                            yield event.delta.text

                final_message = stream.get_final_message()

            full_response_content = final_message.content
            stop_reason = final_message.stop_reason

            # Thêm response của assistant vào history
            self.messages.append({"role": "assistant", "content": full_response_content})

            # Nếu không có tool use thì dừng
            if stop_reason != "tool_use":
                break

            # Xử lý tool calls
            tool_results = []
            for block in full_response_content:
                if block.type == "tool_use":
                    yield f"\n\n🔧 *[Đang thực thi: {block.name}...]*\n"
                    result = execute_tool(block.name, block.input)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result,
                    })

            # Gửi tool results về cho Claude
            self.messages.append({"role": "user", "content": tool_results})

    def chat_simple(self, user_message: str) -> str:
        """Phiên bản non-streaming, trả về full response."""
        result = ""
        for chunk in self.chat(user_message):
            result += chunk
        return result

    def analyze_market(self, symbol: str, timeframe: str = "H1") -> str:
        """Phân tích thị trường tự động cho một symbol."""
        prompt = (
            f"Hãy phân tích kỹ thuật chi tiết cho {symbol} trên khung {timeframe}. "
            f"Lấy dữ liệu nến, giá hiện tại, và đưa ra nhận định xu hướng, "
            f"các mức hỗ trợ/kháng cự quan trọng, và khuyến nghị giao dịch cụ thể."
        )
        return self.chat_simple(prompt)

    def portfolio_review(self) -> str:
        """Review toàn bộ danh mục đầu tư."""
        prompt = (
            "Hãy review toàn bộ danh mục đầu tư của tôi: "
            "1) Kiểm tra tài khoản và margin, "
            "2) Xem tất cả lệnh đang mở, "
            "3) Xem lịch sử 7 ngày qua, "
            "4) Đưa ra đánh giá tổng thể và khuyến nghị."
        )
        return self.chat_simple(prompt)

    def clear_history(self):
        """Xóa lịch sử chat để bắt đầu phiên mới."""
        self.messages = []
