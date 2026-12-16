"""Validator: grades every strategy PASS/FAIL so a lucky backtest can't fool you.

Ideas adapted from the Validator in Grok-Bot-Trader (MIT licence,
github.com/roan-maverick/Grok-Bot-Trader), rewritten for this bot.

Checks (all must pass):
  trades        at least 20 rebalancing trades (enough evidence)
  oos_sharpe    Sharpe >= 0.5 on the last 30% of history (out of sample)
  cost_stress   still profitable at 3x trading costs
  dsr           Deflated Sharpe Ratio >= 0.90: the chance the edge is not
                luck, corrected for how many strategies were tried
                (Bailey & Lopez de Prado, 2014)
  drift         live sub-accounts only, after 20+ trading days: live Sharpe
                is not 2+ standard errors below the backtest (Lo, 2002)

Limits it cannot catch: a stock list picked with hindsight (see
momentum_rotation in SETUP_NOTES.md), and the future being different.

Usage:
  python validate.py                 # all strategies since 2016
  python validate.py --trials 12     # if you tried more ideas than are registered
Writes state/validation.json (read by the bot's brief) and reports/validation.md.
"""
import argparse
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

import config
import risk
from backtest import run_backtest
from strategies import STRATEGIES

ROOT = Path(__file__).parent
JSON_PATH = risk.STATE_DIR / "validation.json"
MD_PATH = ROOT / "reports" / "validation.md"

MIN_TRADES = 20
OOS_FRACTION = 0.30
MIN_OOS_SHARPE = 0.5
COST_BPS = 5.0
STRESS_MULT = 3.0
MIN_DSR = 0.90
MIN_DRIFT_Z = -2.0
MIN_LIVE_DAYS = 20
EULER = 0.5772156649
N = NormalDist()


# ---------------------------------------------------------------------------
# Statistics (tested offline)
# ---------------------------------------------------------------------------
def sharpe(daily: np.ndarray, per_year: int = 252) -> float:
    sd = daily.std(ddof=1)
    return float(daily.mean() / sd * math.sqrt(per_year)) if sd > 0 else 0.0


def sr_per_period(daily: np.ndarray) -> float:
    sd = daily.std(ddof=1)
    return float(daily.mean() / sd) if sd > 0 else 0.0


def expected_max_sr(var_trials: float, n_trials: int) -> float:
    """Sharpe the best of n_trials pure-luck strategies would show (per period)."""
    if n_trials < 2 or var_trials <= 0:
        return 0.0
    return math.sqrt(var_trials) * ((1 - EULER) * N.inv_cdf(1 - 1 / n_trials)
                                    + EULER * N.inv_cdf(1 - 1 / (n_trials * math.e)))


def deflated_sharpe(daily: np.ndarray, var_trials: float, n_trials: int) -> float:
    """Probability the true Sharpe is above what luck alone would produce."""
    sr = sr_per_period(daily)
    t = len(daily)
    if t < 3:
        return 0.0
    sd = daily.std()
    z = (daily - daily.mean()) / sd if sd > 0 else daily * 0
    skew, kurt = float((z ** 3).mean()), float((z ** 4).mean())
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    if denom <= 0:
        return 0.0
    sr0 = expected_max_sr(var_trials, n_trials)
    return float(N.cdf((sr - sr0) * math.sqrt(t - 1) / math.sqrt(denom)))


def drift_z(sr_now: float, sr_then: float, n_obs: int) -> float:
    """Standard errors between live and backtest per-period Sharpe (Lo, 2002)."""
    if n_obs < 2:
        return 0.0
    se = math.sqrt((1 + 0.5 * sr_then ** 2) / n_obs)
    return (sr_now - sr_then) / se if se > 0 else 0.0


def grade(daily: np.ndarray, stress_daily: np.ndarray, turnover: list,
          var_trials: float, n_trials: int, live_daily: np.ndarray | None = None) -> dict:
    """Run every check on one strategy's daily returns."""
    trades = int(sum(1 for t in turnover if t > 0.01))
    cut = int(len(daily) * (1 - OOS_FRACTION))
    oos = sharpe(daily[cut:])
    stress_growth = float(np.prod(1 + stress_daily) - 1)
    dsr = deflated_sharpe(daily, var_trials, n_trials)
    checks = {
        "trades": {"value": trades, "pass": trades >= MIN_TRADES, "needs": f">= {MIN_TRADES}"},
        "oos_sharpe": {"value": round(oos, 2), "pass": oos >= MIN_OOS_SHARPE,
                       "needs": f">= {MIN_OOS_SHARPE} on last {OOS_FRACTION:.0%}"},
        "cost_stress": {"value": f"{stress_growth:+.0%}", "pass": stress_growth > 0 and sharpe(stress_daily) > 0,
                        "needs": f"profit at {STRESS_MULT:g}x costs"},
        "dsr": {"value": round(dsr, 3), "pass": dsr >= MIN_DSR, "needs": f">= {MIN_DSR}"},
    }
    drift = {"value": None, "pass": None, "needs": f"{MIN_LIVE_DAYS}+ live days"}
    if live_daily is not None and len(live_daily) >= MIN_LIVE_DAYS:
        z = drift_z(sr_per_period(live_daily), sr_per_period(daily), len(live_daily))
        drift = {"value": round(z, 2), "pass": z >= MIN_DRIFT_Z, "needs": f">= {MIN_DRIFT_Z}"}
    failed = [k for k, c in checks.items() if not c["pass"]] + (["drift"] if drift["pass"] is False else [])
    return {"checks": checks, "drift": drift, "failed": failed, "passed": not failed}


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
def report_age_days() -> float:
    try:
        at = datetime.fromisoformat(json.loads(JSON_PATH.read_text())["at"])
        return (datetime.now() - at).total_seconds() / 86400
    except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError):
        return float("inf")


def live_returns(sleeve: str) -> np.ndarray | None:
    hist = risk.load_history(sleeve)
    if len(hist) < 2:
        return None
    eq = np.array([e for _, e in hist])
    return eq[1:] / eq[:-1] - 1


def run(start: str = "2016-01-01", trials: int | None = None, log=print) -> dict:
    from data import get_daily_closes  # needs API keys

    names = list(STRATEGIES)
    n_trials = trials or len(names)
    symbols = sorted({s for n in names for s in STRATEGIES[n][1]} | {"SPY"})
    begin = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    end = datetime.now(timezone.utc) - timedelta(days=1)
    log(f"Validator: downloading {len(symbols)} symbols from {start}...")
    closes = get_daily_closes(symbols, start=begin, end=end, feed=config.BACKTEST_FEED).dropna()

    runs = {}
    for n in names:
        fn, uni = STRATEGIES[n]
        turnover: list = []
        curve = run_backtest(fn, closes[uni], COST_BPS, turnover_out=turnover)
        stress = run_backtest(fn, closes[uni], COST_BPS * STRESS_MULT)
        runs[n] = (curve.pct_change().dropna().to_numpy(), stress.pct_change().dropna().to_numpy(), turnover)
    spy = closes["SPY"].pct_change().dropna().to_numpy()[-len(next(iter(runs.values()))[0]):]
    var_trials = float(np.var([sr_per_period(d) for d, _, _ in runs.values()], ddof=1))
    active = {n for n, _ in config.SLEEVES}

    results = []
    for n, (daily, stress, turnover) in runs.items():
        g = grade(daily, stress, turnover, var_trials, n_trials, live_returns(n) if n in active else None)
        eq = np.cumprod(1 + daily)
        results.append({
            "strategy": n, "active": n in active, **g,
            "sharpe": round(sharpe(daily), 2), "spy_sharpe": round(sharpe(spy), 2),
            "cagr": f"{eq[-1] ** (252 / len(daily)) - 1:+.1%}",
            "max_dd": f"{(eq / np.maximum.accumulate(eq) - 1).min():.1%}",
        })
    doc = {"at": datetime.now().isoformat(timespec="seconds"), "start": start,
           "period": f"{closes.index[0].date()} to {closes.index[-1].date()}",
           "n_trials": n_trials, "results": results}
    risk._write_json(JSON_PATH, doc)
    MD_PATH.parent.mkdir(exist_ok=True)
    MD_PATH.write_text(to_markdown(doc))
    log(f"Validator: {sum(r['passed'] for r in results)} of {len(results)} passed. "
        f"Saved {JSON_PATH.name} and {MD_PATH.relative_to(ROOT)}")
    return doc


def to_markdown(doc: dict) -> str:
    L = [f"# Validator report | {doc['at'][:16].replace('T', ' ')}", "",
         f"History {doc['period']}, costs {COST_BPS:g} bps (stress {COST_BPS * STRESS_MULT:g} bps), "
         f"{doc['n_trials']} strategies tried (used by the Deflated Sharpe).", "",
         "| Strategy | Result | Trades | OOS Sharpe | 3x costs | DSR | Drift (live) | CAGR | Max DD | Sharpe (SPY) |",
         "|---|---|--:|--:|--:|--:|--:|--:|--:|--:|"]
    for r in doc["results"]:
        c, d = r["checks"], r["drift"]

        def cell(k):
            return f"{c[k]['value']}" + ("" if c[k]["pass"] else " ✗")

        drift = "n/a" if d["pass"] is None else f"{d['value']}" + ("" if d["pass"] else " ✗")
        name = r["strategy"] + (" (live)" if r["active"] else "")
        L.append(f"| {name} | {'PASS' if r['passed'] else 'FAIL'} | {cell('trades')} | {cell('oos_sharpe')} | "
                 f"{cell('cost_stress')} | {cell('dsr')} | {drift} | {r['cagr']} | {r['max_dd']} | "
                 f"{r['sharpe']} ({r['spy_sharpe']}) |")
    L += ["", "Needs: trades >= 20, OOS Sharpe >= 0.5 on the last 30%, profit at 3x costs, DSR >= 0.90, "
          "drift z >= -2 after 20 live days.",
          "", "_It cannot detect a stock list chosen with hindsight. Passing is evidence, not a guarantee._"]
    return "\n".join(L) + "\n"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2016-01-01")
    p.add_argument("--trials", type=int, default=None,
                   help="how many strategies you tried in total (default: all registered)")
    a = p.parse_args()
    doc = run(a.start, a.trials or config.VALIDATE_TRIALS or None)
    print()
    print(to_markdown(doc))


if __name__ == "__main__":
    main()
