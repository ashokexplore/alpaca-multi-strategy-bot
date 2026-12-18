"""Offline self-test: no API keys or internet needed.

Runs the indicators, strategies, order planner and backtester on made-up
prices to confirm everything works on your machine.

  python test_offline.py
"""
import numpy as np
import pandas as pd

from backtest import run_backtest, stats
from indicators import rsi, sma
from strategies import STRATEGIES, dip_buyer, momentum_rotation, trend_switch


def fake_prices(symbols, days=600, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2023-01-02", periods=days)
    data = {}
    for i, s in enumerate(symbols):
        drift = 0.0004 + 0.0002 * (i % 4)
        data[s] = 100 * np.exp(np.cumsum(rng.normal(drift, 0.012, days)))
    data["BIL"] = 100 * np.exp(np.cumsum(np.full(days, 0.00015)))
    return pd.DataFrame(data, index=idx)


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    assert cond, msg


def main():
    # Indicators
    up = pd.Series(np.arange(1, 301, dtype=float))
    check(abs(sma(up, 200).iloc[-1] - 200.5) < 1e-9, "SMA of 101..300 is 200.5")
    check(rsi(up, 10).iloc[-1] == 100, "RSI is 100 when prices only rise")
    down = pd.Series(np.arange(300, 0, -1, dtype=float))
    check(rsi(down, 10).iloc[-1] < 1, "RSI near 0 when prices only fall")

    # Strategies on rising market
    rising = pd.DataFrame({"SPY": np.linspace(100, 200, 300),
                           "QQQ": np.linspace(100, 250, 300), "BIL": 100.0})
    check(trend_switch(rising) == {"QQQ": 0.6, "SPY": 0.4}, "trend_switch buys in uptrend")
    check(dip_buyer(rising) == {"BIL": 1.0}, "dip_buyer steps aside when overheated (RSI 100)")
    falling = rising.iloc[::-1].reset_index(drop=True)
    check(trend_switch(falling) == {"BIL": 1.0}, "trend_switch goes to BIL in downtrend")
    check(dip_buyer(falling) == {"BIL": 1.0}, "dip_buyer goes to BIL in downtrend")

    # Dip inside an uptrend -> QQQ
    spy = list(np.linspace(100, 200, 290)) + list(np.linspace(200, 185, 10))
    dip = pd.DataFrame({"SPY": spy, "QQQ": spy, "BIL": 100.0})
    check(dip_buyer(dip) == {"QQQ": 1.0}, "dip_buyer buys QQQ on a dip in an uptrend")

    # Every registered strategy returns valid weights on fake data
    for name, (fn, universe) in STRATEGIES.items():
        w = fn(fake_prices(universe))
        check(abs(sum(w.values()) - 1) < 1e-9 and set(w) <= set(universe),
              f"{name} returns weights summing to 1: {w}")

    mom = momentum_rotation(fake_prices(STRATEGIES["momentum_rotation"][1]))
    check(1 <= len(mom) <= 3, "momentum_rotation holds at most 3 names")

    # Backtester runs and produces sane stats
    for name, (fn, universe) in STRATEGIES.items():
        curve = run_backtest(fn, fake_prices(universe))
        s = stats(curve)
        check(curve.iloc[0] == 1.0 and len(curve) > 300, f"backtest {name}: {s['Annual return (CAGR)']} / DD {s['Max drawdown']}")

    # Order planner
    import bot
    orders = bot.plan_orders(
        targets={"QQQ": 1.0}, positions={"SPY": 9000.0, "AAPL": 500.0},
        prices={"SPY": 600, "QQQ": 500, "BIL": 91}, budget=9000.0,
        universe=["SPY", "QQQ", "BIL"])
    check(orders[0][:2] == ("SPY", "sell_all"), "planner sells SPY first")
    check(orders[1][:2] == ("QQQ", "buy") and orders[1][2] == 9000.0, "planner then buys $9,000 QQQ")
    check(all(o[0] != "AAPL" for o in orders), "planner ignores holdings outside the strategy")
    small = bot.plan_orders({"SPY": 1.0}, {"SPY": 8950.0}, {"SPY": 600}, 9000.0, ["SPY"])
    check(small == [], "planner skips tiny adjustments")

    risk_checks()
    validator_checks()
    sub_account_checks()
    retry_checks()
    print("\nAll offline checks passed.")


def _temp_state():
    """Point the kill switch and equity history at a throwaway folder."""
    import tempfile
    from pathlib import Path

    import report
    import risk
    d = Path(tempfile.mkdtemp())
    risk.STATE_DIR, risk.KILL_FILE = d, d / "kill.json"
    risk.EQUITY_CSV, risk.RESET_FILE = d / "equity.csv", d / "reset.json"
    report.EVENTS, report.MARKET_STATE = d / "events.jsonl", d / "market.json"
    report.REPORTS, report.VALIDATION_JSON = d / "reports", d / "validation.json"
    return d


def risk_checks():
    from datetime import datetime, timezone

    import risk
    _temp_state()
    check(risk.throttle(0.075, 0.15) == 0.5, "throttle halves positions at half the drawdown limit")
    check(risk.throttle(0.20, 0.15) == 0.0, "throttle is 0 past the limit")
    check(risk.apply_throttle({"QQQ": 1.0}, 0.5, ["QQQ", "BIL"]) == {"QQQ": 0.5, "BIL": 0.5},
          "throttled share moves to BIL")
    check(risk.apply_throttle({"BIL": 1.0}, 0.2, ["QQQ", "BIL"]) == {"BIL": 1.0}, "BIL is never throttled")
    dd, peak = risk.drawdown(850, [1000, 900], 1000)
    check(abs(dd - 0.15) < 1e-9 and peak == 1000, "drawdown measured from the peak")
    check(risk.cap_gross({"A": 0.8, "B": 0.6}) == {"A": 0.8 / 1.4, "B": 0.6 / 1.4}, "gross exposure capped at 100%")
    orders = [("A", "buy", 10), ("B", "sell", 5), ("C", "sell_all", 7)]
    check(risk.reduce_only(orders) == orders[1:], "reduce-only keeps sells, drops buys")

    idx = pd.DatetimeIndex(["2026-12-14"]).tz_localize("America/New_York")
    now = datetime(2026, 12, 15, 21, 0, tzinfo=timezone.utc)  # Tue 4 PM New York
    check(abs(risk.data_age_hours(pd.DataFrame({"X": [1.0]}, index=idx), now) - 24) < 1e-9,
          "data age counts from the bar's 4 PM close")

    risk.kill("test", "momentum_rotation")
    check(risk.killed("momentum_rotation") == "test" and risk.killed("trend_voltarget") is None,
          "kill switch can stop one sub-account")
    risk.kill("all off")
    check(risk.killed("trend_voltarget") == "all off", "kill switch ALL stops every sub-account")
    check(sorted(risk.resume()) == ["ALL", "momentum_rotation"] and not risk.kill_state(), "resume clears all")
    check(risk.peak_reset_date("momentum_rotation") is not None, "resume starts a fresh peak")

    risk.record_equity("x", "2026-12-14", 1000)
    risk.record_equity("x", "2026-12-15", 990)
    risk.record_equity("x", "2026-12-15", 995)  # same day: replaced
    check(risk.load_history("x") == [("2026-12-14", 1000.0), ("2026-12-15", 995.0)],
          "equity history keeps one row per day")


def validator_checks():
    import validate
    rng = np.random.default_rng(7)
    strong = rng.normal(0.0012, 0.01, 2500)   # Sharpe ~1.9
    noise = rng.normal(0.0, 0.01, 2500)       # no edge
    check(validate.deflated_sharpe(strong, 0.0002, 7) > 0.95, "DSR passes a real edge")
    check(validate.deflated_sharpe(noise, 0.0002, 7) < 0.5, "DSR fails pure noise")
    check(validate.expected_max_sr(0.0002, 50) > validate.expected_max_sr(0.0002, 5),
          "more strategies tried = higher bar to clear")
    check(validate.drift_z(0.0, 0.08, 60) < -0.5, "drift turns negative when live is worse")
    g = validate.grade(strong, strong - 0.0001, [0.5] * 5, 0.0002, 7)
    check(not g["passed"] and g["failed"] == ["trades"], "validator fails a strategy with too few trades")
    g = validate.grade(strong, strong - 0.0001, [0.5] * 50, 0.0002, 7, live_daily=rng.normal(-0.004, 0.01, 30))
    check(g["drift"]["pass"] is False and "drift" in g["failed"], "validator flags live drift after 20+ days")


def sub_account_checks():
    """Run plan_sleeve against a fake Alpaca account (no network)."""
    from types import SimpleNamespace as N

    from alpaca.trading.enums import OrderSide

    import bot
    import config
    import risk
    _temp_state()
    config.MAX_DRAWDOWN_PCT, config.SLEEVE_MAX_DD = 0.30, {}
    config.MAX_DAILY_LOSS_PCT, config.MAX_DATA_AGE_HOURS = 0.05, 120

    days = 300
    idx = pd.bdate_range(end=pd.Timestamp.now(tz="America/New_York").normalize(), periods=days)
    rng = np.random.default_rng(3)
    qqq = 300 * np.exp(np.cumsum(rng.normal(0.0015, 0.004, days)))  # calm uptrend
    closes = pd.DataFrame({"QQQ": qqq, "BIL": 91.0}, index=idx)
    bot.recent_closes = lambda symbols, feed=None: closes[list(symbols)]

    # Bought 2.5 QQQ for $1,000; it is now worth $800 -> 20% drawdown.
    price = 320.0
    buy = N(id=1, client_order_id="trend_voltarget-1-QQQ-a", symbol="QQQ", side=OrderSide.BUY,
            filled_qty="2.5", filled_avg_price="400", submitted_at=None)
    client = N(get_orders=lambda req: [buy])

    def account(intraday_pl):
        return [N(symbol="QQQ", qty="2.5", current_price=str(price), market_value=str(2.5 * price),
                  unrealized_intraday_pl=str(intraday_pl))]

    rows, info = bot.plan_sleeve(client, "trend_voltarget", 1000.0, 100000.0, 0.0, account(0), dry_run=True)
    check(abs(info["drawdown"] - 0.20) < 1e-9 and abs(info["throttle"] - 1 / 3) < 1e-9,
          "sub-account: 20% drawdown of a 30% limit -> throttle 0.33")
    check(abs(info["approved"]["QQQ"] - info["requested"]["QQQ"] / 3) < 1e-9,
          "sub-account: QQQ target cut to a third, rest to BIL")
    check(any(r[1] == "QQQ" and r[2] == "sell" for r in rows), "sub-account: throttle sells some QQQ")

    rows, info = bot.plan_sleeve(client, "trend_voltarget", 1000.0, 100000.0, 0.0, account(-100), dry_run=True)
    check(any(f.startswith("HALT") for f in info["flags"]) and all(r[2].startswith("sell") for r in rows),
          "sub-account: down >5% today -> sells only")

    risk.kill("test", "trend_voltarget")
    rows, info = bot.plan_sleeve(client, "trend_voltarget", 1000.0, 100000.0, 0.0, account(0), dry_run=True)
    check(info["approved"] == {} and rows and rows[0][1:3] == ("QQQ", "sell_all") and abs(rows[0][5] - 2.5) < 1e-9,
          "sub-account: kill switch sells exactly its own 2.5 QQQ")
    risk.resume()

    deep = N(get_orders=lambda req: [N(id=1, client_order_id="trend_voltarget-1-QQQ-a", symbol="QQQ",
                                       side=OrderSide.BUY, filled_qty="2.5", filled_avg_price="520",
                                       submitted_at=None)])  # cost $1,300 -> worth $800
    rows, info = bot.plan_sleeve(deep, "trend_voltarget", 1300.0, 100000.0, 0.0, account(0), dry_run=True)
    check(info["drawdown"] == 0 and info["peak"] == 800.0, "sub-account: after a resume the peak starts fresh")
    risk.RESET_FILE.unlink()
    rows, info = bot.plan_sleeve(deep, "trend_voltarget", 1300.0, 100000.0, 0.0, account(0), dry_run=True)
    check(info["killed"] and info["approved"] == {} and not risk.kill_state(),
          "sub-account: hitting the drawdown limit sells to cash (dry run doesn't save the kill)")

    old = closes.copy()
    old.index = old.index - pd.Timedelta(days=10)
    bot.recent_closes = lambda symbols, feed=None: old[list(symbols)]
    empty = N(get_orders=lambda req: [])
    rows, info = bot.plan_sleeve(empty, "trend_voltarget", 1000.0, 100000.0, 0.0, [], dry_run=True)
    check(any(f.startswith("STALE") for f in info["flags"]) and rows == [],
          "sub-account: stale prices -> no new buys")

    import report
    md = report.build_brief([info], [], [], report.market_read([closes]), [], 100000.0, True, {})
    check("## Needs your decision" in md and "STALE" in md and "| QQQ |" in md, "brief lists sub-accounts, flags, market read")



def retry_checks():
    print("\n-- Retries for temporary API errors --")
    import bot
    from alpaca.common.exceptions import APIError

    class Http(Exception):
        def __init__(self, status):
            super().__init__(f"HTTP {status}")
            self.status_code = status

    calls = []
    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise APIError('{"code":50010000,"message":"internal server error occurred"}')
        return "ok"
    check(bot.with_retry(flaky, "test", delays=(0, 0, 0)) == "ok" and len(calls) == 3,
          "retry: Alpaca 'internal server error' succeeds on the 3rd try")

    calls.clear()
    def broken():
        calls.append(1)
        raise Http(403)
    try:
        bot.with_retry(broken, "test", delays=(0, 0, 0)); ok = False
    except Http:
        ok = len(calls) == 1
    check(ok, "retry: a real error (403 forbidden) is not retried")

    calls.clear()
    def down():
        calls.append(1)
        raise Http(503)
    try:
        bot.with_retry(down, "test", delays=(0, 0)); ok = False
    except Http:
        ok = len(calls) == 3
    check(ok, "retry: gives up after the last attempt and reports the error")
    check(bot.is_transient(Http(429)) and not bot.is_transient(ValueError("bad weights")),
          "retry: rate limits retry, strategy bugs don't")


if __name__ == "__main__":
    main()
