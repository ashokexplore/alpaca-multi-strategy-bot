"""Trading strategies.

Each strategy is a function that receives a DataFrame of daily closes
(one column per symbol, oldest row first, last row = today) and returns
target portfolio weights, e.g. {"QQQ": 0.6, "SPY": 0.4}. Weights add up to 1.0.

To add your own strategy: write a function with the same signature,
list the symbols it needs, and register it in STRATEGIES at the bottom.
"""
import pandas as pd

from indicators import rsi, sma, total_return


def _last(series: pd.Series) -> float:
    return float(series.iloc[-1])


# --------------------------------------------------------------------------
# 1. Trend switch (low risk)
#    SPY above 200-day average -> 60% QQQ + 40% SPY, otherwise 100% BIL.
# --------------------------------------------------------------------------
def trend_switch(closes: pd.DataFrame) -> dict:
    spy = closes["SPY"]
    if _last(spy) > _last(sma(spy, 200)):
        return {"QQQ": 0.6, "SPY": 0.4}
    return {"BIL": 1.0}


# --------------------------------------------------------------------------
# 2. Daily dip buyer (medium risk) - the "fixed" version with downtrend guard
#    SPY below 200-day avg -> BIL
#    else SPY 10-day RSI < 30 -> QQQ (buy the dip)
#    else SPY 10-day RSI > 70 -> BIL (overheated)
#    otherwise -> SPY
# --------------------------------------------------------------------------
def dip_buyer(closes: pd.DataFrame) -> dict:
    spy = closes["SPY"]
    if _last(spy) < _last(sma(spy, 200)):
        return {"BIL": 1.0}
    spy_rsi = _last(rsi(spy, 10))
    if spy_rsi < 30:
        return {"QQQ": 1.0}
    if spy_rsi > 70:
        return {"BIL": 1.0}
    return {"SPY": 1.0}


# --------------------------------------------------------------------------
# 3. Big-tech momentum rotation (medium-high risk, individual stocks)
#    QQQ below 200-day avg -> BIL
#    else hold the 3 stocks with the best 3-month (63-day) return,
#    only if that return is positive; equal weight.
# --------------------------------------------------------------------------
MOMENTUM_UNIVERSE = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO"]
MOMENTUM_TOP_N = 3


def momentum_rotation(closes: pd.DataFrame) -> dict:
    qqq = closes["QQQ"]
    if _last(qqq) < _last(sma(qqq, 200)):
        return {"BIL": 1.0}
    scores = {}
    for sym in MOMENTUM_UNIVERSE:
        r = _last(total_return(closes[sym], 63))
        if pd.notna(r) and r > 0:
            scores[sym] = r
    if not scores:
        return {"BIL": 1.0}
    winners = sorted(scores, key=scores.get, reverse=True)[:MOMENTUM_TOP_N]
    weight = 1.0 / len(winners)
    return {sym: weight for sym in winners}


def _vol(series: pd.Series, window: int = 20) -> float:
    """Annualized volatility of daily returns over the last `window` days."""
    v = series.pct_change().iloc[-window:].std() * (252 ** 0.5)
    return float(v) if pd.notna(v) and v > 0 else float("nan")


def _scaled(sym: str, target_vol: float, vol: float) -> dict:
    """Put min(1, target_vol / vol) in `sym`, the rest in BIL."""
    w = 1.0 if not vol == vol else min(1.0, target_vol / vol)  # vol==vol is False for NaN
    return {sym: w, "BIL": 1.0 - w} if w < 1.0 else {sym: 1.0}


# --------------------------------------------------------------------------
# 4. Dual momentum (Gary Antonacci's "Global Equities Momentum", low-medium risk)
#    If US stocks beat T-bills over 12 months -> hold the stronger of
#    US (SPY) or international (EFA); otherwise hold bonds (AGG).
# --------------------------------------------------------------------------
def dual_momentum(closes: pd.DataFrame) -> dict:
    r = {s: _last(total_return(closes[s], 252)) for s in ("SPY", "EFA", "BIL")}
    if any(pd.isna(v) for v in r.values()):
        return {"BIL": 1.0}
    if r["SPY"] > r["BIL"]:
        return {"SPY": 1.0} if r["SPY"] >= r["EFA"] else {"EFA": 1.0}
    return {"AGG": 1.0}


# --------------------------------------------------------------------------
# 5. Sector rotation (medium risk, ETFs only - less hindsight bias than
#    hand-picked stocks). SPY above 200-day avg -> hold the 3 sector ETFs
#    with the best 6-month return (if positive); otherwise BIL.
# --------------------------------------------------------------------------
SECTORS = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB"]


def sector_rotation(closes: pd.DataFrame) -> dict:
    spy = closes["SPY"]
    if _last(spy) < _last(sma(spy, 200)):
        return {"BIL": 1.0}
    scores = {s: _last(total_return(closes[s], 126)) for s in SECTORS}
    scores = {s: v for s, v in scores.items() if pd.notna(v) and v > 0}
    if not scores:
        return {"BIL": 1.0}
    winners = sorted(scores, key=scores.get, reverse=True)[:3]
    return {s: 1.0 / len(winners) for s in winners}


# --------------------------------------------------------------------------
# 6. Trend + volatility targeting (medium risk)
#    QQQ above 200-day avg -> QQQ, sized so expected volatility is ~18%/yr
#    (calm markets: fully invested; turbulent: partly in BIL). Else BIL.
# --------------------------------------------------------------------------
def trend_voltarget(closes: pd.DataFrame) -> dict:
    qqq = closes["QQQ"]
    if _last(qqq) < _last(sma(qqq, 200)):
        return {"BIL": 1.0}
    return _scaled("QQQ", 0.18, _vol(qqq))


# --------------------------------------------------------------------------
# 7. Leveraged trend (VERY HIGH RISK - 3x leveraged ETF)
#    Same as #6 but holds TQQQ (3x daily Nasdaq-100), sized to ~35% vol.
#    Leveraged ETFs can lose 30-50%+ quickly. Educational / paper only.
# --------------------------------------------------------------------------
def leveraged_trend(closes: pd.DataFrame) -> dict:
    qqq = closes["QQQ"]
    if _last(qqq) < _last(sma(qqq, 200)):
        return {"BIL": 1.0}
    return _scaled("TQQQ", 0.35, _vol(closes["TQQQ"]))


# --------------------------------------------------------------------------
# 8. Hot momentum (VERY HIGH RISK - concentrated stocks, no market filter)
#    Every day, score 30 large US stocks on the average of their 1-, 3- and
#    6-month returns; hold the top 3 (positive scores only), equal weight.
#    No "go to BIL" rule: it stays invested in falling markets too.
#    Backtest 2016-2026: +51.6%/yr, worst drop -46% with THIS list, but only
#    +18.4%/yr on the 20 largest stocks of Jan 2016 (the list has hindsight).
# --------------------------------------------------------------------------
HOT_UNIVERSE = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX",
                "ORCL", "CRM", "ADBE", "QCOM", "MU", "JPM", "V", "MA", "LLY", "UNH",
                "JNJ", "XOM", "CVX", "COST", "HD", "WMT", "PG", "CAT", "GE", "BA"]
HOT_TOP_N = 3


def hot_momentum(closes: pd.DataFrame) -> dict:
    px = closes[HOT_UNIVERSE]
    last = px.iloc[-1]
    score = sum(last / px.iloc[-1 - n] - 1 for n in (21, 63, 126)) / 3
    score = score[score > 0].dropna().sort_values(ascending=False).head(HOT_TOP_N)
    if score.empty:
        return {"BIL": 1.0}
    return {sym: 1.0 / len(score) for sym in score.index}


# --------------------------------------------------------------------------
# Registry: name -> (function, symbols the strategy needs or may hold)
# --------------------------------------------------------------------------
STRATEGIES = {
    "trend_switch": (trend_switch, ["SPY", "QQQ", "BIL"]),
    "dip_buyer": (dip_buyer, ["SPY", "QQQ", "BIL"]),
    "momentum_rotation": (momentum_rotation, ["QQQ", "BIL"] + MOMENTUM_UNIVERSE),
    "dual_momentum": (dual_momentum, ["SPY", "EFA", "AGG", "BIL"]),
    "sector_rotation": (sector_rotation, ["SPY", "BIL"] + SECTORS),
    "trend_voltarget": (trend_voltarget, ["QQQ", "BIL"]),
    "leveraged_trend": (leveraged_trend, ["QQQ", "TQQQ", "BIL"]),
    "hot_momentum": (hot_momentum, HOT_UNIVERSE + ["BIL"]),
}
