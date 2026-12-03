"""Daily news features from labelled articles, written to the lake as ordinary daily series (category "news").

Impact of one article = direction (-1/0/+1) x magnitude (1-3) x confidence weight x relevance weight.
Only articles with relevance >= 1 count. Because the number of articles per year varies hugely with the
sources collected (about 500 a year before 2025, thousands since), features are AVERAGES and SHARES, not sums:

    NEWS.NET.7D / NEWS.NET.30D      mean impact of relevant articles over the last 7 / 30 days (decay-weighted)
    NEWS.<CATEGORY>.30D             mean impact of that category's articles over 30 days (0 when none)
    NEWS.SHARE.<CATEGORY>.30D       that category's share of relevant articles over 30 days
    NEWS.COUNT.7D                   number of relevant articles in the last 7 days

An article dated D is used from D onward; lag 1 in the analysis means "published by yesterday".
Days with no relevant article in the window are left blank rather than zero, so a gap in collection does not
read as calm news.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .. import registry
from ..runlog import log
from .label import CATEGORIES
from .store import NewsStore

CONF_W = {1: 0.5, 2: 0.8, 3: 1.0}
REL_W = {0: 0.0, 1: 0.3, 2: 0.7, 3: 1.0}
MAIN = [c for c in CATEGORIES if c not in ("other",)]


def _ewm_mean(impact: pd.Series, weight: pd.Series, halflife: float, window: int) -> pd.Series:
    """Decay-weighted mean of daily impact sums over a trailing window; NaN when no articles in the window."""
    num = impact.rolling(window, min_periods=1).apply(
        lambda x: np.sum(x * 0.5 ** (np.arange(len(x))[::-1] / halflife)), raw=True)
    den = weight.rolling(window, min_periods=1).apply(
        lambda x: np.sum(x * 0.5 ** (np.arange(len(x))[::-1] / halflife)), raw=True)
    return (num / den).where(den > 0)


def build(lake) -> int:
    store = NewsStore(lake.root)
    df = store.labelled()
    if df.empty:
        log.info("news features: no labelled articles yet (run `ukpp news --label`)")
        return 0
    df = df[df["relevance"].astype(int) >= 1].copy()
    df["impact"] = (df["direction"].astype(float) * df["magnitude"].astype(float)
                    * df["confidence"].astype(int).map(CONF_W) * df["relevance"].astype(int).map(REL_W))
    df["w"] = df["relevance"].astype(int).map(REL_W)
    day = pd.date_range(df["pub_date"].min(), pd.Timestamp.today().normalize(), freq="D")
    g = df.groupby("pub_date")
    imp, w, cnt = (g["impact"].sum().reindex(day, fill_value=0.0), g["w"].sum().reindex(day, fill_value=0.0),
                   g.size().reindex(day, fill_value=0).astype(float))
    out = {
        "NEWS.NET.7D": _ewm_mean(imp, w, 3, 7),
        "NEWS.NET.30D": _ewm_mean(imp, w, 10, 30),
        "NEWS.COUNT.7D": cnt.rolling(7, min_periods=1).sum(),
    }
    total30 = cnt.rolling(30, min_periods=1).sum()
    for cat in MAIN:
        sub = df[df["category"] == cat].groupby("pub_date")
        ci = sub["impact"].sum().reindex(day, fill_value=0.0)
        cw = sub["w"].sum().reindex(day, fill_value=0.0)
        cc = sub.size().reindex(day, fill_value=0).astype(float)
        key = cat.upper()
        out[f"NEWS.{key}.30D"] = _ewm_mean(ci, cw, 10, 30).fillna(0.0).where(total30 > 0)
        out[f"NEWS.SHARE.{key}.30D"] = (cc.rolling(30, min_periods=1).sum() / total30).where(total30 > 0)
    frames = []
    for code, s in out.items():
        label = code.replace("NEWS.", "").replace(".", " ").lower()
        registry.define_series(code, f"News: {label}", "news", "index", "NEWS", region_code="GBR")
        s = s.dropna()
        frames.append(pd.DataFrame({"series_code": code, "obs_date": s.index, "value": s.round(5).values}))
    n = lake.write_daily(pd.concat(frames, ignore_index=True), replace_series=True)
    log.info("news features: %d relevant articles -> %d series, %d rows", len(df), len(out), n)
    return n
