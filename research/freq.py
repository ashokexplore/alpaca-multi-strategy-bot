import sys; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
from datetime import datetime, timezone, timedelta
import pandas as pd, config, strategies as S
from backtest import WARMUP
from data import get_daily_closes
names = ["momentum_rotation", "trend_voltarget", "trend_switch", "dip_buyer"]
syms = sorted({s for n in names for s in S.STRATEGIES[n][1]})
c = get_daily_closes(syms, start=datetime(2016,1,1,tzinfo=timezone.utc),
     end=datetime.now(timezone.utc)-timedelta(days=1), feed=config.BACKTEST_FEED).dropna()
band = config.REBALANCE_BAND
rows = {}
for n in names:
    fn, uni = S.STRATEGIES[n]; cc = c[uni]; ret = cc.pct_change().fillna(0)
    w = pd.Series(0.0, index=uni); days = 0; orders = 0; switches = 0; prev_set = None; turnover = 0
    for i in range(WARMUP, len(cc)-1):
        t = pd.Series(fn(cc.iloc[:i+1])).reindex(uni).fillna(0.0)
        diff = (t - w).abs(); trade = diff[diff > band]
        if len(trade): days += 1; orders += len(trade); turnover += diff.sum()
        held = frozenset(t[t > 0].index)
        if prev_set is not None and held != prev_set: switches += 1
        prev_set = held
        w = t.where(diff > band, w)  # only traded names move to target
        g = w * (1 + ret.iloc[i+1]); w = g / g.sum() if g.sum() > 0 else w
    yrs = (len(cc) - WARMUP) / 252
    rows[n] = {"days with trades / yr": f"{days/yrs:.0f}", "orders / yr": f"{orders/yrs:.0f}",
               "holdings changes / yr": f"{switches/yrs:.0f}", "turnover / yr": f"{turnover/yrs:.1f}x",
               "avg days between trades": f"{252*yrs/max(days,1):.1f}"}
print(pd.DataFrame(rows).to_string())
