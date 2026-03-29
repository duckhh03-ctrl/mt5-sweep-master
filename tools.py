"""
Tool definitions cho Claude AI — mỗi tool tương ứng với một hành động MT5
"""
import json
import mt5_client as mt5


TOOLS = [
    {
        "name": "get_account_info",
        "description": "Lấy thông tin tài khoản giao dịch: số dư, equity, margin, profit/loss hiện tại.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_price",
        "description": "Lấy giá bid/ask hiện tại của một symbol (ví dụ: XAUUSD, EURUSD, BTCUSD).",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Symbol cần lấy giá, ví dụ: XAUUSD"}
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_ohlcv",
        "description": "Lấy dữ liệu nến OHLCV để phân tích kỹ thuật. Trả về 10 nến gần nhất.",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Symbol, ví dụ: XAUUSD"},
                "timeframe": {
                    "type": "string",
                    "enum": ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1"],
                    "description": "Khung thời gian nến",
                },
                "count": {
                    "type": "integer",
                    "description": "Số nến cần lấy (mặc định 50, tối đa 200)",
                    "default": 50,
                },
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_positions",
        "description": "Xem tất cả lệnh đang mở, bao gồm profit/loss, SL, TP.",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Lọc theo symbol (tùy chọn, để trống = tất cả)",
                }
            },
            "required": [],
        },
    },
    {
        "name": "get_orders",
        "description": "Xem danh sách lệnh pending (Buy Limit, Sell Limit, Buy Stop, Sell Stop).",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Lọc theo symbol (tùy chọn)"}
            },
            "required": [],
        },
    },
    {
        "name": "place_order",
        "description": (
            "Đặt lệnh giao dịch mua/bán. "
            "Dùng BUY/SELL cho lệnh market, BUY_LIMIT/SELL_LIMIT/BUY_STOP/SELL_STOP cho lệnh pending. "
            "LUÔN tính toán SL/TP hợp lý trước khi đặt lệnh. "
            "Chỉ đặt lệnh khi người dùng XÁC NHẬN rõ ràng."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Symbol giao dịch"},
                "order_type": {
                    "type": "string",
                    "enum": ["BUY", "SELL", "BUY_LIMIT", "SELL_LIMIT", "BUY_STOP", "SELL_STOP"],
                },
                "volume": {"type": "number", "description": "Khối lượng lot"},
                "price": {"type": "number", "description": "Giá đặt lệnh (chỉ cần cho lệnh pending)"},
                "sl": {"type": "number", "description": "Stop Loss"},
                "tp": {"type": "number", "description": "Take Profit"},
                "comment": {"type": "string", "description": "Ghi chú lệnh", "default": "Claude Bot"},
            },
            "required": ["symbol", "order_type", "volume"],
        },
    },
    {
        "name": "close_position",
        "description": "Đóng một lệnh đang mở theo ticket number.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ticket": {"type": "integer", "description": "Ticket number của lệnh"},
                "volume": {"type": "number", "description": "Khối lượng đóng (tùy chọn, mặc định = toàn bộ)"},
            },
            "required": ["ticket"],
        },
    },
    {
        "name": "close_all_positions",
        "description": "Đóng tất cả lệnh đang mở. Dùng khi cần thoát khỏi thị trường ngay lập tức.",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "Chỉ đóng lệnh của symbol này (tùy chọn)"}
            },
            "required": [],
        },
    },
    {
        "name": "modify_position",
        "description": "Sửa SL/TP của lệnh đang mở.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ticket": {"type": "integer", "description": "Ticket number"},
                "sl": {"type": "number", "description": "Stop Loss mới"},
                "tp": {"type": "number", "description": "Take Profit mới"},
            },
            "required": ["ticket"],
        },
    },
    {
        "name": "get_trade_history",
        "description": "Xem lịch sử giao dịch và tổng profit/loss trong N ngày gần đây.",
        "input_schema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "Số ngày cần xem (mặc định 7)", "default": 7}
            },
            "required": [],
        },
    },
    {
        "name": "calculate_lot_size",
        "description": "Tính lot size tối ưu dựa trên % risk và số điểm SL. Dùng trước khi đặt lệnh.",
        "input_schema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "risk_pct": {"type": "number", "description": "% risk so với balance (ví dụ: 1.5 = 1.5%)"},
                "sl_points": {"type": "number", "description": "Số điểm (points) của Stop Loss"},
            },
            "required": ["symbol", "risk_pct", "sl_points"],
        },
    },
]


def execute_tool(name: str, tool_input: dict) -> str:
    """Thực thi tool và trả về kết quả dạng JSON string."""
    try:
        if name == "get_account_info":
            result = mt5.get_account_info()
        elif name == "get_price":
            result = mt5.get_price(tool_input["symbol"])
        elif name == "get_ohlcv":
            result = mt5.get_ohlcv(
                tool_input["symbol"],
                tool_input.get("timeframe", "H1"),
                tool_input.get("count", 50),
            )
        elif name == "get_positions":
            result = mt5.get_positions(tool_input.get("symbol"))
        elif name == "get_orders":
            result = mt5.get_orders(tool_input.get("symbol"))
        elif name == "place_order":
            result = mt5.place_order(
                symbol=tool_input["symbol"],
                order_type=tool_input["order_type"],
                volume=tool_input["volume"],
                price=tool_input.get("price"),
                sl=tool_input.get("sl"),
                tp=tool_input.get("tp"),
                comment=tool_input.get("comment", "Claude Bot"),
            )
        elif name == "close_position":
            result = mt5.close_position(
                ticket=tool_input["ticket"],
                volume=tool_input.get("volume"),
            )
        elif name == "close_all_positions":
            result = mt5.close_all_positions(tool_input.get("symbol"))
        elif name == "modify_position":
            result = mt5.modify_position(
                ticket=tool_input["ticket"],
                sl=tool_input.get("sl"),
                tp=tool_input.get("tp"),
            )
        elif name == "get_trade_history":
            result = mt5.get_trade_history(tool_input.get("days", 7))
        elif name == "calculate_lot_size":
            result = mt5.calculate_lot_size(
                symbol=tool_input["symbol"],
                risk_pct=tool_input["risk_pct"],
                sl_points=tool_input["sl_points"],
            )
        else:
            result = {"error": f"Tool không tồn tại: {name}"}
    except Exception as e:
        result = {"error": f"Lỗi thực thi tool {name}: {str(e)}"}

    return json.dumps(result, ensure_ascii=False, default=str)
