"""Deterministic indicator calculations over completed candles only."""

from __future__ import annotations

import numpy as np
import pandas as pd


def feature_frame(candles: list[dict]) -> pd.DataFrame:
    if not candles:
        return pd.DataFrame()
    df = (
        pd.DataFrame(candles)
        .sort_values("epoch")
        .drop_duplicates("epoch", keep="last")
        .reset_index(drop=True)
    )
    close, high, low = (
        df.close.astype(float),
        df.high.astype(float),
        df.low.astype(float),
    )
    for n in (9, 21, 50, 200):
        df[f"ema{n}"] = close.ewm(span=n, adjust=False).mean()
    delta = close.diff()
    gain, loss = delta.clip(lower=0), -delta.clip(upper=0)
    rs = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean() / loss.ewm(
        alpha=1 / 14, min_periods=14, adjust=False
    ).mean().replace(0, np.nan)
    df["rsi14"] = 100 - 100 / (1 + rs)
    ema12, ema26 = (
        close.ewm(span=12, adjust=False).mean(),
        close.ewm(span=26, adjust=False).mean(),
    )
    df["macd"] = ema12 - ema26
    df["macd_signal"] = df.macd.ewm(span=9, adjust=False).mean()
    prev = close.shift(1)
    tr = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    df["atr14"] = tr.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    mid = close.rolling(20, min_periods=20).mean()
    std = close.rolling(20, min_periods=20).std(ddof=0)
    df["bb_upper"], df["bb_lower"] = mid + 2 * std, mid - 2 * std
    df["bb_width"] = (df.bb_upper - df.bb_lower) / mid.replace(0, np.nan)
    up, down = high.diff(), -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    plus_di = 100 * plus_dm.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean() / df.atr14
    minus_di = 100 * minus_dm.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean() / df.atr14
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    df["adx14"] = dx.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    df["donchian_high"] = high.rolling(20, min_periods=20).max().shift(1)
    df["donchian_low"] = low.rolling(20, min_periods=20).min().shift(1)
    range14 = high.rolling(14, min_periods=14).max() - low.rolling(14, min_periods=14).min()
    df["stochastic14"] = (
        100 * (close - low.rolling(14, min_periods=14).min()) / range14.replace(0, np.nan)
    )
    # A pivot at t-2 is marked only once the two later candles have confirmed it.
    df["swing_high"] = high.shift(2).eq(high.rolling(5, min_periods=5).max())
    df["swing_low"] = low.shift(2).eq(low.rolling(5, min_periods=5).min())
    df["recent_high"] = high.rolling(20, min_periods=20).max()
    df["recent_low"] = low.rolling(20, min_periods=20).min()
    df["volatility_percentile"] = df.atr14.rolling(100, min_periods=30).rank(pct=True)
    df["return"] = close.pct_change()
    df["log_return"] = np.log(close / close.shift(1))
    df["rolling_z"] = (close - close.rolling(20, min_periods=20).mean()) / close.rolling(
        20, min_periods=20
    ).std(ddof=0).replace(0, np.nan)
    timestamps = pd.to_datetime(df.epoch, unit="s", utc=True)
    df["hour_utc"] = timestamps.dt.hour
    df["day_of_week_utc"] = timestamps.dt.day_of_week
    return df
