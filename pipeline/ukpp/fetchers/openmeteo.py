"""GB weather drivers from Open-Meteo's ERA5 archive (free, no key, CC BY 4.0).

Weather is the largest short-run driver of GB power prices (wind output,
heating demand, solar), so these are first-class features for correlation and
forecasting. History from 1995 is fetched in 4-year chunks per point.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from ..runlog import log

URL = "https://archive-api.open-meteo.com/v1/archive"
HDD_BASE = 15.5
WIND_RATED = 13.0  # m/s, typical rated speed — power index saturates above


def _fetch_point(http, lat, lon, var, start: date, end: date) -> pd.Series:
    parts = []
    a = start
    while a <= end:
        b = min(end, date(a.year + 3, 12, 31))
        js = http.get(URL, params={"latitude": lat, "longitude": lon, "start_date": a.isoformat(),
                                   "end_date": b.isoformat(), "hourly": var, "timezone": "GMT",
                                   "wind_speed_unit": "ms"}, timeout=120)
        h = js.get("hourly", {})
        parts.append(pd.Series(h.get(var, []), index=pd.to_datetime(h.get("time", [])), dtype="float64"))
        a = b + timedelta(days=1)
    return pd.concat(parts) if parts else pd.Series(dtype="float64")


def _weighted(http, points, var, start, end) -> pd.DataFrame:
    frames, weights = [], []
    for lat, lon, w in points:
        s = _fetch_point(http, lat, lon, var, start, end)
        frames.append(s.rename(f"{lat},{lon}"))
        weights.append(w)
    df = pd.concat(frames, axis=1)
    return df, np.array(weights) / np.sum(weights)


def daily_features(temp_df, tw, wind_df, ww, solar_df, sw) -> pd.DataFrame:
    out = []
    if temp_df is not None and not temp_df.empty:
        t = (temp_df * tw).sum(axis=1, min_count=1)
        td = t.resample("D").mean()
        out.append(pd.DataFrame({"series_code": "UK.WX.TEMP", "obs_date": td.index, "value": td.values}))
        hdd = (HDD_BASE - td).clip(lower=0)
        out.append(pd.DataFrame({"series_code": "UK.WX.HDD", "obs_date": hdd.index, "value": hdd.values}))
    if wind_df is not None and not wind_df.empty:
        v = (wind_df * ww).sum(axis=1, min_count=1)
        vd = v.resample("D").mean()
        out.append(pd.DataFrame({"series_code": "UK.WX.WIND100", "obs_date": vd.index, "value": vd.values}))
        # power index per point (cut-out at 25 m/s), then weight
        idx = wind_df.clip(upper=WIND_RATED).pow(3) / WIND_RATED ** 3
        idx = idx.where(wind_df < 25, 0.0)
        pi = (idx * ww).sum(axis=1, min_count=1).resample("D").mean()
        out.append(pd.DataFrame({"series_code": "UK.WX.WINDPOWER", "obs_date": pi.index, "value": pi.values}))
    if solar_df is not None and not solar_df.empty:
        r = (solar_df * sw).sum(axis=1, min_count=1)
        rd = r.resample("D").sum(min_count=20) * 3600 / 1e6  # W/m2 hourly -> MJ/m2/day
        out.append(pd.DataFrame({"series_code": "UK.WX.SOLAR", "obs_date": rd.index, "value": rd.values}))
    return pd.concat(out, ignore_index=True).dropna(subset=["value"]) if out else pd.DataFrame()


def fetch(http, lake, cfg, start: date, end: date) -> int:
    last = lake.last_date("UK.WX.TEMP")
    since = max(start, last - timedelta(days=7)) if last else start
    end = min(end, date.today() - timedelta(days=6))  # ERA5 lags ~5 days
    if since > end:
        return 0
    wx = cfg.get("weather", default={})
    tdf, tw = _weighted(http, wx.get("temperature_points", []), "temperature_2m", since, end)
    wdf, ww = _weighted(http, wx.get("wind_points", []), "wind_speed_100m", since, end)
    sdf, sw = _weighted(http, wx.get("solar_points", []), "shortwave_radiation", since, end)
    feats = daily_features(tdf, tw, wdf, ww, sdf, sw)
    n = lake.write_daily(feats)
    log.info("Open-Meteo: %d rows %s -> %s", n, since, end)
    return n
