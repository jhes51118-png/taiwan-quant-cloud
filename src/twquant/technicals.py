"""Technical studies of saved unadjusted close data; no fabricated sessions."""

from __future__ import annotations

import numpy as np
import pandas as pd

SOURCES = ("TWSE/OpenAPI", "TPEX/OpenAPI")


def wilder_rsi(s: pd.Series, n: int = 14) -> pd.Series:
    """Initial simple means followed by Wilder's 1/n smoothing; flat = 50."""
    d = s.astype(float).diff()
    up, down = d.clip(lower=0), -d.clip(upper=0)
    def smooth(x):
        out = pd.Series(np.nan, index=x.index, dtype=float)
        if len(x) > n:
            out.iloc[n:] = pd.concat(
                [pd.Series([x.iloc[1:n+1].mean()]), x.iloc[n+1:].reset_index(drop=True)],
                ignore_index=True,
            ).ewm(alpha=1/n, adjust=False).mean().to_numpy()
        return out
    gain, loss = smooth(up), smooth(down)
    rsi = 100 - 100/(1+gain/loss.where(loss.ne(0)))
    return rsi.mask(loss.eq(0) & gain.gt(0), 100).mask(loss.eq(0) & gain.eq(0), 50)


def bands_and_oscillators(frame: pd.DataFrame) -> pd.DataFrame:
    f = frame.sort_values("date").copy()
    c = f.close
    f["rsi"] = wilder_rsi(c)
    ma = c.rolling(20).mean()
    sd = c.rolling(20).std(ddof=0)
    f["band_upper"], f["band_middle"], f["band_lower"] = ma+2*sd, ma, ma-2*sd
    f["macd"] = c.ewm(span=12, adjust=False, min_periods=12).mean() - c.ewm(
        span=26, adjust=False, min_periods=26).mean()
    f["signal"] = f.macd.ewm(span=9, adjust=False, min_periods=9).mean()
    f["hist"] = f.macd - f.signal
    return f


def read_screen_history(db):
    # Limit history by observed market dates, not calendar time. Selecting by
    # source and date prevents older quotes from being mixed into latest signals.
    return pd.read_sql_query("""
        WITH dates AS (
            SELECT source, trade_date,
                ROW_NUMBER() OVER(PARTITION BY source ORDER BY trade_date DESC) n
            FROM (SELECT DISTINCT source, trade_date FROM prices WHERE source IN (?,?))
        )
        SELECT p.source,p.code,p.trade_date,p.close,p.volume_shares
        FROM dates JOIN prices p ON p.source=dates.source AND p.trade_date=dates.trade_date
        WHERE dates.n <= 150 AND p.close > 0
        ORDER BY p.source,p.code,p.trade_date
    """, db, params=SOURCES)


def screen_statistics(history: pd.DataFrame, include_rsi: bool = True) -> pd.DataFrame:
    h = history.sort_values(["source","code","trade_date"]).copy()
    keys = ["source","code"]
    grouped = h.groupby(keys, sort=False)
    prior = grouped.close.shift(20)
    h["ret20"] = (h.close/prior-1)*100
    h["ma20"] = grouped.close.transform(lambda v:v.rolling(20).mean())
    h["hi20"] = grouped.close.transform(lambda v:v.shift(1).rolling(20).max())
    avgvol = grouped.volume_shares.transform(lambda v:v.shift(1).rolling(20).mean())
    h["volume_ratio"] = h.volume_shares / avgvol.where(avgvol.gt(0))
    h["rsi14"] = grouped.close.transform(wilder_rsi) if include_rsi else np.nan
    h["over_ma20"] = h.close.gt(h.ma20) & h.ma20.notna()
    h["breakout20"] = h.close.gt(h.hi20) & h.hi20.notna()
    latest = h.groupby(keys, sort=False).tail(1)
    return latest[keys+["trade_date","ret20","ma20","volume_ratio","rsi14","over_ma20","breakout20"]]


def screen_filter(rows: pd.DataFrame, preset: str, rsi_min: float = 0,
                  rsi_max: float = 100, volume_floor: float = 0) -> pd.DataFrame:
    if preset == "收盤高於 MA20":
        rows = rows[rows.over_ma20.eq(True)]
    elif preset == "創近 20 筆收盤新高":
        rows = rows[rows.breakout20.eq(True)]
    elif preset == "RSI ≤ 30":
        rows = rows[rows.rsi14.le(30)]
    elif preset == "RSI ≥ 70":
        rows = rows[rows.rsi14.ge(70)]
    if rsi_min or rsi_max < 100:
        rows = rows[rows.rsi14.between(rsi_min,rsi_max)]
    if volume_floor:
        rows = rows[rows.volume_ratio.ge(volume_floor)]
    return rows


def compare_base100(history: pd.DataFrame, codes: list[str], count: int = 0) -> pd.DataFrame:
    """Intersect dates before rebasing; never fill a missing observation."""
    codes = list(dict.fromkeys(codes))
    if not codes or history.empty:
        return pd.DataFrame(columns=codes)
    closes = history[history.code.isin(codes)].pivot(index="trade_date",columns="code",values="close")
    aligned = closes.reindex(columns=codes).sort_index().dropna()
    aligned = aligned.loc[aligned.gt(0).all(axis=1)]
    if count:
        aligned = aligned.tail(count)
    return aligned.div(aligned.iloc[0]).mul(100) if len(aligned) else aligned
