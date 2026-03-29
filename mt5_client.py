"""
MT5 Client — kết nối MetaTrader5 và thực thi lệnh giao dịch
"""
import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime
from typing import Optional
from config import MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, BOT_MAGIC


def connect(login: int = MT5_LOGIN, password: str = MT5_PASSWORD, server: str = MT5_SERVER) -> dict:
    """Kết nối đến MT5 terminal."""
    if not mt5.initialize():
        return {"success": False, "error": mt5.last_error()}

    # Nếu có thông tin đăng nhập thì login
    if login and password and server:
        if not mt5.login(login, password=password, server=server):
            return {"success": False, "error": mt5.last_error()}

    info = mt5.terminal_info()
    account = mt5.account_info()
    return {
        "success": True,
        "terminal": info.name if info else "Unknown",
        "account": account.login if account else 0,
        "broker": account.company if account else "Unknown",
        "currency": account.currency if account else "USD",
    }


def disconnect():
    mt5.shutdown()


def get_account_info() -> dict:
    """Thông tin tài khoản."""
    acc = mt5.account_info()
    if acc is None:
        return {"error": str(mt5.last_error())}
    return {
        "login": acc.login,
        "balance": acc.balance,
        "equity": acc.equity,
        "margin": acc.margin,
        "free_margin": acc.margin_free,
        "margin_level": round(acc.margin_level, 2) if acc.margin_level else 0,
        "profit": round(acc.profit, 2),
        "currency": acc.currency,
        "leverage": acc.leverage,
    }


def get_price(symbol: str) -> dict:
    """Lấy giá hiện tại của symbol."""
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        return {"error": f"Không tìm thấy symbol {symbol}"}
    return {
        "symbol": symbol,
        "bid": tick.bid,
        "ask": tick.ask,
        "spread": round((tick.ask - tick.bid) * 10000, 1),  # points
        "time": datetime.fromtimestamp(tick.time).strftime("%Y-%m-%d %H:%M:%S"),
    }


def get_ohlcv(symbol: str, timeframe: str = "H1", count: int = 50) -> dict:
    """Lấy dữ liệu nến OHLCV."""
    tf_map = {
        "M1": mt5.TIMEFRAME_M1, "M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15,
        "M30": mt5.TIMEFRAME_M30, "H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4,
        "D1": mt5.TIMEFRAME_D1, "W1": mt5.TIMEFRAME_W1,
    }
    tf = tf_map.get(timeframe.upper(), mt5.TIMEFRAME_H1)
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
    if rates is None:
        return {"error": f"Không lấy được dữ liệu {symbol} {timeframe}"}

    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"], unit="s")
    df = df[["time", "open", "high", "low", "close", "tick_volume"]].tail(10)

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "candles": df.to_dict("records"),
        "latest_close": float(df["close"].iloc[-1]),
        "count_returned": len(df),
    }


def get_positions(symbol: Optional[str] = None) -> dict:
    """Lấy danh sách lệnh đang mở."""
    if symbol:
        positions = mt5.positions_get(symbol=symbol)
    else:
        positions = mt5.positions_get()

    if positions is None:
        return {"positions": [], "total": 0}

    result = []
    for p in positions:
        result.append({
            "ticket": p.ticket,
            "symbol": p.symbol,
            "type": "BUY" if p.type == 0 else "SELL",
            "volume": p.volume,
            "open_price": p.price_open,
            "current_price": p.price_current,
            "sl": p.sl,
            "tp": p.tp,
            "profit": round(p.profit, 2),
            "magic": p.magic,
            "comment": p.comment,
            "open_time": datetime.fromtimestamp(p.time).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return {"positions": result, "total": len(result)}


def get_orders(symbol: Optional[str] = None) -> dict:
    """Lấy danh sách lệnh pending."""
    if symbol:
        orders = mt5.orders_get(symbol=symbol)
    else:
        orders = mt5.orders_get()

    if orders is None:
        return {"orders": [], "total": 0}

    type_map = {
        mt5.ORDER_TYPE_BUY_LIMIT: "BUY_LIMIT",
        mt5.ORDER_TYPE_SELL_LIMIT: "SELL_LIMIT",
        mt5.ORDER_TYPE_BUY_STOP: "BUY_STOP",
        mt5.ORDER_TYPE_SELL_STOP: "SELL_STOP",
    }
    result = []
    for o in orders:
        result.append({
            "ticket": o.ticket,
            "symbol": o.symbol,
            "type": type_map.get(o.type, str(o.type)),
            "volume": o.volume_initial,
            "price": o.price_open,
            "sl": o.sl,
            "tp": o.tp,
            "magic": o.magic,
            "comment": o.comment,
        })
    return {"orders": result, "total": len(result)}


def place_order(
    symbol: str,
    order_type: str,
    volume: float,
    price: Optional[float] = None,
    sl: Optional[float] = None,
    tp: Optional[float] = None,
    comment: str = "Claude Bot",
    magic: int = BOT_MAGIC,
) -> dict:
    """Đặt lệnh mua/bán. order_type: BUY | SELL | BUY_LIMIT | SELL_LIMIT | BUY_STOP | SELL_STOP"""
    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        return {"success": False, "error": f"Symbol {symbol} không tồn tại"}

    if not symbol_info.visible:
        mt5.symbol_select(symbol, True)

    tick = mt5.symbol_info_tick(symbol)
    order_type = order_type.upper()

    type_map = {
        "BUY": mt5.ORDER_TYPE_BUY,
        "SELL": mt5.ORDER_TYPE_SELL,
        "BUY_LIMIT": mt5.ORDER_TYPE_BUY_LIMIT,
        "SELL_LIMIT": mt5.ORDER_TYPE_SELL_LIMIT,
        "BUY_STOP": mt5.ORDER_TYPE_BUY_STOP,
        "SELL_STOP": mt5.ORDER_TYPE_SELL_STOP,
    }
    if order_type not in type_map:
        return {"success": False, "error": f"order_type không hợp lệ: {order_type}"}

    mt5_type = type_map[order_type]

    # Giá market
    if order_type == "BUY":
        exec_price = tick.ask
    elif order_type == "SELL":
        exec_price = tick.bid
    else:
        exec_price = price
        if exec_price is None:
            return {"success": False, "error": "Cần cung cấp price cho lệnh pending"}

    request = {
        "action": mt5.TRADE_ACTION_DEAL if order_type in ("BUY", "SELL") else mt5.TRADE_ACTION_PENDING,
        "symbol": symbol,
        "volume": float(volume),
        "type": mt5_type,
        "price": exec_price,
        "sl": float(sl) if sl else 0.0,
        "tp": float(tp) if tp else 0.0,
        "deviation": 20,
        "magic": magic,
        "comment": comment,
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }

    result = mt5.order_send(request)
    if result is None:
        return {"success": False, "error": str(mt5.last_error())}

    if result.retcode != mt5.TRADE_RETCODE_DONE:
        return {
            "success": False,
            "retcode": result.retcode,
            "error": result.comment,
        }

    return {
        "success": True,
        "ticket": result.order,
        "symbol": symbol,
        "type": order_type,
        "volume": volume,
        "price": result.price,
        "sl": sl,
        "tp": tp,
    }


def close_position(ticket: int, volume: Optional[float] = None) -> dict:
    """Đóng lệnh theo ticket."""
    position = mt5.positions_get(ticket=ticket)
    if not position:
        return {"success": False, "error": f"Không tìm thấy lệnh #{ticket}"}

    pos = position[0]
    close_volume = volume or pos.volume
    close_type = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
    tick = mt5.symbol_info_tick(pos.symbol)
    close_price = tick.bid if pos.type == 0 else tick.ask

    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": pos.symbol,
        "volume": float(close_volume),
        "type": close_type,
        "position": ticket,
        "price": close_price,
        "deviation": 20,
        "magic": pos.magic,
        "comment": "Claude Bot Close",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }

    result = mt5.order_send(request)
    if result is None:
        return {"success": False, "error": str(mt5.last_error())}

    if result.retcode != mt5.TRADE_RETCODE_DONE:
        return {"success": False, "retcode": result.retcode, "error": result.comment}

    return {"success": True, "ticket": ticket, "closed_at": close_price, "volume": close_volume}


def close_all_positions(symbol: Optional[str] = None) -> dict:
    """Đóng tất cả lệnh đang mở."""
    positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
    if not positions:
        return {"success": True, "closed": 0, "message": "Không có lệnh nào đang mở"}

    results = []
    for pos in positions:
        result = close_position(pos.ticket)
        results.append({"ticket": pos.ticket, "symbol": pos.symbol, **result})

    success_count = sum(1 for r in results if r.get("success"))
    return {
        "success": True,
        "closed": success_count,
        "failed": len(results) - success_count,
        "details": results,
    }


def modify_position(ticket: int, sl: Optional[float] = None, tp: Optional[float] = None) -> dict:
    """Sửa SL/TP của lệnh đang mở."""
    position = mt5.positions_get(ticket=ticket)
    if not position:
        return {"success": False, "error": f"Không tìm thấy lệnh #{ticket}"}

    pos = position[0]
    request = {
        "action": mt5.TRADE_ACTION_SLTP,
        "symbol": pos.symbol,
        "position": ticket,
        "sl": float(sl) if sl is not None else pos.sl,
        "tp": float(tp) if tp is not None else pos.tp,
    }

    result = mt5.order_send(request)
    if result is None:
        return {"success": False, "error": str(mt5.last_error())}

    if result.retcode != mt5.TRADE_RETCODE_DONE:
        return {"success": False, "retcode": result.retcode, "error": result.comment}

    return {"success": True, "ticket": ticket, "sl": sl, "tp": tp}


def get_trade_history(days: int = 7) -> dict:
    """Lấy lịch sử giao dịch."""
    from datetime import timedelta
    date_from = datetime.now() - timedelta(days=days)
    deals = mt5.history_deals_get(date_from, datetime.now())

    if deals is None:
        return {"deals": [], "total": 0}

    result = []
    for d in deals:
        if d.entry in (mt5.DEAL_ENTRY_IN, mt5.DEAL_ENTRY_OUT):
            result.append({
                "ticket": d.ticket,
                "symbol": d.symbol,
                "type": "BUY" if d.type == mt5.DEAL_TYPE_BUY else "SELL",
                "volume": d.volume,
                "price": d.price,
                "profit": round(d.profit, 2),
                "commission": round(d.commission, 2),
                "swap": round(d.swap, 2),
                "time": datetime.fromtimestamp(d.time).strftime("%Y-%m-%d %H:%M:%S"),
                "comment": d.comment,
            })

    total_profit = sum(d["profit"] for d in result)
    return {
        "deals": result[-50:],  # max 50 giao dịch gần nhất
        "total": len(result),
        "total_profit": round(total_profit, 2),
        "days": days,
    }


def calculate_lot_size(symbol: str, risk_pct: float, sl_points: float) -> dict:
    """Tính lot size dựa trên % risk và số điểm SL."""
    account = mt5.account_info()
    symbol_info = mt5.symbol_info(symbol)

    if account is None or symbol_info is None:
        return {"error": "Không lấy được thông tin tài khoản hoặc symbol"}

    risk_amount = account.balance * risk_pct / 100
    tick_value = symbol_info.trade_tick_value
    tick_size = symbol_info.trade_tick_size
    point = symbol_info.point

    if tick_size == 0 or tick_value == 0:
        return {"error": "Không tính được tick value"}

    value_per_point = tick_value / tick_size * point
    if value_per_point == 0:
        return {"error": "value_per_point = 0"}

    lot = risk_amount / (sl_points * value_per_point)
    lot = round(max(symbol_info.volume_min, min(lot, symbol_info.volume_max)), 2)

    return {
        "symbol": symbol,
        "risk_pct": risk_pct,
        "risk_amount": round(risk_amount, 2),
        "sl_points": sl_points,
        "recommended_lot": lot,
        "min_lot": symbol_info.volume_min,
        "max_lot": symbol_info.volume_max,
    }
