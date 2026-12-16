"""Backtest a strategy on historical daily data and compare it with SPY.

Usage:
  python backtest.py --strategy dip_buyer --start 2016-01-01
  python backtest.py --strategy all --start 2016-01-01

How it works: on each trading day the strategy sees closes up to that day
(no peeking at the future), picks weights at the close, and earns the next
day's return. A cost per trade (default 0.05%) covers spread and slippage.
"""
import argparse
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

import config
from strategies import STRATEGIES

WARMUP = 210  # trading days of history needed before the first decision


def run_backtest(strategy_fn, closes: pd.DataFrame, cost_bps: float = 5.0,
                 max_dd: float = 0.0, turnover_out: list | None = None) -> pd.Series:
    """Return the daily equity curve (starting at 1.0).

    max_dd > 0 simulates the live drawdown throttle (positions shrink as the
    curve falls from its peak; the kill switch is not simulated).
    turnover_out, if given, receives each day's turnover (for validate.py).
    """
    from risk import apply_throttle, throttle

    returns = closes.pct_change().fillna(0.0)
    symbols = list(closes.columns)
    weights = pd.Series(0.0, index=symbols)
    equity = [1.0]
    dates = [closes.index[WARMUP]]
    peak = 1.0
    for i in range(WARMUP, len(closes) - 1):
        raw = strategy_fn(closes.iloc[: i + 1])
        if max_dd > 0:
            peak = max(peak, equity[-1])
            raw = apply_throttle(raw, throttle(1 - equity[-1] / peak, max_dd), symbols)
        target = pd.Series(raw).reindex(symbols).fillna(0.0)
        turnover = (target - weights).abs().sum()
        if turnover_out is not None:
            turnover_out.append(float(turnover))
        day_ret = float((target * returns.iloc[i + 1]).sum())
        equity.append(equity[-1] * (1 + day_ret) * (1 - turnover * cost_bps / 10_000))
        dates.append(closes.index[i + 1])
        # Weights drift with prices until the next decision.
        grown = target * (1 + returns.iloc[i + 1])
        weights = grown / grown.sum() if grown.sum() > 0 else target
    return pd.Series(equity, index=dates)


def stats(curve: pd.Series) -> dict:
    daily = curve.pct_change().dropna()
    years = (curve.index[-1] - curve.index[0]).days / 365.25
    cagr = curve.iloc[-1] ** (1 / years) - 1 if years > 0 else np.nan
    max_dd = (curve / curve.cummax() - 1).min()
    sharpe = daily.mean() / daily.std() * np.sqrt(252) if daily.std() > 0 else np.nan
    return {
        "Total return": f"{curve.iloc[-1] - 1:+.1%}",
        "Annual return (CAGR)": f"{cagr:+.1%}",
        "Max drawdown": f"{max_dd:.1%}",
        "Sharpe ratio": f"{sharpe:.2f}",
        "$10,000 becomes": f"${10_000 * curve.iloc[-1]:,.0f}",
    }


def worst_years(curve: pd.Series) -> pd.Series:
    yearly = curve.resample("YE").last()
    first = curve.iloc[0]
    return yearly.pct_change().fillna(yearly.iloc[0] / first - 1)


def main() -> None:
    from data import get_daily_closes  # needs API keys

    parser = argparse.ArgumentParser()
    parser.add_argument("--strategy", default=config.STRATEGY,
                        help=f"one of {list(STRATEGIES)} or 'all'")
    parser.add_argument("--start", default="2016-01-01")
    parser.add_argument("--cost-bps", type=float, default=5.0)
    parser.add_argument("--max-dd", type=float, default=0.0,
                        help="simulate the drawdown throttle, e.g. 0.15 (default off)")
    args = parser.parse_args()

    names = list(STRATEGIES) if args.strategy == "all" else [args.strategy]
    symbols = sorted({s for n in names for s in STRATEGIES[n][1]} | {"SPY"})
    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc)
    end = datetime.now(timezone.utc) - timedelta(days=1)
    print(f"Downloading {len(symbols)} symbols from {args.start}...")
    closes = get_daily_closes(symbols, start=start, end=end, feed=config.BACKTEST_FEED).dropna()

    spy_only = lambda c: {"SPY": 1.0}  # noqa: E731 - buy-and-hold benchmark
    results = {"SPY buy & hold": run_backtest(spy_only, closes[["SPY"]], args.cost_bps)}
    for name in names:
        fn, universe = STRATEGIES[name]
        results[name] = run_backtest(fn, closes[universe], args.cost_bps, args.max_dd)

    table = pd.DataFrame({name: stats(curve) for name, curve in results.items()})
    print(f"\nPeriod: {closes.index[WARMUP].date()} to {closes.index[-1].date()}\n")
    print(table.to_string())
    yearly = pd.DataFrame({n: worst_years(c) for n, c in results.items()})
    yearly.index = yearly.index.year
    print("\nYear by year:\n")
    print(yearly.map(lambda x: f"{x:+.1%}").to_string())


if __name__ == "__main__":
    main()
