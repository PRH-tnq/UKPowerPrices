"""GB weather forecasts from Open-Meteo (free, no key, CC BY 4.0): what the short-term model can know about the
coming days' wind, temperature and sun.

Three jobs, all on the same points and formulas as the ERA5 archive (openmeteo.py), so the numbers are comparable:

1. Forecast now (`/v1/forecast`, 16 days ahead + the last 7 days): saved in data/lake/weather_fc/issued.parquet
   (issued, target, series_code, value), one issue per day, the last 120 kept.
2. Recent days: the archive (ERA5) runs about 6 days behind. The forecast service's analysis of the last 7 days fills
   that gap in the daily UK.WX.* series, marked flag=1 (provisional); the archive overwrites them as it catches up.
   Without this the short-term model would see week-old weather where it was trained on yesterday's.
3. Archived forecasts by lead time (`previous-runs-api`, from January 2024): what was forecast 1-7 days before each
   day, saved in data/lake/weather_fc/leads.parquet (lead, target, series_code, value). They train the short-term
   model on forecasts as they were, errors included, instead of on the weather that actually happened.
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from ..runlog import log
from .openmeteo import daily_features

FC_URL = "https://api.open-meteo.com/v1/forecast"
PREV_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
LEADS = range(1, 8)
LEADS_FROM = date(2024, 1, 1)
VARS = {"temperature_points": "temperature_2m", "wind_points": "wind_speed_100m", "solar_points": "shortwave_radiation"}
KEEP_ISSUES = 120


def _hourly(http, url, lat, lon, variables: list[str], **params) -> pd.DataFrame:
    js = http.get(url, params={"latitude": lat, "longitude": lon, "hourly": ",".join(variables), "timezone": "GMT",
                               "wind_speed_unit": "ms", **params}, timeout=120)
    h = js.get("hourly", {})
    idx = pd.to_datetime(h.get("time", []))
    return pd.DataFrame({v: pd.Series(h.get(v, []), index=idx, dtype="float64") for v in variables}, index=idx)


def _features(per_point: dict, cfg_wx: dict, suffix: str = "") -> pd.DataFrame:
    """per_point[(group, lat, lon)] = hourly frame -> daily UK.WX.* rows (same formulas as the archive)."""
    frames = {}
    for group, var in VARS.items():
        cols, weights = [], []
        for lat, lon, w in cfg_wx.get(group, []):
            df = per_point.get((group, lat, lon))
            if df is None or (var + suffix) not in df:
                continue
            cols.append(df[var + suffix].rename(f"{lat},{lon}"))
            weights.append(w)
        if cols:
            frames[group] = (pd.concat(cols, axis=1), pd.Series(weights).values / sum(weights))
    t = frames.get("temperature_points", (None, None))
    w = frames.get("wind_points", (None, None))
    s = frames.get("solar_points", (None, None))
    return daily_features(t[0], t[1], w[0], w[1], s[0], s[1])


def fetch_forecast(http, lake, cfg) -> int:
    wx = cfg.get("weather", default={})
    per_point = {}
    for group, var in VARS.items():
        for lat, lon, _ in wx.get(group, []):
            per_point[(group, lat, lon)] = _hourly(http, FC_URL, lat, lon, [var], past_days=7, forecast_days=16)
    feats = _features(per_point, wx)
    if feats.empty:
        return 0
    feats["obs_date"] = pd.to_datetime(feats["obs_date"])
    today = pd.Timestamp(date.today())
    # 1. the issue
    d = Path(lake.root) / "weather_fc"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "issued.parquet"
    iss = feats[feats["obs_date"] >= today].rename(columns={"obs_date": "target"}).assign(issued=today)
    old = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=iss.columns)
    allx = pd.concat([old[pd.to_datetime(old["issued"]) != today], iss], ignore_index=True)
    keep = sorted(pd.to_datetime(allx["issued"]).unique())[-KEEP_ISSUES:]
    allx[pd.to_datetime(allx["issued"]).isin(keep)].to_parquet(path, index=False)
    # 2. provisional recent days after the archive's last day
    last = lake.last_date("UK.WX.TEMP")
    recent = feats[(feats["obs_date"] < today) & (feats["obs_date"] > pd.Timestamp(last or date(1900, 1, 1)))]
    # a day is complete only if the forecast service covered all of it (the first and last days are partial)
    recent = recent[recent["obs_date"] > recent["obs_date"].min()] if len(recent) else recent
    n = lake.write_daily(recent.assign(flag=1)) if len(recent) else 0
    log.info("Open-Meteo forecast: %d days ahead issued %s; %d provisional recent rows", iss["target"].nunique(),
             today.date(), n)
    return len(iss) + n


def fetch_leads(http, lake, cfg, end: date | None = None) -> int:
    """Archived 1-7 day forecasts, from LEADS_FROM or the last target already stored, in 3-month chunks."""
    wx = cfg.get("weather", default={})
    d = Path(lake.root) / "weather_fc"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "leads.parquet"
    old = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=["lead", "target", "series_code", "value"])
    start = (pd.to_datetime(old["target"]).max().date() - timedelta(days=8)) if len(old) else LEADS_FROM
    end = end or date.today() - timedelta(days=1)
    if start >= end:
        return 0
    parts = []
    a = start
    while a <= end:
        b = min(end, a + timedelta(days=91))
        per_point = {}
        for group, var in VARS.items():
            names = [f"{var}_previous_day{k}" for k in LEADS]
            for lat, lon, _ in wx.get(group, []):
                per_point[(group, lat, lon)] = _hourly(http, PREV_URL, lat, lon, names, start_date=a.isoformat(),
                                                       end_date=b.isoformat())
        for k in LEADS:
            f = _features(per_point, wx, suffix=f"_previous_day{k}")
            if len(f):
                parts.append(f.rename(columns={"obs_date": "target"}).assign(lead=k))
        a = b + timedelta(days=1)
    if not parts:
        return 0
    new = pd.concat(parts, ignore_index=True)
    new["target"] = pd.to_datetime(new["target"])
    old["target"] = pd.to_datetime(old["target"])
    out = pd.concat([old, new], ignore_index=True).drop_duplicates(["lead", "target", "series_code"], keep="last")
    out[["lead", "target", "series_code", "value"]].to_parquet(path, index=False)
    log.info("Open-Meteo archived forecasts: %d rows %s -> %s (leads 1-7 days)", len(new), start, end)
    return len(new)


def read_issued(lake) -> pd.DataFrame:
    p = Path(lake.root) / "weather_fc" / "issued.parquet"
    return pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=["issued", "target", "series_code", "value"])


def read_leads(lake) -> pd.DataFrame:
    p = Path(lake.root) / "weather_fc" / "leads.parquet"
    return pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=["lead", "target", "series_code", "value"])
