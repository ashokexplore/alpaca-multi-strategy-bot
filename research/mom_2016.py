import sys; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
from datetime import datetime, timezone, timedelta
import config, strategies as S, backtest as B
from data import get_daily_closes
# Biggest US companies as known at the START of 2016 (no hindsight)
U2016 = ["AAPL", "GOOGL", "MSFT", "XOM", "AMZN", "META", "JNJ", "GE", "WFC", "JPM"]
syms = sorted(set(U2016 + S.MOMENTUM_UNIVERSE + ["QQQ", "BIL", "SPY"]))
c = get_daily_closes(syms, start=datetime(2016,1,1,tzinfo=timezone.utc),
                     end=datetime.now(timezone.utc)-timedelta(days=1), feed=config.BACKTEST_FEED).dropna()
res = {"SPY": B.run_backtest(lambda x: {"SPY":1.0}, c[["SPY"]])}
res["hindsight list (today's winners)"] = B.run_backtest(S.momentum_rotation, c[["QQQ","BIL"]+S.MOMENTUM_UNIVERSE])
S.MOMENTUM_UNIVERSE = U2016
res["2016 top-10 list (no hindsight)"] = B.run_backtest(S.momentum_rotation, c[["QQQ","BIL"]+U2016])
import pandas as pd
print(pd.DataFrame({k: B.stats(v) for k,v in res.items()}).to_string())
