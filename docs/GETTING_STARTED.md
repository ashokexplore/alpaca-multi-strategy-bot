# Getting started

A step-by-step setup, from zero to a scheduled paper-trading bot. It takes about 20 minutes.

## 1. Install (Python 3.10+)

```bash
git clone https://github.com/ashokexplore/alpaca-multi-strategy-bot.git
cd alpaca-multi-strategy-bot
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python test_offline.py           # should end with "All offline checks passed."
```

## 2. Add your paper API keys

1. Sign up at [alpaca.markets](https://alpaca.markets). Paper trading is free.
2. In the dashboard, switch to the **Paper** account, open **API Keys** and click **Generate**. Copy both values; the secret is shown only once.
3. Create your settings file:
   ```bash
   cp .env.example .env
   ```
4. Open `.env` and paste the key and secret. Keep `ALPACA_PAPER=true`.

> On macOS, files starting with a dot are hidden in Finder. Edit the file with `nano .env` or `open -e .env`. **Never commit `.env`.** The included `.gitignore` already excludes it.

## 3. Pick your sub-accounts

Each sub-account is a strategy with its own dollar amount, inside one Alpaca account:

```ini
SLEEVES=momentum_rotation:1000,trend_voltarget:1000,leveraged_trend:1000,hot_momentum:1000:0.50
BOT_START_DATE=2026-12-05        # the day the sub-accounts start counting
```

The format is `name:dollars[:drawdown_limit]`. Leave `SLEEVES` empty to run a single `STRATEGY` on the whole account.

## 4. Backtest and validate

```bash
python backtest.py --strategy all --start 2016-01-01
python backtest.py --strategy hot_momentum --max-dd 0.50    # with the live throttle
python validate.py --trials 25                              # skill or luck?
```

Look for a return close to or above SPY with a smaller worst drop, no disaster year (check 2020 and 2022), and a validator PASS.

## 5. Dry run (no orders)

```bash
python bot.py --force --dry-run
```

This shows each sub-account's value, the target weights after risk checks, and the exact orders the bot *would* place. `--force` ignores the trading-time window. The brief is written to `reports/dry-run-brief.md`.

## 6. Schedule it

The bot only acts in the last `TRADE_WINDOW_MINUTES` (35) before the 4:00 PM ET close. Outside that window it logs and exits, so scheduling it more than once is safe.

**Mac / Linux** (`crontab -e`):

```cron
# Clock on US Eastern time:
30 15 * * 1-5 /path/to/alpaca-multi-strategy-bot/run_bot.sh

# Clock without daylight saving (e.g. Arizona): two runs cover summer and winter
30 12,13 * * 1-5 /path/to/alpaca-multi-strategy-bot/run_bot.sh
```

> **macOS:** cron cannot read `~/Downloads`, `~/Documents` or `~/Desktop`. Keep the project in your home folder (e.g. `~/alpaca-multi-strategy-bot`). Make sure the Mac is awake at run time, for example with `sudo pmset repeat wakeorpoweron MTWRF 12:25:00` (local time).

**Windows:** Task Scheduler → Create Basic Task → Weekly, Mon–Fri, 3:30 PM ET → Program: `.venv\Scripts\python.exe`, Arguments: `bot.py`, Start in: the project folder.

## 7. Check on it

```bash
python bot.py --status               # kill switch, sub-account values, latest brief
tail -40 logs/cron.log               # what happened at the last run
open reports/latest-brief.md         # the daily brief
```

Every order is in `logs/trades.csv`, and every risk event is in `logs/events.jsonl`.

## 8. Emergency controls

| Action | How |
|---|---|
| Stop all trading | `TRADING_ENABLED=false` in `.env` |
| Sell one sub-account to cash and stop it | `python bot.py --kill "reason" --sleeve hot_momentum` |
| Stop everything and sell to cash | `python bot.py --kill "reason"` |
| Turn back on | `python bot.py --resume --sleeve hot_momentum` |
| Remove the schedule | `crontab -r` (removes **all** your cron jobs) |

## Rules that keep the books right

1. **Don't trade the bot's symbols by hand** in the same account. The ledgers ignore untagged orders, but the dashboard totals get confusing.
2. **Changing a sub-account's strategy:** kill it first (sells to cash), then rename it in `SLEEVES`. A new name starts a fresh ledger.
3. **Real money:** paper trade for at least 1–2 months, compare live results with the backtest, then create live keys and set `ALPACA_PAPER=false`. Start small.

## Settings reference

All settings live in `.env`. See [`.env.example`](../.env.example) for every option with comments.

| Setting | In .env.example | What it does |
|---|---|---|
| `ALLOCATION_PCT` | 0.90 | Share of each sub-account invested (the rest is a cash buffer) |
| `MAX_DRAWDOWN_PCT` | 0.30 | Drawdown limit for the throttle and kill |
| `MAX_DAILY_LOSS_PCT` | 0.05 | Down this much today → sells only |
| `MAX_ORDER_USD` | 10000 | Cap on any single order |
| `MIN_TRADE_USD` | 25 | Skip trades smaller than this |
| `REBALANCE_BAND` | 0.03 | Ignore weight drifts smaller than 3% |
| `MAX_DATA_AGE_HOURS` | 120 | No new buys if prices are older than this |
| `VALIDATE_EVERY_DAYS` | 7 | Re-run the validator after live runs |
| `VALIDATE_TRIALS` | 0 | Strategy versions you've tried (raises the luck bar) |
