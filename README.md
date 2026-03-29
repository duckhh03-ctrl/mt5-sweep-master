# MT5 Claude Trading Bot

Bot giao dịch MetaTrader 5 được điều khiển bởi Claude Opus 4.6 AI.

## Tính năng

- **Chat tự nhiên** để quản lý bot (tiếng Việt)
- **Phân tích kỹ thuật** tự động từ dữ liệu nến MT5
- **Thực thi lệnh** BUY/SELL/pending orders với xác nhận
- **Quản lý rủi ro** tự động: tính lot size, cảnh báo margin
- **Review danh mục** và lịch sử giao dịch

## Cài đặt

```bash
cd mt5-claude-bot
pip install -r requirements.txt
cp .env.example .env
# Điền ANTHROPIC_API_KEY vào .env
```

## Yêu cầu

- MetaTrader5 terminal đang chạy trên Windows/Mac
- Python 3.8+
- API key từ console.anthropic.com

## Chạy bot

```bash
python main.py
```

## Ví dụ lệnh chat

```
Bạn: Tài khoản tôi đang thế nào?
Bạn: Phân tích XAUUSD H1 và đề xuất trade
Bạn: Mua 0.1 lot XAUUSD, SL 50 điểm
Bạn: Đóng tất cả lệnh đang lỗ
Bạn: /analyze EURUSD H4
Bạn: /review
```

## Lệnh nhanh

| Lệnh | Mô tả |
|------|-------|
| `/analyze [symbol] [tf]` | Phân tích kỹ thuật |
| `/review` | Review toàn bộ danh mục |
| `/status` | Trạng thái tài khoản nhanh |
| `/clear` | Xóa lịch sử chat |
| `/exit` | Thoát |

## Cấu trúc dự án

```
mt5-claude-bot/
├── main.py           # Entry point, interactive chat UI
├── claude_client.py  # Claude AI integration với tool use
├── tools.py          # Tool definitions và executor
├── mt5_client.py     # MT5 operations (giá, lệnh, tài khoản)
├── config.py         # Cấu hình từ .env
└── requirements.txt
```

## Lưu ý bảo mật

- Bot chỉ đặt lệnh sau khi bạn xác nhận
- Luôn đặt SL — bot sẽ từ chối lệnh không có SL
- Magic number `BOT_MAGIC` giúp phân biệt lệnh bot với lệnh tay
