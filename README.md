<div align="center">

# 📈 Alpaca Multi-Strategy Trading Bot

**Run several rule-based trading strategies side by side on Alpaca, each in its own $1,000 sub-account. Built-in risk controls and a statistical "is this edge real?" validator.**

![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Alpaca](https://img.shields.io/badge/broker-Alpaca-FFD600)
![Mode](https://img.shields.io/badge/mode-paper%20trading-2ea44f)
![Tests](https://img.shields.io/badge/offline%20tests-57%20passing-2ea44f)
![License](https://img.shields.io/badge/license-MIT-blue)

<img src="docs/equity_curve.svg" alt="Growth of $1,000 per strategy, backtest 2016-2026" width="900">

*Backtest, Nov 2016 to Dec 2026, real Alpaca SIP daily prices, 0.05% cost per trade, live risk limits applied.*

</div>

---

## ✨ Highlights

- 🧺 **Sub-accounts.** Run 4 strategies with $1,000 each inside one Alpaca account. Every order is tagged, so each strategy keeps its own cash, shares and P&L.
- 🧠 **8 strategies included:** momentum stock picking, trend following, volatility targeting, leveraged trend, sector rotation, dual momentum, RSI dip buying.
- 🛡️ **Risk controls for each sub-account:**
  - Drawdown throttle: positions shrink as losses grow.
  - Auto kill switch at the drawdown limit.
  - Sells only on a bad day.
  - Stale-data guard.
- 🔬 **Validator** checks whether a backtest is skill or luck:
  - Out-of-sample Sharpe.
  - Profit at 3× trading costs.
  - **Deflated Sharpe Ratio** (Bailey & López de Prado).
  - Live-vs-backtest drift check.
- 📰 **Daily brief.** After each run, a Markdown report shows decisions, holdings, market regime (trend, volatility, Hurst, RSI) and flags.
- ⏰ **Hands-free.** One cron line. The bot trades only in the last 35 minutes before the US close and holds overnight, so it doesn't count as day trading.
- ✅ **Tested.** 57 offline checks run against a fake broker. No API keys needed.

---

## 💰 What could it make? (sample projections)

### What the backtest says (2016–2026, $1,000 start)

| Strategy | Style | Annual return | Worst drop | Sharpe | $1,000 became | 2022 bear year |
|---|---|--:|--:|--:|--:|--:|
| 🔥 **hot_momentum** | Top 3 of 30 large stocks by 1/3/6-month gain | **+40.9%** | −33% | 1.33 | **$32,205** | −5% |
| 🚀 **momentum_rotation** | Top 3 of 8 mega-caps, cash when QQQ trends down | **+26.9%** | −22% | 1.22 | **$11,155** | −11% |
| ⚡ **leveraged_trend** | TQQQ in uptrends, volatility-sized | +15.9% | −25% | 0.77 | $4,446 | −12% |
| 🛡️ **trend_voltarget** | QQQ in uptrends, sized to 18% volatility | +12.0% | −14% | 0.98 | $3,150 | −9% |
| *QQQ buy & hold* | benchmark | +19.0% | −35% | 0.87 | $5,790 | −32% |
| *SPY buy & hold* | benchmark | +14.1% | −34% | 0.83 | $3,802 | −18% |

### Looking forward: hypothetical $1,000

Backtests flatter themselves (see [honest caveats](#-honest-caveats)), so here's the same $1,000 at a range of steady yearly returns:

| Scenario | Yearly return | 1 year | 3 years | 5 years | 10 years |
|---|--:|--:|--:|--:|--:|
| 😟 Rough patch | −20% | $800 | $512 | $328 | $107 |
| 🙂 Market-like | +10% | $1,100 | $1,331 | $1,611 | $2,594 |
| 😀 Realistic momentum | +18% | $1,180 | $1,643 | $2,288 | $5,234 |
| 🤩 Strong | +25% | $1,250 | $1,953 | $3,052 | $9,313 |
| 🚀 Matches best backtest | +40% | $1,400 | $2,744 | $5,378 | $28,925 |

> Real returns are never smooth. Even the best strategy here had a −33% drop and 20%-plus losing months along the way. The "Realistic momentum" row matches a fair re-test of the momentum rule on a stock list chosen without hindsight (see caveats).

```mermaid
xychart-beta
    title "Hypothetical $1,000 over 10 years"
    x-axis "Year" [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    y-axis "Value ($)" 0 --> 10000
    line [1000, 1100, 1210, 1331, 1464, 1611, 1772, 1949, 2144, 2358, 2594]
    line [1000, 1180, 1392, 1643, 1939, 2288, 2700, 3185, 3759, 4435, 5234]
    line [1000, 1250, 1563, 1953, 2441, 3052, 3815, 4768, 5960, 7451, 9313]
```
<sub>Lines, bottom to top: +10% market-like, +18% realistic momentum, +25% strong.</sub>

---

## 🏗️ How it works

```mermaid
flowchart LR
    A[⏰ cron<br/>weekdays near close] --> B[bot.py]
    B --> C[📥 Daily prices<br/>Alpaca data API]
    C --> D[🧠 Strategy<br/>target weights]
    D --> E[🛡️ Risk layer<br/>throttle · kill · halt · stale]
    E --> F[📒 Sub-account ledger<br/>tagged orders]
    F --> G[💸 Orders<br/>sells first, then buys]
    G --> H[📰 Daily brief<br/>+ trade log]
    B -. weekly .-> V[🔬 Validator<br/>OOS · 3x costs · DSR · drift]
```

1. **Decide.** Each strategy looks at daily closes (no peeking at the future) and returns target weights, such as `{"NVDA": 0.33, "AVGO": 0.33, "META": 0.33}`.
2. **Check risk.** The risk layer scales down, blocks buys or sells to cash, depending on each sub-account's own drawdown and day change.
3. **Reconcile.** Each sub-account rebuilds its cash and shares from its own tagged fills, then plans only the trades needed to reach its target.
4. **Execute.** Sells go first, then the bot waits for fills, then buys. It uses fractional dollar orders, so $300 of NVDA works fine.
5. **Report.** The bot writes `reports/latest-brief.md` and appends to `logs/trades.csv` and `logs/events.jsonl`.

### Example: a daily brief (real dry-run output, trimmed)

```markdown
# Bot Brief | Wed 2026-12-16 16:42 | DRY RUN (no orders sent)

**Sub-accounts** $4,001.77 (started $4,000, +0.0%) | **Paper account** $100,001.76

## Needs your decision
- **leveraged_trend** failed the validator: dsr

## Sub-accounts
| Sub-account       | Value     | Since start | Today | Drawdown (limit) | Throttle | Status |
| momentum_rotation | $1,000.89 | +0.1%       | +0.0% | 0.0% (30%)       | 1.00     | OK     |
| hot_momentum      | $1,000.00 | +0.0%       | +0.0% | 0.0% (50%)       | 1.00     | OK     |

## Orders this run (4)
- [leveraged_trend] BUY BIL ~$900.00
- [hot_momentum] BUY V ~$300.00
- [hot_momentum] BUY MA ~$300.00
- [hot_momentum] BUY PG ~$300.00

## Market read
| Market | Trend     | vs 200-day | Volatility | Character (Hurst)  | RSI 14 | 1M    |
| SPY    | downtrend | -5.1%      | high (27%) | random-walk (0.45) | 36     | -5.9% |
| QQQ    | downtrend | -6.8%      | high (41%) | random-walk (0.47) | 44     | -3.4% |
```

--------------------|-----------|--------|----------|----------|--------------------|
| momentum_rotation  | $1,000.89 | +0.01% |   0.0%   |  100%    | BIL 90%            |
| trend_voltarget    | $1,000.89 | +0.01% |   0.0%   |  100%    | BIL 90%            |
| leveraged_trend    | $1,000.00 | +0.00% |   0.0%   |  100%    | BIL 90%            |
| hot_momentum       | $1,000.00 | +0.00% |   0.0%   |  100%    | V 30% MA 30% PG 30%|

Market read: QQQ 6.5% below its 200-day average (downtrend), volatility high (82nd pct)
```

---

## 🧠 Strategies

| Name | Rule (checked once a day) |
|---|---|
| `hot_momentum` | Score 30 large US stocks on average 1, 3 and 6-month return; hold the top 3. No cash filter. |
| `momentum_rotation` | If QQQ < 200-day average → cash (BIL). Else hold the top 3 of 8 mega-caps by 3-month return. |
| `leveraged_trend` | If QQQ > 200-day average → TQQQ sized to 35% volatility, rest in BIL. Else BIL. |
| `trend_voltarget` | If QQQ > 200-day average → QQQ sized to 18% volatility, rest in BIL. Else BIL. |
| `trend_switch` | SPY > 200-day → 60% QQQ / 40% SPY. Else BIL. |
| `sector_rotation` | SPY uptrend → the 3 strongest of 9 sector ETFs. |
| `dual_momentum` | Antonacci: US vs international stocks vs bonds. |
| `dip_buyer` | Uptrend + RSI < 30 → QQQ; RSI > 70 → cash; else SPY. |

**Add your own** in `strategies.py`:

```python
def my_rule(closes):
    nvda = closes["NVDA"]
    if nvda.iloc[-1] > sma(nvda, 50).iloc[-1] and rsi(nvda, 10).iloc[-1] < 40:
        return {"NVDA": 1.0}
    return {"BIL": 1.0}

STRATEGIES["my_rule"] = (my_rule, ["NVDA", "BIL"])
```

---

## 🔬 The validator: skill or luck?

Try enough strategies and one will look amazing by chance. `validate.py` runs every strategy through five checks:

| Check | Passes when |
|---|---|
| Enough trades | ≥ 20 |
| Out-of-sample | Sharpe ≥ 0.5 on the last 30% of history it was never tuned on |
| Cost stress | Still profitable at 3× trading costs |
| **Deflated Sharpe Ratio** | ≥ 0.90 after accounting for *every strategy version tried* |
| Live drift | Live returns are not far below the backtest after 20 days |

Latest result, counting 25 versions tried:

| Strategy | Result | Deflated Sharpe |
|---|---|--:|
| hot_momentum | ✅ PASS | 0.993 |
| momentum_rotation | ✅ PASS | 0.983 |
| trend_voltarget | ✅ PASS | 0.923 |
| leveraged_trend | ❌ FAIL | 0.884 |
| trend_switch, sector_rotation, dip_buyer, dual_momentum | ❌ FAIL | 0.41 – 0.86 |

---

## 🛡️ Risk controls (each sub-account)

| Control | What happens |
|---|---|
| **Drawdown throttle** | At 15% below peak with a 30% limit, positions run at 50% size; the rest sits in BIL (T-bills). |
| **Drawdown kill** | At the limit, it sells to cash and stays off until you run `--resume`. |
| **Bad-day halt** | Down 5% today → sells only, no new buys. |
| **Stale data** | Price data older than 5 days → no new buys. |
| **Manual kill** | `python bot.py --kill "reason" --sleeve NAME` sells that sub-account to cash. |
| **Global off switch** | `TRADING_ENABLED=false` in `.env`. |
| **Order caps** | `MAX_ORDER_USD`, `MIN_TRADE_USD`, `REBALANCE_BAND` |

Each sub-account can have its own limit, for example `SLEEVES=hot_momentum:1000:0.50` for a 50% limit.

---

## 🚀 Quick start

```bash
git clone https://github.com/ashokexplore/alpaca-multi-strategy-bot.git
cd alpaca-multi-strategy-bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python test_offline.py                      # "All offline checks passed."

cp .env.example .env                        # add your Alpaca PAPER keys
python backtest.py --strategy all --start 2016-01-01
python validate.py
python bot.py --force --dry-run             # shows orders, places none
```

Then schedule it. Your clock on US Eastern time:

```cron
30 15 * * 1-5 /path/to/alpaca-multi-strategy-bot/run_bot.sh
```

👉 Full walkthrough: **[docs/GETTING_STARTED.md](docs/GETTING_STARTED.md)**

### Commands

| Command | What it does |
|---|---|
| `python bot.py` | Live run (trades only near the close) |
| `python bot.py --force --dry-run` | Show today's plan, place nothing |
| `python bot.py --status` | Kill switch, sub-account values, latest brief |
| `python bot.py --kill "reason" --sleeve NAME` | Sell one sub-account to cash and stop it |
| `python bot.py --resume --sleeve NAME` | Turn it back on, with a fresh peak |
| `python backtest.py --strategy all --max-dd 0.30` | Backtest with the drawdown throttle |
| `python validate.py --trials 25` | Run the skill-or-luck checks |
| `python research/make_chart.py` | Rebuild the chart in this README |

---

## 📁 Project layout

```
bot.py            daily runner: sub-accounts, risk, orders, brief
strategies.py     the 8 strategies (add your own here)
risk.py           throttle, kill switch, reduce-only, stale data, equity history
validate.py       OOS, cost stress, Deflated Sharpe, live drift
report.py         daily brief, market read, event log
backtest.py       backtester with the same risk throttle as live
indicators.py     SMA, RSI, momentum
data.py           Alpaca daily price downloads
config.py         settings from .env
test_offline.py   57 checks against a fake broker (no keys needed)
run_bot.sh        cron wrapper
research/         analysis scripts (hindsight test, trade frequency, chart)
docs/             guide and chart
```

---

## ⚠️ Honest caveats

- **Hindsight bias.** The stock lists for `hot_momentum` and `momentum_rotation` are *today's* big winners, which inflates their backtests. Re-run on the 20 largest companies **as of 2016**, `hot_momentum` made about **+18%/yr** instead of +41%. The validator cannot detect this.
- **One decade.** 2016–2026 was unusually good for US tech. A 2000–2009-style decade would look very different, especially for TQQQ.
- **Real trading is worse.** Slippage, timing and taxes on short-term gains all cost money that a backtest doesn't show.
- **Paper first.** Run it in paper mode for at least 1–2 months and compare it with the backtest before risking real money.

> **Disclaimer:** This is an educational project, not financial advice. Backtested and hypothetical results have inherent limitations and do not guarantee future performance. Trading involves risk of loss, including loss of principal.

---

## 🙏 Credits

- Risk officer, validator and daily brief design are inspired by **[Grok-Bot-Trader](https://github.com/roan-maverick/Grok-Bot-Trader)** (MIT), re-implemented here for a once-a-day, multi-sub-account setup.
- Deflated Sharpe Ratio: Bailey & López de Prado, *The Deflated Sharpe Ratio* (2014).
- Dual momentum: Gary Antonacci, *Dual Momentum Investing* (2014).
- Built on [alpaca-py](https://github.com/alpacahq/alpaca-py).

## 📄 License

[MIT](LICENSE)
