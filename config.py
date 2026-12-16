"""Settings, loaded from the .env file (copy .env.example to .env)."""
import os

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, default))


API_KEY = os.getenv("ALPACA_API_KEY", "")
SECRET_KEY = os.getenv("ALPACA_SECRET_KEY", "")

# Always True until you have tested for weeks. False = REAL MONEY.
PAPER = _bool("ALPACA_PAPER", True)

# Master switch. Set to false to stop all trading instantly (kill switch).
TRADING_ENABLED = _bool("TRADING_ENABLED", True)

STRATEGY = os.getenv("STRATEGY", "dip_buyer")

# Share of account equity the bot may use (0.9 = keep 10% cash buffer).
ALLOCATION_PCT = _float("ALLOCATION_PCT", 0.90)

# Sub-accounts: run one or more strategies, each as its own small account
# inside the Alpaca account. Format: "strategy:dollars,strategy:dollars".
# Each starts with its dollars on BOT_START_DATE and adds the profit/loss of
# its own (tagged) orders, so gains compound and the loss guard is per strategy.
# Empty = whole-account mode with STRATEGY (BOT_CAPITAL_USD > 0 = one sub-account).
BOT_START_DATE = os.getenv("BOT_START_DATE", "2026-01-01")
BOT_CAPITAL_USD = _float("BOT_CAPITAL_USD", 0)


# Sub-account drawdown limit from its peak (0.15 = 15%). Positions shrink as the
# drop grows; at the limit that sub-account is sold to cash and killed until you
# run `python bot.py --resume <name>`. A sub-account can override it with a third
# field in SLEEVES, e.g. leveraged_trend:1000:0.30
MAX_DRAWDOWN_PCT = float(os.getenv("MAX_DRAWDOWN_PCT", 0.15))
SLEEVE_MAX_DD: dict = {}


def _sleeves() -> list:
    raw = os.getenv("SLEEVES", "").strip()
    if raw:
        out = []
        for part in raw.split(","):
            fields = [f.strip() for f in part.split(":")]
            out.append((fields[0], float(fields[1])))
            if len(fields) > 2 and fields[2]:
                SLEEVE_MAX_DD[fields[0]] = float(fields[2])
        return out
    if BOT_CAPITAL_USD > 0:
        return [(STRATEGY, BOT_CAPITAL_USD)]
    return []


SLEEVES = _sleeves()


def max_drawdown_for(sleeve: str) -> float:
    return SLEEVE_MAX_DD.get(sleeve, MAX_DRAWDOWN_PCT)


# No new buys if the newest daily price bar closed more than this many hours ago
# (120 h covers a weekend plus a holiday).
MAX_DATA_AGE_HOURS = float(os.getenv("MAX_DATA_AGE_HOURS", 120))

# Re-run the validator (validate.py) automatically after a live run if its last
# report is older than this many days. 0 = never automatically.
VALIDATE_EVERY_DAYS = float(os.getenv("VALIDATE_EVERY_DAYS", 7))
# Total strategy versions ever tried (raises the Deflated Sharpe bar). 0 = count registered ones.
VALIDATE_TRIALS = int(os.getenv("VALIDATE_TRIALS", 0))

# Never send a single order bigger than this (dollars).
MAX_ORDER_USD = _float("MAX_ORDER_USD", 10000)

# Skip tiny adjustments: only trade if the difference is at least this many
# dollars AND at least REBALANCE_BAND of the bot's allocation.
MIN_TRADE_USD = _float("MIN_TRADE_USD", 25)
REBALANCE_BAND = _float("REBALANCE_BAND", 0.03)

# If a sub-account is down more than this today (0.05 = 5%), it may only sell.
MAX_DAILY_LOSS_PCT = _float("MAX_DAILY_LOSS_PCT", 0.05)

# Only trade when the market closes within this many minutes.
TRADE_WINDOW_MINUTES = int(os.getenv("TRADE_WINDOW_MINUTES", 35))

# Market data feed. Free Alpaca accounts: "iex" for live, "sip" for backtests.
LIVE_FEED = os.getenv("LIVE_FEED", "iex")
BACKTEST_FEED = os.getenv("BACKTEST_FEED", "sip")
