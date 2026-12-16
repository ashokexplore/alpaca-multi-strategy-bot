"""Technical indicators used by the strategies.

All functions take a pandas Series of daily closing prices (oldest first)
and return a Series aligned to the same index.
"""
import pandas as pd


def sma(close: pd.Series, window: int) -> pd.Series:
    """Simple moving average, e.g. sma(close, 200) = 200-day average."""
    return close.rolling(window=window, min_periods=window).mean()


def rsi(close: pd.Series, window: int = 14) -> pd.Series:
    """Relative Strength Index (Wilder's smoothing), 0-100.

    Above 70 = overbought, below 30 = oversold.
    """
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()
    avg_loss = loss.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()
    rs = avg_gain / avg_loss
    out = 100 - (100 / (1 + rs))
    # When there were no losses at all, RSI is 100.
    out = out.where(avg_loss != 0, 100.0)
    return out


def total_return(close: pd.Series, window: int) -> pd.Series:
    """Return over the last `window` trading days (0.10 = +10%)."""
    return close / close.shift(window) - 1
