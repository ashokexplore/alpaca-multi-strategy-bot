"""Risk controls, applied to every sub-account separately.

Ideas adapted from the Risk Officer in Grok-Bot-Trader (MIT licence,
github.com/roan-maverick/Grok-Bot-Trader), rewritten for this bot:

- Drawdown throttle: positions shrink as a sub-account falls from its peak,
      m = max(0, 1 - drawdown / max_drawdown)
  e.g. with a 15% limit, a 7.5% drop halves every risky position (the rest
  goes to BIL). At the limit the sub-account is sold to cash and its kill
  switch turns on until you resume it.
- Reduce-only: on a day the sub-account is down more than MAX_DAILY_LOSS_PCT,
  only sells are allowed (no new buys).
- Stale data: if the newest price bar is too old, no new buys.
- Gross cap: total weights never exceed 100% of the sub-account.
- Kill switch: a file in state/. While it is on for a sub-account (or ALL),
  every target is zero, so that sub-account is sold to cash.
"""
import csv
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

STATE_DIR = Path(__file__).parent / "state"
KILL_FILE = STATE_DIR / "kill_switch.json"
EQUITY_CSV = STATE_DIR / "equity_history.csv"
RESET_FILE = STATE_DIR / "peak_reset.json"
ALL = "ALL"
SAFE = "BIL"  # where throttled money waits
MAX_GROSS = 1.0


# ---------------------------------------------------------------------------
# Pure math (tested offline)
# ---------------------------------------------------------------------------
def drawdown(equity: float, history: list, start: float) -> tuple[float, float]:
    """Return (drawdown from peak, peak). Peak includes the starting dollars."""
    peak = max([start, equity, *history])
    return (1.0 - equity / peak if peak > 0 else 0.0), peak


def throttle(dd: float, max_dd: float) -> float:
    return max(0.0, 1.0 - dd / max_dd) if max_dd > 0 else 1.0


def apply_throttle(targets: dict, m: float, universe: list) -> dict:
    """Scale risky weights by m; the freed share goes to BIL (if the strategy uses it)."""
    out = {s: w * m for s, w in targets.items() if s != SAFE}
    if SAFE in universe:
        rest = 1.0 - sum(out.values())
        if rest > 1e-9:
            out[SAFE] = rest
    return {s: w for s, w in out.items() if w > 1e-9}


def cap_gross(targets: dict, max_gross: float = MAX_GROSS) -> dict:
    gross = sum(abs(w) for w in targets.values())
    if gross > max_gross:
        return {s: w * max_gross / gross for s, w in targets.items()}
    return targets


def reduce_only(orders: list) -> list:
    """Keep only orders that lower exposure (sells)."""
    return [o for o in orders if o[1].startswith("sell")]


def data_age_hours(closes: pd.DataFrame, now: datetime | None = None) -> float:
    """Hours since the close (4 PM New York) of the newest daily bar."""
    now = now or datetime.now(timezone.utc)
    last = pd.Timestamp(closes.index[-1])
    if last.tzinfo is None:
        last = last.tz_localize("America/New_York")
    bar_close = last.tz_convert("America/New_York").normalize() + timedelta(hours=16)
    return (now - bar_close.to_pydatetime()).total_seconds() / 3600.0


# ---------------------------------------------------------------------------
# Kill switch (state/kill_switch.json)
# ---------------------------------------------------------------------------
def _write_json(path: Path, data) -> None:
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)  # atomic


def kill_state() -> dict:
    return _read_json(KILL_FILE)


def kill(reason: str, sleeve: str = ALL) -> None:
    state = kill_state()
    state[sleeve] = {"reason": reason, "at": datetime.now().isoformat(timespec="seconds")}
    _write_json(KILL_FILE, state)


def resume(sleeve: str | None = None) -> list:
    """Turn the kill switch off for one sub-account, or for everything (None).

    A resumed sub-account starts a fresh peak from today, otherwise its old
    drawdown would trip the limit again on the next run.
    """
    state = kill_state()
    cleared = list(state) if sleeve is None else [k for k in (sleeve,) if k in state]
    for k in cleared:
        state.pop(k)
    _write_json(KILL_FILE, state)
    resets = _read_json(RESET_FILE)
    for k in cleared:
        if k != ALL:
            resets[k] = datetime.now().date().isoformat()
    _write_json(RESET_FILE, resets)
    return cleared


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def peak_reset_date(sleeve: str) -> str | None:
    return _read_json(RESET_FILE).get(sleeve)


def killed(sleeve: str) -> str | None:
    """Reason the sub-account is killed, or None."""
    state = kill_state()
    hit = state.get(ALL) or state.get(sleeve)
    return hit["reason"] if hit else None


# ---------------------------------------------------------------------------
# Equity history (state/equity_history.csv): one row per sub-account per day
# ---------------------------------------------------------------------------
def load_history(sleeve: str, since_reset: bool = False) -> list[tuple[str, float]]:
    """Daily equity rows for a sub-account; since_reset skips rows before a resume."""
    if not EQUITY_CSV.exists():
        return []
    reset = peak_reset_date(sleeve) if since_reset else None
    with EQUITY_CSV.open() as f:
        return [(r["date"], float(r["equity"])) for r in csv.DictReader(f)
                if r["sleeve"] == sleeve and (reset is None or r["date"] >= reset)]


def peak_inputs(sleeve: str, capital: float | None, equity: float) -> tuple[list, float]:
    """(history, starting value) used for the drawdown peak, honouring a resume."""
    history = [e for _, e in load_history(sleeve, since_reset=True)]
    if peak_reset_date(sleeve):
        return history, (history[0] if history else equity)
    return history, capital or (history[0] if history else equity)


def record_equity(sleeve: str, day: str, equity: float) -> None:
    rows = []
    if EQUITY_CSV.exists():
        with EQUITY_CSV.open() as f:
            rows = [r for r in csv.DictReader(f) if not (r["sleeve"] == sleeve and r["date"] == day)]
    rows.append({"date": day, "sleeve": sleeve, "equity": f"{equity:.2f}"})
    rows.sort(key=lambda r: (r["date"], r["sleeve"]))
    STATE_DIR.mkdir(exist_ok=True)
    tmp = EQUITY_CSV.with_suffix(".tmp")
    with tmp.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["date", "sleeve", "equity"])
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, EQUITY_CSV)
