"""
Historical Data — lấy dữ liệu từ MT5 hoặc CSV
"""
import csv
import os
from datetime import datetime
from typing import List, Optional
from .strategy import Bar


class HistoricalData:

    @staticmethod
    def from_mt5(
        symbol: str,
        timeframe: str = "H1",
        count: int = 5000,
    ) -> List[Bar]:
        """Lấy dữ liệu nến từ MetaTrader5."""
        try:
            import MetaTrader5 as mt5
        except ImportError:
            raise ImportError("MetaTrader5 chưa được cài. Chạy: pip install MetaTrader5")

        tf_map = {
            "M1": mt5.TIMEFRAME_M1, "M5": mt5.TIMEFRAME_M5, "M15": mt5.TIMEFRAME_M15,
            "M30": mt5.TIMEFRAME_M30, "H1": mt5.TIMEFRAME_H1, "H4": mt5.TIMEFRAME_H4,
            "D1": mt5.TIMEFRAME_D1, "W1": mt5.TIMEFRAME_W1,
        }
        tf = tf_map.get(timeframe.upper(), mt5.TIMEFRAME_H1)

        if not mt5.initialize():
            raise RuntimeError(f"Không kết nối được MT5: {mt5.last_error()}")

        rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None:
            raise RuntimeError(f"Không lấy được dữ liệu {symbol}/{timeframe}: {mt5.last_error()}")

        bars = []
        for i, r in enumerate(rates):
            bars.append(Bar(
                time=datetime.fromtimestamp(r["time"]),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=int(r["tick_volume"]),
                index=i,
            ))

        print(f"✓ Loaded {len(bars)} bars [{symbol} {timeframe}]  "
              f"{bars[0].time:%Y-%m-%d} → {bars[-1].time:%Y-%m-%d}")
        return bars

    @staticmethod
    def from_csv(filepath: str) -> List[Bar]:
        """
        Load từ file CSV.
        Định dạng: time,open,high,low,close,volume
        time có thể là: YYYY-MM-DD HH:MM:SS hoặc YYYY.MM.DD HH:MM
        """
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Không tìm thấy file: {filepath}")

        bars = []
        with open(filepath, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for i, row in enumerate(reader):
                try:
                    # Thử nhiều format time
                    raw_time = row.get("time", row.get("Date", row.get("datetime", "")))
                    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M"):
                        try:
                            t = datetime.strptime(raw_time.strip(), fmt)
                            break
                        except ValueError:
                            continue
                    else:
                        continue  # skip dòng không parse được

                    bars.append(Bar(
                        time=t,
                        open=float(row.get("open", row.get("Open", 0))),
                        high=float(row.get("high", row.get("High", 0))),
                        low=float(row.get("low", row.get("Low", 0))),
                        close=float(row.get("close", row.get("Close", 0))),
                        volume=int(float(row.get("volume", row.get("Volume", 0)))),
                        index=i,
                    ))
                except Exception:
                    continue

        if not bars:
            raise ValueError(f"Không đọc được dữ liệu từ {filepath}")

        print(f"✓ Loaded {len(bars)} bars từ {os.path.basename(filepath)}  "
              f"{bars[0].time:%Y-%m-%d} → {bars[-1].time:%Y-%m-%d}")
        return bars

    @staticmethod
    def to_csv(bars: List[Bar], filepath: str) -> None:
        """Lưu bars ra file CSV."""
        os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["time", "open", "high", "low", "close", "volume"])
            for b in bars:
                writer.writerow([
                    b.time.strftime("%Y-%m-%d %H:%M:%S"),
                    b.open, b.high, b.low, b.close, b.volume,
                ])
        print(f"✓ Saved {len(bars)} bars → {filepath}")

    @staticmethod
    def generate_synthetic(
        n: int = 2000,
        start_price: float = 1900.0,
        volatility: float = 0.002,
        trend: float = 0.0001,
        seed: int = 42,
    ) -> List[Bar]:
        """
        Sinh dữ liệu nến giả để test không cần MT5.
        Dùng Random Walk + nhỏ trend.
        """
        import random
        import math
        random.seed(seed)

        bars = []
        price = start_price
        dt = datetime(2023, 1, 1, 0, 0)
        from datetime import timedelta

        for i in range(n):
            change = random.gauss(trend, volatility)
            open_p = price
            close_p = price * (1 + change)
            high_p = max(open_p, close_p) * (1 + abs(random.gauss(0, volatility * 0.5)))
            low_p = min(open_p, close_p) * (1 - abs(random.gauss(0, volatility * 0.5)))
            vol = int(abs(random.gauss(1000, 300)))

            bars.append(Bar(
                time=dt,
                open=round(open_p, 5),
                high=round(high_p, 5),
                low=round(low_p, 5),
                close=round(close_p, 5),
                volume=max(vol, 1),
                index=i,
            ))
            price = close_p
            dt += timedelta(hours=1)

        print(f"✓ Generated {len(bars)} synthetic bars  "
              f"{bars[0].time:%Y-%m-%d} → {bars[-1].time:%Y-%m-%d}")
        return bars
