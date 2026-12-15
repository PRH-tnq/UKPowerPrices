"""Past predictions: what the model would have forecast for each recent date, using only the data known then.

The out-of-sample tests already re-create the model's forecasts at past dates (short.walk_forward for days ahead,
the long-term backtests for months ahead). This module keeps those predictions, so the Forecast page can draw them
beside the prices that followed:

    short   1, 7 and 30 days ahead: the short-term model refitted every 91 days on earlier data only. The median and
            10-90% band are built exactly as forecast_now builds today's (short.calibrated_band: from errors already
            known at each date). Nominal GBP/MWh on the day, like the actual price.
    long    12 and 24 months ahead: the long-term model in use (monthly or hourly), refitted each quarter on earlier
            months only. Monthly averages, real GBP of the forecast's own year (like forecast_point); the simulated
            10-90% band is widened by the backtest's calibration factor, as the live band is.

Each row also carries the no-change forecast (the price known at the time) so the page can compare the two.
Only the last KEEP_YEARS years are kept. Output: forecast_hindcast.parquet in the run's folder, synced to the database.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import short as S

SHORT_H = (1, 7, 30)          # days ahead
LONG_H = (12, 24)             # months ahead
KEEP_YEARS = 5
COLS = ["run_id", "model", "h", "target_date", "p10", "p50", "p90", "actual", "naive", "money"]


def short_rows(oos: pd.DataFrame, horizons=SHORT_H) -> pd.DataFrame:
    """Price predictions from walk_forward's out-of-sample changes (pred is the predicted change from `level`)."""
    out = []
    if oos is None or oos.empty:
        return pd.DataFrame(columns=COLS)
    for h in horizons:
        g = oos[oos["h"] == h].sort_values("origin").reset_index(drop=True)
        if g.empty:
            continue
        vol = g["vol"].clip(lower=1)
        z = (g["actual"] - g["pred"]) / vol
        lo, mid, hi = S.calibrated_band(z, h)
        base = g["level"] + g["pred"]
        p50 = (base + mid * vol).where(mid.notna(), base)
        out.append(pd.DataFrame({
            "model": "short", "h": h,
            "target_date": (pd.to_datetime(g["origin"]) + pd.Timedelta(days=h)).dt.date,
            "p10": (base + lo * vol).where(lo.notna()), "p50": p50, "p90": (base + hi * vol).where(hi.notna()),
            "actual": g["level"] + g["actual"], "naive": g["level"], "money": "nominal"}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=COLS)


def long_rows(bt: pd.DataFrame, horizons=LONG_H) -> pd.DataFrame:
    """Monthly predictions from a long-term backtest's per-origin rows (attrs['rows']: origin, h, target, p10,
    p50, p90, actual, naive)."""
    r = (bt.attrs.get("rows") if bt is not None else None)
    if r is None or len(r) == 0:
        return pd.DataFrame(columns=COLS)
    r = r[r["h"].isin(horizons)].copy()
    s = float(bt.attrs.get("band_scale", 1.0))
    r["p10"] = r["p50"] - s * (r["p50"] - r["p10"])
    r["p90"] = r["p50"] + s * (r["p90"] - r["p50"])
    # a later origin forecasting the same month at the same horizon cannot happen (origins step 3 months), but
    # keep one row per month and horizon to be safe
    r = r.sort_values("origin").drop_duplicates(["h", "target"], keep="last")
    return pd.DataFrame({"model": "long", "h": r["h"].astype(int), "target_date": pd.to_datetime(r["target"]).dt.date,
                         "p10": r["p10"], "p50": r["p50"], "p90": r["p90"], "actual": r["actual"],
                         "naive": r["naive"], "money": "real"})


def build(oos: pd.DataFrame, bt_long: pd.DataFrame | None, t0: pd.Timestamp, run_id: int) -> pd.DataFrame:
    parts = [p for p in (short_rows(oos), long_rows(bt_long)) if len(p)]
    if not parts:
        return pd.DataFrame(columns=COLS)
    d = pd.concat(parts, ignore_index=True)
    d = d[pd.to_datetime(d["target_date"]) > t0 - pd.DateOffset(years=KEEP_YEARS)]
    d = d.dropna(subset=["p50", "actual"]).assign(run_id=run_id)
    for c in ("p10", "p50", "p90", "actual", "naive"):
        d[c] = d[c].astype(float).round(2)
    d["h"] = d["h"].astype(int)
    return d[COLS].reset_index(drop=True)
