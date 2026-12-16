"""Download daily closing prices from Alpaca."""
from datetime import datetime, timedelta, timezone

import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

import config


def get_daily_closes(symbols, start: datetime, end: datetime | None = None,
                     feed: str = "iex") -> pd.DataFrame:
    """Return a DataFrame of split/dividend-adjusted daily closes.

    Rows = trading days (oldest first), columns = symbols.
    """
    client = StockHistoricalDataClient(config.API_KEY, config.SECRET_KEY)
    request = StockBarsRequest(
        symbol_or_symbols=list(symbols),
        timeframe=TimeFrame.Day,
        start=start,
        end=end,
        adjustment=Adjustment.ALL,
        feed=DataFeed(feed),
    )
    bars = client.get_stock_bars(request).df
    if bars.empty:
        raise RuntimeError("No price data returned. Check your API keys and symbols.")
    closes = bars["close"].unstack(level="symbol")
    closes.index = pd.to_datetime(closes.index).tz_convert("America/New_York").normalize()
    closes = closes.sort_index().ffill()
    missing = [s for s in symbols if s not in closes.columns]
    if missing:
        raise RuntimeError(f"No data for: {missing}")
    return closes[list(symbols)]


def recent_closes(symbols, days: int = 420, feed: str = "iex") -> pd.DataFrame:
    """Enough history (default ~14 months) for 200-day averages."""
    start = datetime.now(timezone.utc) - timedelta(days=days)
    return get_daily_closes(symbols, start=start, feed=feed)
