"""Build docs/equity_curve.svg and print the README stats table.

Runs each live strategy with the same drawdown limit it uses live, on Alpaca
SIP daily data, and draws the growth of $1,000 next to SPY and QQQ.
Usage:  python research/make_chart.py
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from backtest import run_backtest, worst_years  # noqa: E402
from data import get_daily_closes  # noqa: E402
from strategies import STRATEGIES  # noqa: E402

LIVE = [  # (name, drawdown limit used live, colour)
    ("hot_momentum", 0.50, "#e4572e"),
    ("momentum_rotation", 0.30, "#7b2cbf"),
    ("leveraged_trend", 0.30, "#f0a202"),
    ("trend_voltarget", 0.30, "#17a398"),
]
BENCH = [("QQQ", "#8d99ae"), ("SPY", "#2b2d42")]

names = [n for n, _, _ in LIVE]
symbols = sorted({s for n in names for s in STRATEGIES[n][1]} | {"SPY", "QQQ"})
start = datetime(2016, 1, 1, tzinfo=timezone.utc)
end = datetime.now(timezone.utc) - timedelta(days=1)
closes = get_daily_closes(symbols, start=start, end=end, feed=config.BACKTEST_FEED).dropna()

curves = {}
for name, dd, _ in LIVE:
    fn, uni = STRATEGIES[name]
    curves[name] = run_backtest(fn, closes[uni], 5.0, dd)
for sym, _ in BENCH:
    curves[f"{sym} buy & hold"] = run_backtest(lambda c, s=sym: {s: 1.0}, closes[[sym]], 5.0)

# ---- stats table (markdown) ----
print("| Strategy | Annual return | Worst drop | Sharpe | $1,000 became | 2020 | 2022 |")
print("|---|--:|--:|--:|--:|--:|--:|")
for name, c in curves.items():
    d = c.pct_change().dropna()
    yrs = (c.index[-1] - c.index[0]).days / 365.25
    y = worst_years(c); y.index = y.index.year
    print(f"| {name} | {c.iloc[-1] ** (1 / yrs) - 1:+.1%} | {(c / c.cummax() - 1).min():.0%} | "
          f"{d.mean() / d.std() * 252 ** 0.5:.2f} | ${1000 * c.iloc[-1]:,.0f} | "
          f"{y.get(2020, 0):+.0%} | {y.get(2022, 0):+.0%} |")
first, last = next(iter(curves.values())).index[[0, -1]]
print(f"\nPeriod {first.date()} to {last.date()}")

# ---- SVG chart, log scale ----
import math  # noqa: E402

W, H, L, R, T, B = 900, 460, 70, 190, 50, 50
weekly = {k: v.resample("W").last() for k, v in curves.items()}
idx = next(iter(weekly.values())).index
lo, hi = math.log10(0.8), math.log10(max(v.max() for v in weekly.values()) * 1.15)
x = lambda i: L + (W - L - R) * i / (len(idx) - 1)  # noqa: E731
yv = lambda v: T + (H - T - B) * (1 - (math.log10(v) - lo) / (hi - lo))  # noqa: E731

out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Helvetica,Arial,sans-serif">',
       f'<rect width="{W}" height="{H}" rx="12" fill="#ffffff"/>',
       f'<text x="{L}" y="30" font-size="18" font-weight="bold" fill="#2b2d42">Growth of $1,000 (backtest, log scale)</text>']
for usd in (1000, 2000, 5000, 10000, 20000, 50000, 100000):
    v = usd / 1000
    if lo <= math.log10(v) <= hi:
        out.append(f'<line x1="{L}" x2="{W - R}" y1="{yv(v):.1f}" y2="{yv(v):.1f}" stroke="#e5e5e5"/>')
        out.append(f'<text x="{L - 8}" y="{yv(v) + 4:.1f}" font-size="12" text-anchor="end" fill="#666">${usd:,}</text>')
for i, d in enumerate(idx):
    if d.month == 1 and d.day <= 7 and d.year % 2 == 0:
        out.append(f'<text x="{x(i):.1f}" y="{H - B + 20}" font-size="12" text-anchor="middle" fill="#666">{d.year}</text>')
colours = {n: c for n, _, c in LIVE} | {f"{s} buy & hold": c for s, c in BENCH}
labels = []
for name, s in weekly.items():
    pts = " ".join(f"{x(i):.1f},{yv(v):.1f}" for i, v in enumerate(s.values))
    dash = ' stroke-dasharray="5 4"' if "buy & hold" in name else ""
    out.append(f'<polyline points="{pts}" fill="none" stroke="{colours[name]}" stroke-width="2.2"{dash}/>')
    labels.append((yv(s.iloc[-1]), name, s.iloc[-1], colours[name]))
labels.sort()
prev = -99
for ypos, name, v, col in labels:  # end labels, nudged apart
    ypos = max(ypos, prev + 16); prev = ypos
    out.append(f'<text x="{W - R + 8}" y="{ypos + 4:.1f}" font-size="12" fill="{col}" font-weight="bold">'
               f"{name.replace('&', '&amp;')} ${1000 * v:,.0f}</text>")
out.append(f'<text x="{L}" y="{H - 12}" font-size="11" fill="#999">Hypothetical results with 0.05% cost per trade and the live drawdown limits. '
           f'Past performance does not predict future results.</text>')
out.append("</svg>")
(ROOT / "docs" / "equity_curve.svg").write_text("\n".join(out))
print("wrote docs/equity_curve.svg")
