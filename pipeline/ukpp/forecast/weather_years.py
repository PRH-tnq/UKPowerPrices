"""Weather years for the hourly long-term model: 1995 onwards from reanalysis, not just the last three years.

Why. A future month's price depends on how windy, sunny and cold it turns out to be. The hourly model drew that
from the last three years' half-hours only, so its bands reflected three weathers. A still year like 2021 (wind
output 8% below normal) or a cold winter like 2010 shifts the annual price a good deal; a fair band needs the full
range.

How. The half-hourly history (2019 on) is too short, but Open-Meteo's ERA5 reanalysis gives daily GB wind power,
solar radiation and heating degree-days since 1995 (already in the lake: UK.WX.WINDPOWER, UK.WX.SOLAR, UK.WX.HDD).
For each past year Y and month m, a recent actual month of the same calendar month supplies the half-hourly shapes
(demand, wind, solar, nuclear), and each day is moved to year Y's weather on the same day of the month:
    wind   daily output per MW from the wind power index (quadratic fit on 2019 on; correlation 0.95); each
           half-hour shifted by the difference from the base day, kept within 0 and 1
    solar  daily output per MW from radiation (linear fit; correlation 0.95); half-hours scaled by the ratio
    demand + 0.37 GW per heating degree-day above the base day (fitted within months, so weather not trend)
    nuclear as the base month (availability is not weather)
The three most recent actual years stay as they are. Each simulated path then keeps one weather year for a whole
calendar year (hourly.simulate), so a still year lowers all of its months together.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import hourly as H

START_YEAR = 1995
CODES = {"wind": "UK.WX.WINDPOWER", "solar": "UK.WX.SOLAR", "hdd": "UK.WX.HDD"}


def daily_weather(lake) -> pd.DataFrame:
    d = lake.read_daily(codes=list(CODES.values()))
    if d.empty:
        return pd.DataFrame()
    w = d.pivot_table(index="obs_date", columns="series_code", values="value")
    w.index = pd.to_datetime(w.index)
    return w.rename(columns={v: k for k, v in CODES.items()})


def calibrate(hh: pd.DataFrame, wx: pd.DataFrame) -> dict | None:
    """Daily fits of output per MW (wind, solar) and demand on the reanalysis weather, over the half-hourly years."""
    day = hh.groupby("settlement_date")[["cf_wind", "cf_solar", "demand"]].mean()
    j = day.join(wx, how="inner").dropna()
    if len(j) < 365 or not {"wind", "solar", "hdd"} <= set(j.columns):
        return None
    wind = np.polyfit(j["wind"], j["cf_wind"], 2)
    solar = np.polyfit(j["solar"], j["cf_solar"], 1)
    ym = j.index.to_period("M")
    dd = j["demand"] - j.groupby(ym)["demand"].transform("mean")
    hd = j["hdd"] - j.groupby(ym)["hdd"].transform("mean")
    slope = float(np.polyfit(hd, dd, 1)[0]) if hd.std() > 0 else 0.0
    return {"wind": wind, "solar": solar, "demand_per_hdd": max(slope, 0.0), "days": int(len(j)),
            "r_wind": round(float(j["cf_wind"].corr(j["wind"])), 3), "r_solar": round(float(j["cf_solar"].corr(j["solar"])), 3)}


def _day_of(y: int, m: int, d: int) -> pd.Timestamp:
    return pd.Timestamp(y, m, min(d, pd.Timestamp(y, m, 1).days_in_month))


def build(hh: pd.DataFrame, wx: pd.DataFrame, base_years: int = H.PROFILE_YEARS, start: int = START_YEAR,
          until: pd.Timestamp | None = None) -> tuple[dict, dict]:
    """Profiles keyed (weather year, month) as hourly.profiles gives, for every year from `start` whose month is
    complete in the reanalysis (and before `until`), plus the recent actual years. Falls back to the actual years
    alone when the weather series are missing."""
    base = H.profiles(hh, base_years)
    cal = calibrate(hh, wx) if wx is not None and len(wx) else None
    if not base or cal is None:
        return base, {"weather_years": sorted({k[0] for k in base}), "source": "half-hourly history only"}
    w = wx.copy()
    if until is not None:
        w = w[w.index < until]
    base_years_by_month: dict[int, list[int]] = {}
    for (y, m) in sorted(base):
        base_years_by_month.setdefault(m, []).append(y)
    actual = {k[0] for k in base}
    out = dict(base)
    years = range(start, (w.index.max().year if len(w) else start) + 1)
    for Y in years:
        for m, bys in base_years_by_month.items():
            if (Y, m) in base:                       # an actual recent month: kept as it was
                continue
            n_days = pd.Timestamp(Y, m, 1).days_in_month
            span = w.loc[str(pd.Timestamp(Y, m, 1).date()):str(pd.Timestamp(Y, m, n_days).date())]
            if len(span.dropna()) < n_days:
                continue
            b = base[(bys[Y % len(bys)], m)]
            days = pd.to_datetime(b["day"])
            cf_w, cf_s, dem = b["cf_wind"].copy(), b["cf_solar"].copy(), b["demand"].copy()
            bw = wx.reindex(days.normalize().unique())
            for d0 in days.normalize().unique():
                idx = np.flatnonzero(days.normalize() == d0)
                tgt = span.loc[_day_of(Y, m, d0.day)]
                ref = bw.loc[d0] if d0 in bw.index else None
                # wind: target daily output per MW, half-hours shifted by the difference
                tw = float(np.clip(np.polyval(cal["wind"], tgt["wind"]), 0, 1))
                cf_w[idx] = np.clip(cf_w[idx] + (tw - cf_w[idx].mean()), 0, 1)
                # solar: scaled by the ratio (keeps night at zero)
                ts = float(np.clip(np.polyval(cal["solar"], tgt["solar"]), 0, 1))
                ms = cf_s[idx].mean()
                if ms > 1e-3:
                    cf_s[idx] = np.clip(cf_s[idx] * ts / ms, 0, 1)
                # demand: heating degree-days relative to the base day
                if ref is not None and np.isfinite(ref.get("hdd", np.nan)):
                    dem[idx] = dem[idx] + cal["demand_per_hdd"] * (float(tgt["hdd"]) - float(ref["hdd"]))
            out[(int(Y), int(m))] = {"demand": dem, "cf_wind": cf_w, "cf_solar": cf_s, "cf_nuclear": b["cf_nuclear"],
                                     "day": b["day"], "month": pd.Timestamp(Y, m, 1), "base_year": bys[Y % len(bys)]}
    yrs = sorted({k[0] for k in out})
    return out, {"weather_years": [yrs[0], yrs[-1]], "n_years": len(yrs), "actual_years": sorted(actual),
                 "source": "ERA5 reanalysis (Open-Meteo) on recent half-hourly shapes",
                 "fit": {k: cal[k] for k in ("days", "r_wind", "r_solar")},
                 "demand_gw_per_degree_day": round(cal["demand_per_hdd"], 3)}
