"""Short-horizon (1-90 days) model: direct ridge regressions of the price change over h days.

For each horizon h a separate model predicts price(t+h) - price(t) from what was known at t: the price's
own recent behaviour, gas, wind, demand, interconnectors, European prices and storage, news features
(all dated by publication, analysis/timing.py), and the calendar of the target day. Linear models were
chosen deliberately: on the OilForecast data regularised linear models beat gradient boosting, and here
they extrapolate sensibly in crises.

Honesty checks, all out of sample (walk-forward, refitted every 91 days on data available at the time):
  skill       1 - MAE(model) / MAE(no-change forecast)
  coverage80  share of actual prices inside the 10-90% band, the band built exactly as for the live forecast
              (last three years of errors) but only from errors already known at each origin
Bands scale with recent volatility: errors are measured in units of the last 30 days' price volatility.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..runlog import log

HORIZONS = [1, 2, 3, 5, 7, 10, 14, 21, 30, 45, 60, 90]
TARGET = "UK.POWER.MID.BASE"
DRIVERS = [
    "UK.GAS.SAP.GBPMWH", "UK.GEN.SHARE.WIND", "UK.WX.WINDPOWER", "UK.WX.HDD", "UK.DEMAND.INDO",
    "UK.GEN.INTERCONNECT.NET", "UK.NESO.DEMAND.ND", "UK.NESO.EMBEDDED.SOLAR", "UK.GEN.NUCLEAR",
    "EU.GAS.STORAGE.FULL.EU",
    "UK.GAS.BURN.POWER", "UK.GAS.SUPPLY.LNG", "UK.GAS.STORAGE.OUT", "OIL.BRENT.GBP", "FX.GBPEUR",
    "NEWS.NET.7D", "NEWS.NET.30D", "NEWS.GAS_SUPPLY.30D", "NEWS.GEOPOLITICAL_CONFLICT.30D",
    "NEWS.WEATHER.30D", "NEWS.NUCLEAR.30D", "NEWS.POLICY_REGULATION.30D", "NEWS.EUROPE_POWER.30D",
]
ALPHAS = [0.3, 3.0, 30.0, 300.0, 3000.0]
REFIT_DAYS = 91
MIN_TRAIN_DAYS = 730
BAND_DAYS = 1095            # the 10-90% band uses the last three years of out-of-sample errors
CAL_DAYS = 730              # ...scaled so it would have held 80% of the last two years' outcomes
CAL_LIMITS = (0.85, 2.0)
# Drivers whose level matters, not only its recent change: EU gas storage fullness (%) and how far it is above or
# below the same day a year earlier. Tested out of sample on 4 Dec 2026 (2018-2026, origin by origin against the
# model without them): MAE lower by 4-5% at 7, 14 and 60 days, 11% at 90 days, unchanged at 30 days; better in
# both 2018-21 and 2022-26. GB storage was tested the same way and left out: AGSI+ GB fullness (2018-20) gave
# mixed, insignificant changes once EU fullness was in, and National Gas storage flows (2022-26) none.
LEVEL_DRIVERS = {"EU.GAS.STORAGE.FULL.EU": "eu_storage_full"}
# Winter cold and gas demand (tested 5 Dec 2026, same walk-forward comparison). Cold days raise GB gas demand strongly
# (winter correlation of heating degree days with NTS demand 0.77, about 79 GWh/d per degree-day) and go with higher
# gas and power prices on the day, but the model already carries this through heating degree days against their
# 30-day average, the forecast temperature for the target day (up to 7 days) and the gas price itself. Adding the
# level of cold changed winter MAE by -0.2 to -0.7% on 2018-26 but +1 to +4% at 1-3 days on 2022-26; NTS gas demand
# (from Dec 2021) and cold x low EU storage or x gas price gave no gain or made errors worse. None added.


def features(panel: pd.DataFrame) -> pd.DataFrame:
    y = panel[TARGET]
    f = pd.DataFrame(index=panel.index)
    ma7, ma30, ma90 = (y.rolling(n, min_periods=int(n * 0.7)).mean() for n in (7, 30, 90))
    f["p_level"] = y
    f["p_minus_ma7"] = y - ma7
    f["p_minus_ma30"] = y - ma30
    f["ma7_minus_ma90"] = ma7 - ma90
    f["p_chg1"] = y - y.shift(1)
    f["p_chg7"] = y - y.shift(7)
    f["vol30"] = y.diff().rolling(30, min_periods=20).std()
    for c in DRIVERS:
        if c not in panel:
            continue
        s = panel[c].ffill(limit=7)
        if s.notna().sum() < 365:
            continue
        k = c.replace(".", "_").lower()
        f[f"{k}_dev30"] = s - s.rolling(30, min_periods=15).mean()
        f[f"{k}_chg7"] = s - s.shift(7)
        if c == "UK.GAS.SAP.GBPMWH":
            f["gas_level"] = s
            f["spark_gap"] = y - 2.0 * s          # price vs a typical gas plant's fuel cost
        if c.startswith("NEWS."):
            f[f"{k}_level"] = s
        if c in LEVEL_DRIVERS:
            f[f"{LEVEL_DRIVERS[c]}_level"] = s
            f[f"{LEVEL_DRIVERS[c]}_yoy"] = s - s.shift(364)
    return f


def _calendar(index: pd.DatetimeIndex, h: int) -> pd.DataFrame:
    tgt = index + pd.Timedelta(days=h)
    doy_t, doy_0 = tgt.dayofyear / 365.25, index.dayofyear / 365.25
    return pd.DataFrame({"cal_weekend_tgt": (tgt.dayofweek >= 5).astype(float),
                         "cal_weekend_now": (index.dayofweek >= 5).astype(float),
                         "cal_sin": np.sin(2 * np.pi * doy_t) - np.sin(2 * np.pi * doy_0),
                         "cal_cos": np.cos(2 * np.pi * doy_t) - np.cos(2 * np.pi * doy_0),
                         "cal_xmas": ((tgt.month == 12) & (tgt.day >= 24) | (tgt.month == 1) & (tgt.day <= 1)).astype(float)},
                        index=index)


class Ridge:
    def __init__(self, alpha):
        self.alpha = alpha

    def fit(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None):
        """Ridge on standardised columns; with weights `w`, weighted means and weighted least squares (weights
        scaled to average 1, so alpha keeps its meaning)."""
        if w is None:
            w = np.ones(len(y))
        w = w * len(w) / w.sum()
        self.mu = np.average(X, axis=0, weights=w)
        self.sd = np.sqrt(np.average((X - self.mu) ** 2, axis=0, weights=w))
        self.sd[self.sd == 0] = 1
        Z = (X - self.mu) / self.sd
        self.ym = np.average(y, weights=w)
        Zw = Z * w[:, None]
        A = Zw.T @ Z + self.alpha * np.eye(Z.shape[1])
        self.b = np.linalg.solve(A, Zw.T @ (y - self.ym))
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        return ((X - self.mu) / self.sd) @ self.b + self.ym


def _prepare(f: pd.DataFrame, train_mask: pd.Series):
    """Choose columns with enough history in the training rows; fill remaining gaps with training means."""
    tr = f[train_mask]
    keep = [c for c in f.columns if tr[c].notna().mean() >= 0.6]
    means = tr[keep].mean()
    return keep, means


# Non-linear partner. Tested 6 Dec 2026 (walk-forward 2018-2026, horizons 1-60 days, MAE in GBP/MWh):
#            whole test                 last three years
#   h    ridge   boosting  average    ridge   boosting  average
#   1    12.56   12.32     12.18      11.89   11.16     11.34
#   2    16.21   15.75     15.61      14.94   13.92     14.12
#   3    17.69   17.35     17.21      16.08   15.10     15.15
#   7    20.72   20.68     20.30      18.22   16.94     16.93
#  14    23.93   24.58     23.87      19.74   18.85     18.74
#  30    28.80   29.11     28.36      21.26   20.54     20.20
#  60    31.57   32.88     31.45      24.88   23.23     23.17
# `forecast.short_model`: "boost7" (default, Phil's choice of 6 Dec 2026): gradient boosting alone up to 7 days,
# the average of ridge and gradient boosting beyond (boosting alone was best over the last three years at 1-3 days;
# the average was best over the whole test). "blend": the average at every horizon. "ridge": ridge alone. Without
# scikit-learn, ridge alone. Adds a few minutes to a forecast run.
BOOST_ALONE_MAX_H = 7
SHORT_MODEL = "boost7"
_GB_WARNED = False


def _one_thread():
    """Gradient boosting on one processor core. On data this size (a few thousand rows) spreading each fit across
    all cores costs far more in coordination than it saves: measured 6 Dec 2026, one fit took about 1 s on one core
    and up to 60 s across cores when another process was busy, which made forecast runs take over half an hour."""
    try:
        from threadpoolctl import threadpool_limits
        return threadpool_limits(limits=1, user_api="openmp")
    except Exception:                                  # threadpoolctl comes with scikit-learn; harmless if absent
        import contextlib
        return contextlib.nullcontext()


class _GB:
    def __init__(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None):
        from sklearn.ensemble import HistGradientBoostingRegressor
        with _one_thread():
            self.m = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
                                                   min_samples_leaf=40, l2_regularization=1.0, loss="absolute_error",
                                                   random_state=0).fit(X, y, sample_weight=w)

    def predict(self, X: np.ndarray) -> np.ndarray:
        with _one_thread():
            return self.m.predict(X)


class _Avg:
    def __init__(self, a, b):
        self.a, self.b = a, b

    def predict(self, X: np.ndarray) -> np.ndarray:
        return 0.5 * self.a.predict(X) + 0.5 * self.b.predict(X)


# Recency weighting. Tested 6 Dec 2026 (walk-forward, origins from Jul 2023, model "boost7" with Elexon forecasts):
# training rows weighted to halve every 1, 2 or 4 years back from the newest. A 2-year half-life lowered MAE at 1,
# 2, 3 and 7 days by 1.8, 0.3, 2.2 and 0.7% but raised it at 14 and 30 days by 2.6 and 6.1% (the longer horizons
# need the older years' range of outcomes). So it is used up to 7 days. The half-life was chosen on the same period
# it was scored on, so the true gain may be a little smaller.
RECENCY_HALFLIFE_DAYS: float | None = 730.0
RECENCY_MAX_H = 7


def _weights(index: pd.DatetimeIndex, h: int = 0) -> np.ndarray | None:
    """Training weights that halve every RECENCY_HALFLIFE_DAYS back from the newest row, for horizons up to
    RECENCY_MAX_H (None = equal weights)."""
    if not RECENCY_HALFLIFE_DAYS or h > RECENCY_MAX_H:
        return None
    age = (index.max() - index).days.values.astype(float)
    return 0.5 ** (age / RECENCY_HALFLIFE_DAYS)


def _fit_h(X: pd.DataFrame, y: pd.Series, h: int = 0):
    global _GB_WARNED
    w = _weights(X.index, h)
    ridge, alpha = _fit_ridge(X, y, w)
    if SHORT_MODEL not in ("blend", "boost7"):
        return ridge, alpha
    try:
        gb = _GB(X.values, y.values, w)
        if SHORT_MODEL == "boost7" and h <= BOOST_ALONE_MAX_H:
            return gb, alpha
        return _Avg(ridge, gb), alpha
    except ImportError:
        if not _GB_WARNED:
            log.warning("short-term model: scikit-learn is not installed, so ridge alone is used "
                        "(conda install -n ukpp scikit-learn adds the non-linear partner)")
            _GB_WARNED = True
        return ridge, alpha


def _fit_ridge(X: pd.DataFrame, y: pd.Series, w: np.ndarray | None = None):
    """Ridge with alpha chosen on the last 20% of the training rows."""
    n = len(X)
    cut = int(n * 0.8)
    best, best_mae = ALPHAS[2], np.inf
    if n > 300:
        for a in ALPHAS:
            m = Ridge(a).fit(X.values[:cut], y.values[:cut], None if w is None else w[:cut])
            mae = np.mean(np.abs(m.predict(X.values[cut:]) - y.values[cut:]))
            if mae < best_mae:
                best, best_mae = a, mae
    return Ridge(best).fit(X.values, y.values, w), best


# Tomorrow's European day-ahead prices. Each is set in the auction around 12:00 CET the day before delivery, so at an
# origin (the end of day t) the price for day t+1 is already public. Tested 5 Dec 2026 (2018-2026, walk-forward
# against the model without them): France and the Netherlands cut MAE by 10.6% at 1 day and 4.0% at 2 days (8.6%
# and 4.1% in 2018-21, 11.4% and 4.0% in 2022-26), with band coverage unchanged; at 5 days and beyond they made
# errors worse, so they are used for horizons up to EU_NEXT_MAX_H only. Adding Norway, Belgium and Germany gained
# under one point more at 1 day and lost at 2 days. The same zones as ordinary drivers (today's price against its
# 30-day average and 7-day change, all horizons) made MAE about 1% worse and were removed.
EU_NEXT = {"EU.POWER.DA.FR": "fr", "EU.POWER.DA.NL": "nl"}
EU_NEXT_MAX_H = 2


def eu_next(panel: pd.DataFrame) -> pd.DataFrame:
    """For each origin t: tomorrow's day-ahead price minus today's, and minus today's GB price (EUR/MWh vs GBP/MWh:
    the currency gap is absorbed by the constant and the refits)."""
    out = pd.DataFrame(index=panel.index)
    for c, k in EU_NEXT.items():
        if c not in panel:
            continue
        s = panel[c]
        out[f"eu_{k}_next_minus_today"] = s.shift(-1) - s
        out[f"eu_{k}_next_vs_gb"] = s.shift(-1) - panel[TARGET]
    return out


WX_CODES = {"UK.WX.WINDPOWER": "fc_windpower", "UK.WX.HDD": "fc_hdd", "UK.WX.SOLAR": "fc_solar"}
WX_MAX_H = 7


def weather_fc(panel: pd.DataFrame, leads: pd.DataFrame, issued: pd.DataFrame, horizons=HORIZONS,
               seed: int = 11) -> tuple[dict, dict, dict]:
    """Forecast weather for the TARGET day, as known at each origin, for horizons up to WX_MAX_H days.

    hist[h]  DataFrame indexed by origin date: the archived forecast made h days ahead (Open-Meteo previous runs,
             from 2024) where it exists; before that, the weather that happened plus noise drawn with the archived
             forecasts' own error spread at that lead (so the model learns how far to trust a forecast that far out,
             not perfect foresight). Without any archived forecasts there is no feature.
    live[h]  {column: value} from the latest issued forecast for the day h days after the last price.
    info     error spread per code and lead, and how many days are real archived forecasts."""
    hist, live, info = {}, {}, {}
    if leads is None or leads.empty:
        return hist, live, {"used": False, "note": "no archived forecasts yet"}
    rng = np.random.default_rng(seed)
    L = leads.copy()
    L["target"] = pd.to_datetime(L["target"])
    t0 = panel[TARGET].dropna().index.max()
    iss = issued.copy() if issued is not None and len(issued) else None
    if iss is not None:
        iss["issued"], iss["target"] = pd.to_datetime(iss["issued"]), pd.to_datetime(iss["target"])
        iss = iss[iss["issued"] == iss["issued"].max()]
    for h in [h for h in horizons if h <= WX_MAX_H]:
        cols = {}
        for code, name in WX_CODES.items():
            if code not in panel:
                continue
            act = panel[code]
            fc = L[(L["lead"] == h) & (L["series_code"] == code)].set_index("target")["value"]
            err = (fc - act.reindex(fc.index)).dropna()
            if len(err) < 60:
                continue
            sd = float(err.std())
            target_act = act.shift(-h)                              # weather on the target day, by origin
            arch = fc.reindex(panel.index + pd.Timedelta(days=h))
            arch.index = panel.index
            noise = pd.Series(rng.normal(float(err.mean()), sd, len(panel)), index=panel.index)
            col = arch.where(arch.notna(), target_act + noise)
            cols[name] = col
            info[f"{name}_lead{h}"] = {"error_sd": round(sd, 4), "archived_days": int(arch.notna().sum())}
            if iss is not None:
                v = iss[(iss["series_code"] == code) & (iss["target"] == t0 + pd.Timedelta(days=h))]["value"]
                live.setdefault(h, {})[name] = float(v.iloc[0]) if len(v) else np.nan
        if cols:
            hist[h] = pd.DataFrame(cols, index=panel.index)
    info["used"] = bool(hist)
    return hist, live, info


OFFICIAL_MIN_DAYS = 180
# Elexon system forecasts (fetchers/elexon_fc.py). Tested 6 Dec 2026 (walk-forward, origins from Jul 2023, model
# "boost7"): MAE lower by 8.5% at 1 day, 9.7% at 2, 3.0% at 3, 0.8% at 5; no change at 7; 1.9% higher at 10 and 14.
# So used up to 5 days ahead (`forecast.official_forecasts = false` turns them off).
OFFICIAL_MAX_H = 5
# NESO's generating plant surplus (margin) forecast, 2-14 days ahead (elexon_fc "margin_fc"). Tested 6 Dec 2026 (same
# test, on top of the above): MAE lower by 3.9, 4.3 and 4.1% at 3, 5 and 7 days; higher by 0.5 and 2.6% at 1 and 2
# days and 3.9% at 14. So used from 3 to 7 days ahead.
MARGIN_MIN_H, MARGIN_MAX_H = 3, 7


def official_columns(h: int, columns) -> list[str]:
    """Which Elexon forecast columns the model uses at horizon h."""
    out = []
    for c in columns:
        if c.startswith("fc_margin"):
            if MARGIN_MIN_H <= h <= MARGIN_MAX_H:
                out.append(c)
        elif h <= OFFICIAL_MAX_H:
            out.append(c)
    return out


# French nuclear output (fetchers/ec_generation.py), against its own last 30 days, last week and last year. Tested
# 6 Dec 2026 (same test): MAE lower at every horizon, by 0.5, 0.4, 1.1, 0.8, 0.6% at 1, 2, 3, 5, 7 days and about
# 0.1% at 14 and 30. Norwegian gas supply (Langeled and beach flows, nationalgas.py) was tested the same way and left
# out: -0.5 to +1.4% up to a week and 3.3% worse at 30 days.
EXTRA_DRIVERS = {"EU.GEN.NUCLEAR.FR": "fr_nuclear"}


def extra(panel: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=panel.index)
    for code, name in EXTRA_DRIVERS.items():
        if code not in panel or panel[code].notna().sum() < 365:
            continue
        s = panel[code].ffill(limit=7)
        out[f"{name}_dev30"] = s - s.rolling(30, min_periods=15).mean().shift(1)
        out[f"{name}_chg7"] = s - s.shift(7)
        out[f"{name}_yoy"] = s - s.shift(364)
    return out


def _thin(cal: pd.DataFrame, official: dict | None, h: int, tm: pd.Series) -> list[str]:
    """Official forecast columns with fewer than OFFICIAL_MIN_DAYS training days at this refit (left out)."""
    if not official or h not in official:
        return []
    return [c for c in official[h].columns if c in cal and int(cal.loc[tm, c].notna().sum()) < OFFICIAL_MIN_DAYS]


def walk_forward(panel: pd.DataFrame, horizons=HORIZONS, wx: dict | None = None,
                 official: dict | None = None, eval_from: pd.Timestamp | None = None) -> tuple[pd.DataFrame, dict]:
    """Out-of-sample predictions for every day and horizon, plus standardised errors for the bands.
    `wx` = weather_fc()'s hist: forecast weather for the target day, as known at each origin."""
    f = features(panel)
    y = panel[TARGET]
    valid_days = y.dropna().index
    start = valid_days.min() + pd.Timedelta(days=MIN_TRAIN_DAYS)
    refits = pd.date_range(start, valid_days.max(), freq=f"{REFIT_DAYS}D")
    rows = []
    for h in horizons:
        target = y.shift(-h) - y
        cal = _calendar(f.index, h)
        if wx and h in wx:
            cal = pd.concat([cal, wx[h]], axis=1)
        if h <= EU_NEXT_MAX_H:
            cal = pd.concat([cal, eu_next(panel)], axis=1)
        if official and h in official and len(official[h].columns):
            cal = pd.concat([cal, official[h]], axis=1)
        ex = extra(panel)
        if len(ex.columns):
            cal = pd.concat([cal, ex], axis=1)
        for i, r0 in enumerate(refits):
            r1 = refits[i + 1] if i + 1 < len(refits) else valid_days.max() + pd.Timedelta(days=1)
            if eval_from is not None and r1 <= eval_from:          # tests only: skip windows before the period scored
                continue
            known = f.index <= r0 - pd.Timedelta(days=h)            # targets already observed at the refit date
            tm = pd.Series(known, index=f.index) & target.notna() & y.notna()
            keep, means = _prepare(f, tm)
            c = cal.drop(columns=_thin(cal, official, h, tm))
            X = pd.concat([f[keep].fillna(means), c.fillna(c[tm].mean())], axis=1)
            if tm.sum() < 300:
                continue
            model, alpha = _fit_h(X[tm], target[tm], h)
            pm = (f.index >= r0) & (f.index < r1) & y.notna().values & target.notna().values
            if not pm.any():
                continue
            pred = model.predict(X[pm].values)
            idx = f.index[pm]
            rows.append(pd.DataFrame({"h": h, "origin": idx, "pred": pred, "actual": target[pm].values,
                                      "vol": f["vol30"][pm].values, "level": y[pm].values}))
    oos = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    return oos, {"refits": len(refits)}


def calibrated_band(z: pd.Series, h: int) -> tuple[pd.Series, pd.Series, pd.Series]:
    """10% / 50% / 90% of the standardised error for each origin, from errors known by then (an error for
    horizon h is known h days later): quantiles of the last BAND_DAYS, then the band is scaled so that it would have
    held 80% of the last CAL_DAYS of outcomes (scale kept within CAL_LIMITS). Without the scaling the band
    under-covers after a change of regime, because three years of errors adapt slowly."""
    roll = z.rolling(BAND_DAYS, min_periods=180)
    q10, q50, q90 = (roll.quantile(q).shift(h) for q in (0.10, 0.50, 0.90))
    # how far outside its band each past error fell (1 = on the edge)
    up, dn = (q90 - q50).clip(lower=1e-6), (q50 - q10).clip(lower=1e-6)
    r = np.where(z >= q50, (z - q50) / up, (q50 - z) / dn)
    r = pd.Series(r, index=z.index).where(q50.notna())
    scale = r.rolling(CAL_DAYS, min_periods=180).quantile(0.80).shift(h).clip(*CAL_LIMITS).fillna(1.0)
    return q50 - scale * dn, q50, q50 + scale * up


def skill_table(oos: pd.DataFrame) -> pd.DataFrame:
    """MAE vs no-change, and coverage of the 10-90% band exactly as forecast_now builds it (calibrated_band)."""
    out = []
    for h, g in oos.groupby("h"):
        g = g.sort_values("origin")
        err = g["actual"] - g["pred"]
        z = err / g["vol"].clip(lower=1)
        lo, _, hi = calibrated_band(z, h)
        known = z.rolling(BAND_DAYS, min_periods=180).count().shift(h).notna()
        inside = ((z >= lo) & (z <= hi))[known]
        mae, mae0 = err.abs().mean(), g["actual"].abs().mean()
        out.append({"h": h, "n": len(g), "mae": mae, "mae_naive": mae0, "skill": 1 - mae / mae0,
                    "coverage80": float(inside.mean()) if len(inside) else np.nan})
    return pd.DataFrame(out).set_index("h")


def forecast_now(panel: pd.DataFrame, oos: pd.DataFrame, horizons=HORIZONS, wx: dict | None = None,
                 wx_live: dict | None = None, official: dict | None = None) -> pd.DataFrame:
    """Fit on everything known now; median and 10/90% band per horizon from out-of-sample errors (last 3 years).
    `wx` / `wx_live` = weather_fc()'s hist and live: the latest issued forecast is used for the target day."""
    f = features(panel)
    y = panel[TARGET]
    t0 = y.dropna().index.max()
    out = []
    for h in horizons:
        target = y.shift(-h) - y
        tm = target.notna() & y.notna()
        keep, means = _prepare(f, tm)
        cal = _calendar(f.index, h)
        if wx and h in wx:
            w = wx[h].copy()
            for k, v in (wx_live or {}).get(h, {}).items():      # today's forecast for the target day
                if k in w and np.isfinite(v):
                    w.loc[t0, k] = v
            cal = pd.concat([cal, w], axis=1)
        if h <= EU_NEXT_MAX_H:
            en = eu_next(panel)
            if len(en.columns) and en.loc[t0].isna().any():
                log.info("forecast: tomorrow's European day-ahead prices not loaded yet (published about 12:00 CET); "
                         "the %d-day forecast uses their average instead", h)
            cal = pd.concat([cal, en], axis=1)
        if official and h in official and len(official[h].columns):
            cal = pd.concat([cal, official[h]], axis=1)
        ex = extra(panel)
        if len(ex.columns):
            cal = pd.concat([cal, ex], axis=1)
        cal = cal.drop(columns=_thin(cal, official, h, tm))
        cal = cal.fillna(cal[tm].mean())
        X = pd.concat([f[keep].fillna(means), cal], axis=1)
        model, alpha = _fit_h(X[tm], target[tm], h)
        x0 = X.loc[[t0]].values
        d = float(model.predict(x0)[0])
        g = oos[oos["h"] == h].sort_values("origin")
        zall = ((g["actual"] - g["pred"]) / g["vol"].clip(lower=1)).dropna()
        vol = float(f["vol30"].loc[t0]) if pd.notna(f["vol30"].loc[t0]) else float(f["vol30"].dropna().iloc[-1])
        if len(zall) > 200:
            # the calibrated band as it stands now: append a placeholder origin h days ahead so .shift(h) lands on it
            ext = pd.concat([zall, pd.Series([np.nan] * h)], ignore_index=True)
            lo, mid, hi = calibrated_band(ext, h)
            q = np.array([lo.iloc[-1], mid.iloc[-1], hi.iloc[-1]])
        else:
            q = np.array([-1.28, 0, 1.28]) * np.sqrt(h)
        base = float(y.loc[t0])
        out.append({"h": h, "date": t0 + pd.Timedelta(days=h), "p50": base + d + q[1] * vol,
                    "p10": base + d + q[0] * vol, "p90": base + d + q[2] * vol, "alpha": alpha,
                    "n_features": X.shape[1]})
    res = pd.DataFrame(out)
    log.info("forecast: short-term models fitted on data to %s (%d features)", t0.date(), int(res["n_features"].max()))
    return res
