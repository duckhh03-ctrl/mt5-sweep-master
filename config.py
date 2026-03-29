import os
from dotenv import load_dotenv

load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
MT5_LOGIN = int(os.getenv("MT5_LOGIN", "0"))
MT5_PASSWORD = os.getenv("MT5_PASSWORD", "")
MT5_SERVER = os.getenv("MT5_SERVER", "")

BOT_MAGIC = int(os.getenv("BOT_MAGIC", "20260324"))
BOT_MAX_RISK_PCT = float(os.getenv("BOT_MAX_RISK_PCT", "2.0"))
BOT_DEFAULT_SYMBOL = os.getenv("BOT_DEFAULT_SYMBOL", "XAUUSD")

CLAUDE_MODEL = "claude-opus-4-6"
