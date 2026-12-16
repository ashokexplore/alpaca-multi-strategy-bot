"""Daily brief, market read and event log.

Ideas adapted from the Chief of Staff and Market Scout in Grok-Bot-Trader
(MIT licence, github.com/roan-maverick/Grok-Bot-Trader), rewritten for this bot.

After every run it writes:
  reports/latest-brief.md        the newest brief (live runs)
  reports/brief-YYYY-MM-DD.md    one per trading day
  reports/dry-run-brief.md       from --dry-run (live files are untouched)
  logs/events.jsonl              every limit hit, kill, regime change and order
"""
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import config
import risk
from indicators import rsi, sma

ROOT = Path(__file__).parent
REPORTS = ROOT / "reports"
EVENTS = ROOT / "logs" / "events.jsonl"
MARKET_STATE = risk.STATE_DIR / "market.json"
VALIDATION_JSON = risk.STATE_DIR / "validation.json"


def log_event(kind: str, msg: str, sleeve: str | None = None) -> None:
    EVENTS.parent.mkdir(exist_ok=True)
    row = {"time": datetime.now().isoformat(timespec="seconds"), "kind": kind, "sleeve": sleeve, "msg": msg}
    with EVENTS.open("a") as f:
        f.write(json.dumps(row) + "\n")


# ---------------------------------------------------------------------------
# Market read (one row per symbol)
# ---------------------------------------------------------------------------
def hurst(prices: pd.Series, max_lag: int = 20) -> float:
    """Hurst exponent of log prices over the last year.
    ~0.5 random walk, >0.55 tends to trend, <0.45 tends to snap back."""
    logp = np.log(prices.dropna().iloc[-252:].to_numpy())
    if len(logp) < max_lag * 3:
        return float("nan")
    lags = np.arange(2, max_lag)
    tau = [np.std(logp[lag:] - logp[:-lag]) for lag in lags]
    return float(np.polyfit(np.log(lags), np.log(tau), 1)[0])


def market_row(sym: str, s: pd.Series) -> dict:
    s = s.dropna()
    last = float(s.iloc[-1])
    avg200 = float(sma(s, 200).iloc[-1]) if len(s) >= 200 else float("nan")
    vol20 = s.pct_change().rolling(20).std() * np.sqrt(252)
    v_now = float(vol20.iloc[-1])
    window = vol20.dropna().iloc[-252:]
    pct = float((window <= v_now).mean()) if len(window) else float("nan")
    h = hurst(s)

    def ret(n):
        return last / float(s.iloc[-1 - n]) - 1 if len(s) > n else float("nan")

    return {
        "symbol": sym, "price": last,
        "trend": "uptrend" if last > avg200 else "downtrend",
        "vs_200d": last / avg200 - 1 if avg200 == avg200 else float("nan"),
        "ann_vol": v_now,
        "vol_regime": "high" if pct >= 0.7 else "low" if pct <= 0.3 else "normal",
        "hurst": h,
        "character": "trending" if h > 0.55 else "mean-reverting" if h < 0.45 else "random-walk",
        "rsi_14": float(rsi(s, 14).iloc[-1]),
        "ret_1w": ret(5), "ret_1m": ret(21),
    }


def market_read(frames: list) -> list[dict]:
    if not frames:
        return []
    closes = pd.concat(frames, axis=1)
    closes = closes.loc[:, ~closes.columns.duplicated()]
    order = ["SPY", "QQQ"] + sorted(c for c in closes.columns if c not in ("SPY", "QQQ", "BIL"))
    return [market_row(sym, closes[sym]) for sym in order if sym in closes.columns]


def regime_changes(rows: list, save: bool) -> list[str]:
    try:
        before = {r["symbol"]: r for r in json.loads(MARKET_STATE.read_text())["markets"]}
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        before = {}
    changes = []
    for r in rows:
        p = before.get(r["symbol"])
        if p and (p["trend"], p["vol_regime"]) != (r["trend"], r["vol_regime"]):
            changes.append(f"{r['symbol']}: {p['trend']}/{p['vol_regime']} vol -> "
                           f"{r['trend']}/{r['vol_regime']} vol")
    if save:
        risk._write_json(MARKET_STATE, {"at": datetime.now().isoformat(timespec="seconds"), "markets": rows})
    return changes


# ---------------------------------------------------------------------------
# Brief
# ---------------------------------------------------------------------------
def _pct(x, signed=True) -> str:
    if x is None or x != x:
        return "-"
    return f"{x:+.1%}" if signed else f"{x:.1%}"


def load_validation() -> dict:
    try:
        return json.loads(VALIDATION_JSON.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def build_brief(infos, sent, errors, rows, changes, account_equity, dry_run, validation) -> str:
    now = datetime.now()
    L = [f"# Bot Brief | {now:%a %Y-%m-%d %H:%M}" + (" | DRY RUN (no orders sent)" if dry_run else ""), ""]
    started = sum(i["capital"] or 0 for i in infos)
    total = sum(i["equity"] for i in infos)
    if started:
        L += [f"**Sub-accounts** ${total:,.2f} (started ${started:,.0f}, {_pct(total / started - 1)}) | "
              f"**Paper account** ${account_equity:,.2f} | **Paper mode** {config.PAPER}", ""]

    # Needs your decision
    decisions = []
    for i in infos:
        decisions += [f"**{i['sleeve']}**: {f}" for f in i["flags"]
                      if f.startswith(("KILL", "HALT", "STALE"))]
    decisions += [f"Error: {e}" for e in errors]
    vrows = {r["strategy"]: r for r in validation.get("results", [])}
    for i in infos:
        v = vrows.get(i["sleeve"])
        if v and not v["passed"]:
            decisions.append(f"**{i['sleeve']}** failed the validator: {', '.join(v['failed'])}")
        if v and v.get("drift", {}).get("pass") is False:
            decisions.append(f"**{i['sleeve']}** is drifting below its backtest (z {v['drift']['value']})")
    if risk.killed(risk.ALL):
        decisions.insert(0, f"Kill switch ON for ALL: {risk.killed(risk.ALL)}. Undo: `python bot.py --resume`")
    L += ["## Needs your decision"] + ([f"- {d}" for d in decisions] or
                                       ["- Nothing. Every sub-account is inside its limits."])

    # Sub-accounts
    L += ["", "## Sub-accounts", "| Sub-account | Value | Since start | Today | Drawdown (limit) | Throttle | Status |",
          "|---|--:|--:|--:|--:|--:|---|"]
    for i in infos:
        since = i["equity"] / i["capital"] - 1 if i["capital"] else None
        status = "KILLED" if i["killed"] else ("throttled" if i["throttle"] < 1 else "OK")
        L.append(f"| {i['sleeve']} | ${i['equity']:,.2f} | {_pct(since)} | {_pct(i['day_change'])} | "
                 f"{_pct(i['drawdown'], False)} ({i['max_dd']:.0%}) | {i['throttle']:.2f} | {status} |")

    # Positions
    L += ["", "## Positions (share of each sub-account's budget)"]
    for i in infos:
        syms = sorted(set(i["requested"]) | set(i["approved"]) | set(i["current"]))
        L += ["", f"**{i['sleeve']}**", "| Symbol | Strategy wants | Risk-approved | Holding now |", "|---|--:|--:|--:|"]
        for s in syms:
            L.append(f"| {s} | {i['requested'].get(s, 0):.0%} | {i['approved'].get(s, 0):.0%} | "
                     f"{i['current'].get(s, 0):.0%} |")
        if not syms:
            L.append("| (cash) | | | |")

    # Orders
    L += ["", f"## Orders this run ({len(sent)})"]
    L += [f"- [{sl}] {side.upper()} {sym} ~${usd:,.2f}" for sl, sym, side, usd in sent] or ["- None"]

    # Market read
    L += ["", "## Market read", "| Market | Price | Trend | vs 200-day | Volatility | Character (Hurst) | RSI 14 | 1W | 1M |",
          "|---|--:|---|--:|---|---|--:|--:|--:|"]
    for r in rows:
        L.append(f"| {r['symbol']} | {r['price']:,.2f} | {r['trend']} | {_pct(r['vs_200d'])} | "
                 f"{r['vol_regime']} ({r['ann_vol']:.0%}) | {r['character']} ({r['hurst']:.2f}) | "
                 f"{r['rsi_14']:.0f} | {_pct(r['ret_1w'])} | {_pct(r['ret_1m'])} |")
    if changes:
        L += ["", "**Regime changes since last run:**"] + [f"- {c}" for c in changes]

    # Validator
    L += ["", "## Validator"]
    if validation:
        L.append(f"Last run {validation.get('at', '?')[:10]} (`python validate.py`)")
        for i in infos:
            v = vrows.get(i["sleeve"])
            L.append(f"- {i['sleeve']}: " + ("not tested" if not v else
                     "PASS" if v["passed"] else f"FAIL ({', '.join(v['failed'])})"))
    else:
        L.append("- Not run yet. Run `python validate.py`.")

    L += ["", "_Paper trading. Backtests and tests on past data are not a promise of future returns._"]
    return "\n".join(L) + "\n"


def after_run(infos, sent, errors, account_equity, dry_run) -> Path:
    frames = [i["closes"] for i in infos]
    if not any("SPY" in f.columns for f in frames):
        try:  # benchmark for the market read
            from data import recent_closes
            frames.append(recent_closes(["SPY"], feed=config.LIVE_FEED))
        except Exception:
            pass
    rows = market_read(frames)
    changes = regime_changes(rows, save=not dry_run)
    if not dry_run:
        for c in changes:
            log_event("regime_change", c)
        for i in infos:
            for f in i["flags"]:
                log_event("limit", f, i["sleeve"])
        for sl, sym, side, usd in sent:
            log_event("order", f"{side} {sym} ~${usd:,.2f}", sl)
        for e in errors:
            log_event("error", e)
    md = build_brief(infos, sent, errors, rows, changes, account_equity, dry_run, load_validation())
    REPORTS.mkdir(exist_ok=True)
    if dry_run:
        path = REPORTS / "dry-run-brief.md"
        path.write_text(md)
        return path
    (REPORTS / f"brief-{datetime.now():%Y-%m-%d}.md").write_text(md)
    path = REPORTS / "latest-brief.md"
    path.write_text(md)
    return path


def status_text() -> str:
    """Offline status: kill switch, last recorded values, latest brief."""
    L = ["=== Bot status ==="]
    ks = risk.kill_state()
    L.append("Kill switch: " + (", ".join(f"{k} ({v['reason']}, {v['at']})" for k, v in ks.items()) or "off"))
    names = [n for n, _ in config.SLEEVES] or [config.STRATEGY]
    caps = dict(config.SLEEVES)
    for n in names:
        h = risk.load_history(n)
        if h:
            day, eq = h[-1]
            cap = caps.get(n)
            since = f" ({eq / cap - 1:+.2%} since start)" if cap else ""
            L.append(f"  {n}: ${eq:,.2f} on {day}{since}, max drawdown limit {config.max_drawdown_for(n):.0%}")
        else:
            L.append(f"  {n}: no live run recorded yet, max drawdown limit {config.max_drawdown_for(n):.0%}")
    brief = REPORTS / "latest-brief.md"
    if brief.exists():
        L += ["", f"Latest brief ({brief}):", "", brief.read_text()]
    else:
        L.append("No brief yet (written after the next live run; try --force --dry-run for a preview).")
    return "\n".join(L)
