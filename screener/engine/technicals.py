"""Technical metrics computed from daily bars. Each function takes one stock's daily DataFrame
(DatetimeIndex, columns open/high/low/close/volume) and returns plain numbers, so results are easy to
store, sort and filter."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..sources.kite import to_weekly

DAYS_3M, DAYS_6M = 63, 126  # trading days


def ema(s: pd.Series, span: int) -> pd.Series:
    return s.ewm(span=span, adjust=False, min_periods=span).mean()


def slope_pct(s: pd.Series) -> float | None:
    """Least-squares slope of a series, as % change per year relative to its mean. Positive means trending up."""
    s = s.dropna()
    if len(s) < 20:
        return None
    x = np.arange(len(s))
    m = np.polyfit(x, s.values, 1)[0]
    return float(m * 252 / s.mean() * 100)


def relative_strength(close: pd.Series, bench: pd.Series) -> dict:
    """Comparative relative strength: stock price divided by Nifty 500."""
    rs = (close / bench.reindex(close.index).ffill()).dropna()
    out = {"rs_change_3m": None, "rs_change_6m": None, "rs_slope_3m": None, "rs_slope_6m": None, "rs_above_50dma": None}
    if len(rs) > DAYS_3M:
        out["rs_change_3m"] = float((rs.iloc[-1] / rs.iloc[-DAYS_3M - 1] - 1) * 100)
        out["rs_slope_3m"] = slope_pct(rs.iloc[-DAYS_3M:])
    if len(rs) > DAYS_6M:
        out["rs_change_6m"] = float((rs.iloc[-1] / rs.iloc[-DAYS_6M - 1] - 1) * 100)
        out["rs_slope_6m"] = slope_pct(rs.iloc[-DAYS_6M:])
    if len(rs) >= 50:
        out["rs_above_50dma"] = float(rs.iloc[-1] > rs.iloc[-50:].mean())
    return out


def ema_cross(close: pd.Series, fast: int = 50, slow: int = 200) -> dict:
    """Golden cross: fast EMA crossing above slow EMA. Reports days since the latest upward cross."""
    f, s = ema(close, fast), ema(close, slow)
    diff = (f - s).dropna()
    out = {"ema50": None, "ema200": None, "ema50_above_200": None, "days_since_golden_cross": None, "ema_gap_pct": None}
    if diff.empty:
        return out
    out.update(ema50=float(f.iloc[-1]), ema200=float(s.iloc[-1]), ema50_above_200=float(diff.iloc[-1] > 0),
               ema_gap_pct=float(diff.iloc[-1] / s.iloc[-1] * 100))
    above = diff > 0
    crosses = np.flatnonzero(above.values[1:] & ~above.values[:-1])
    if len(crosses) and above.iloc[-1]:
        out["days_since_golden_cross"] = float(len(diff) - 1 - (crosses[-1] + 1))
    return out


def rsi(close: pd.Series, period: int = 14) -> float | None:
    """Wilder's RSI on daily closes (the standard 14-day RSI shown by Kite and TradingView)."""
    if len(close) <= period * 3:
        return None
    delta = close.diff().dropna()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    g, l = gain.iloc[-1], loss.iloc[-1]
    if l == 0:
        return 100.0
    return float(100 - 100 / (1 + g / l))


def weekly_volume(daily: pd.DataFrame, weeks: int = 20) -> dict:
    """Latest completed week's volume versus the average of the previous `weeks` weeks."""
    w = to_weekly(daily)
    last_day = daily.index[-1]
    if len(w) and last_day.weekday() < 4:   # the latest week is still in progress
        w = w.iloc[:-1]
    out = {"week_volume": None, "avg_week_volume_20": None, "week_volume_ratio": None}
    if len(w) > weeks:
        prior = w["volume"].iloc[-weeks - 1:-1].mean()
        out.update(week_volume=float(w["volume"].iloc[-1]), avg_week_volume_20=float(prior),
                   week_volume_ratio=float(w["volume"].iloc[-1] / prior) if prior else None)
    return out


def compute(daily: pd.DataFrame, bench_close: pd.Series) -> dict:
    daily = daily.sort_index()
    close = daily["close"]
    out = {"close": float(close.iloc[-1]), "bars": float(len(daily))}
    for days, label in ((DAYS_3M, "3m"), (DAYS_6M, "6m"), (252, "1y")):
        out[f"return_{label}"] = float((close.iloc[-1] / close.iloc[-days - 1] - 1) * 100) if len(close) > days else None
    recent = daily.iloc[-21:]
    out["avg_traded_value_1m_lakh"] = float((recent["close"] * recent["volume"]).mean() / 1e5)
    out["zero_volume_days_10"] = float((daily["volume"].iloc[-10:] <= 0).sum())
    out["days_since_last_bar"] = float((pd.Timestamp.today().normalize() - daily.index[-1].normalize()).days)
    out["rsi_14"] = rsi(close)
    out["from_52w_high_pct"] = float((close.iloc[-1] / close.iloc[-252:].max() - 1) * 100)
    out.update(relative_strength(close, bench_close))
    out.update(ema_cross(close))
    out.update(weekly_volume(daily))
    return out
