"""
MT5 Claude Bot — Main Entry Point
Chạy: python main.py
"""
import sys
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.markdown import Markdown
from rich.live import Live
from rich.text import Text
import mt5_client as mt5
from claude_client import ClaudeTrader
from config import BOT_DEFAULT_SYMBOL

console = Console()


def print_banner():
    console.print(Panel.fit(
        "[bold cyan]MT5 Claude Trading Bot[/bold cyan]\n"
        "[dim]Powered by Claude Opus 4.6 + MetaTrader5[/dim]",
        border_style="cyan",
    ))


def connect_mt5() -> bool:
    """Kết nối MT5 với thông báo trạng thái."""
    console.print("\n[yellow]Đang kết nối MetaTrader5...[/yellow]")
    result = mt5.connect()

    if result["success"]:
        console.print(f"[green]✓ Kết nối thành công[/green]")
        console.print(f"  Terminal : {result['terminal']}")
        console.print(f"  Account  : {result['account']}")
        console.print(f"  Broker   : {result['broker']}")
        console.print(f"  Currency : {result['currency']}")
        return True
    else:
        console.print(f"[red]✗ Kết nối thất bại: {result['error']}[/red]")
        console.print("[dim]Hãy đảm bảo MetaTrader5 đang mở trên máy tính.[/dim]")
        return False


def show_quick_status():
    """Hiện trạng thái nhanh tài khoản."""
    acc = mt5.get_account_info()
    if "error" not in acc:
        console.print(
            f"\n[bold]Tài khoản:[/bold] "
            f"Balance [green]{acc['balance']:,.2f}[/green] | "
            f"Equity [cyan]{acc['equity']:,.2f}[/cyan] | "
            f"P&L [{'green' if acc['profit'] >= 0 else 'red'}]{acc['profit']:+,.2f}[/{'green' if acc['profit'] >= 0 else 'red'}] "
            f"{acc['currency']}"
        )

    positions = mt5.get_positions()
    if positions["total"] > 0:
        console.print(f"[yellow]⚠ Đang có {positions['total']} lệnh mở[/yellow]")


def print_help():
    help_text = """
## Các lệnh nhanh:
- `/analyze [symbol]` — Phân tích kỹ thuật (vd: `/analyze XAUUSD`)
- `/review` — Review toàn bộ danh mục
- `/status` — Xem trạng thái tài khoản nhanh
- `/clear` — Xóa lịch sử chat
- `/exit` — Thoát

## Chat tự nhiên:
- "Mua 0.1 lot XAUUSD với SL 2300"
- "Đóng tất cả lệnh đang lỗ"
- "Phân tích EUR/USD H4 và cho tôi trade tốt nhất"
- "Tài khoản tôi đang thế nào?"
"""
    console.print(Markdown(help_text))


def run_interactive(trader: ClaudeTrader):
    """Vòng lặp chat tương tác."""
    console.print("\n[dim]Gõ /help để xem hướng dẫn. Gõ /exit để thoát.[/dim]\n")

    while True:
        try:
            user_input = Prompt.ask("[bold blue]Bạn[/bold blue]").strip()
        except (KeyboardInterrupt, EOFError):
            break

        if not user_input:
            continue

        # Xử lý lệnh nhanh
        if user_input.lower() in ("/exit", "/quit", "exit", "quit"):
            break

        if user_input.lower() == "/help":
            print_help()
            continue

        if user_input.lower() == "/clear":
            trader.clear_history()
            console.print("[green]✓ Đã xóa lịch sử chat[/green]")
            continue

        if user_input.lower() == "/status":
            show_quick_status()
            continue

        if user_input.lower().startswith("/analyze"):
            parts = user_input.split()
            symbol = parts[1].upper() if len(parts) > 1 else BOT_DEFAULT_SYMBOL
            timeframe = parts[2].upper() if len(parts) > 2 else "H1"
            user_input = f"Phân tích kỹ thuật chi tiết cho {symbol} trên khung {timeframe}. Đưa ra nhận định xu hướng, support/resistance, và đề xuất giao dịch."

        if user_input.lower() == "/review":
            user_input = "Review toàn bộ danh mục: kiểm tra account, tất cả lệnh mở, lịch sử 7 ngày, và đưa ra đánh giá + khuyến nghị."

        # Gọi Claude và stream kết quả
        console.print(f"\n[bold green]Claude[/bold green]", end=" ")
        try:
            for chunk in trader.chat(user_input):
                print(chunk, end="", flush=True)
            print("\n")
        except anthropic.AuthenticationError:
            console.print("\n[red]Lỗi xác thực: Hãy kiểm tra ANTHROPIC_API_KEY trong file .env[/red]")
        except Exception as e:
            console.print(f"\n[red]Lỗi: {e}[/red]")


def main():
    print_banner()

    # Kết nối MT5
    mt5_connected = connect_mt5()
    if not mt5_connected:
        console.print("\n[yellow]Chạy ở chế độ demo (không có dữ liệu MT5 thực)[/yellow]")
        console.print("[dim]Các tool MT5 sẽ trả về lỗi. Bạn vẫn có thể chat với Claude.[/dim]")

    # Khởi tạo Claude trader
    try:
        trader = ClaudeTrader()
    except Exception as e:
        console.print(f"\n[red]Lỗi khởi tạo Claude: {e}[/red]")
        console.print("[dim]Hãy kiểm tra ANTHROPIC_API_KEY trong file .env[/dim]")
        sys.exit(1)

    # Hiện trạng thái nhanh
    if mt5_connected:
        show_quick_status()

    # Chạy interactive chat
    run_interactive(trader)

    # Cleanup
    if mt5_connected:
        mt5.disconnect()

    console.print("\n[dim]Tạm biệt! Giao dịch an toàn nhé.[/dim]")


if __name__ == "__main__":
    import anthropic  # import ở đây để bắt lỗi tốt hơn
    main()
