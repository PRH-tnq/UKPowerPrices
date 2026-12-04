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
    "EU.POWER.DA.FR", "EU.POWER.DA.NL", "EU.POWER.DA.NO2", "EU.GAS.STORAGE.FULL.EU",
    "UK.GAS.BURN.POWER", "UK.GAS.SUPPLY.LNG", "UK.GAS.STORAGE.OUT", "OIL.BRENT.GBP", "FX.GBPEUR",
    "NEWS.NET.7D", "NEWS.NET.30D", "NEWS.GAS_SUPPLY.30D", "NEWS.GEOPOLITICAL_CONFLICT.30D",
    "NEWS.WEATHER.30D", "NEWS.NUCLEAR.30D", "NEWS.POLICY_REGULATION.30D", "NEWS.EUROPE_POWER.30D",
]
ALPHAS = [0.3, 3.0, 30.0, 300.0, 3000.0]
REFIT_DAYS = 91
MIN_TRAIN_DAYS = 730
BAND_DAYS = 1095            # the 10-90% band uses the last three years of out-of-sample errors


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

    def fit(self, X: np.ndarray, y: np.ndarray):
        self.mu, self.sd = X.mean(0), X.std(0)
        self.sd[self.sd == 0] = 1
        Z = (X - self.mu) / self.sd
        self.ym = y.mean()
        A = Z.T @ Z + self.alpha * np.eye(Z.shape[1])
        self.b = np.linalg.solve(A, Z.T @ (y - self.ym))
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        return ((X - self.mu) / self.sd) @ self.b + self.ym


def _prepare(f: pd.DataFrame, train_mask: pd.Series):
    """Choose columns with enough history in the training rows; fill remaining gaps with training means."""
    tr = f[train_mask]
    keep = [c for c in f.columns if tr[c].notna().mean() >= 0.6]
    means = tr[keep].mean()
    return keep, means


def _fit_h(X: pd.DataFrame, y: pd.Series):
    """Ridge with alpha chosen on the last 20% of the training rows."""
    n = len(X)
    cut = int(n * 0.8)
    best, best_mae = ALPHAS[2], np.inf
    if n > 300:
        for a in ALPHAS:
            m = Ridge(a).fit(X.values[:cut], y.values[:cut])
            mae = np.mean(np.abs(m.predict(X.values[cut:]) - y.values[cut:]))
            if mae < best_mae:
                best, best_mae = a, mae
    return Ridge(best).fit(X.values, y.values), best


def walk_forward(panel: pd.DataFrame, horizons=HORIZONS) -> tuple[pd.DataFrame, dict]:
    """Out-of-sample predictions for every day and horizon, plus standardised errors for the bands."""
    f = features(panel)
    y = panel[TARGET]
    valid_days = y.dropna().index
    start = valid_days.min() + pd.Timedelta(days=MIN_TRAIN_DAYS)
    refits = pd.date_range(start, valid_days.max(), freq=f"{REFIT_DAYS}D")
    rows = []
    for h in horizons:
        target = y.shift(-h) - y
        cal = _calendar(f.index, h)
        for i, r0 in enumerate(refits):
            r1 = refits[i + 1] if i + 1 < len(refits) else valid_days.max() + pd.Timedelta(days=1)
            known = f.index <= r0 - pd.Timedelta(days=h)            # targets already observed at the refit date
            tm = pd.Series(known, index=f.index) & target.notna() & y.notna()
            keep, means = _prepare(f, tm)
            X = pd.concat([f[keep].fillna(means), cal], axis=1)
            if tm.sum() < 300:
                continue
            model, alpha = _fit_h(X[tm], target[tm])
            pm = (f.index >= r0) & (f.index < r1) & y.notna().values & target.notna().values
            if not pm.any():
                continue
            pred = model.predict(X[pm].values)
            idx = f.index[pm]
            rows.append(pd.DataFrame({"h": h, "origin": idx, "pred": pred, "actual": target[pm].values,
                                      "vol": f["vol30"][pm].values, "level": y[pm].values}))
    oos = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    return oos, {"refits": len(refits)}


def skill_table(oos: pd.DataFrame) -> pd.DataFrame:
    """MAE vs no-change, and coverage of a 10-90% band built only from errors before each origin."""
    out = []
    for h, g in oos.groupby("h"):
        g = g.sort_values("origin")
        err = g["actual"] - g["pred"]
        z = err / g["vol"].clip(lower=1)
        # the band exactly as forecast_now builds it: quantiles of the previous BAND_DAYS of standardised errors,
        # using only errors already known at each origin (an error for horizon h is known h days later)
        lo = z.rolling(BAND_DAYS, min_periods=180).quantile(0.10).shift(h)
        hi = z.rolling(BAND_DAYS, min_periods=180).quantile(0.90).shift(h)
        inside = ((z >= lo) & (z <= hi))[lo.notna()]
        mae, mae0 = err.abs().mean(), g["actual"].abs().mean()
        out.append({"h": h, "n": len(g), "mae": mae, "mae_naive": mae0, "skill": 1 - mae / mae0,
                    "coverage80": float(inside.mean()) if len(inside) else np.nan})
    return pd.DataFrame(out).set_index("h")


def forecast_now(panel: pd.DataFrame, oos: pd.DataFrame, horizons=HORIZONS) -> pd.DataFrame:
    """Fit on everything known now; median and 10/90% band per horizon from out-of-sample errors (last 3 years)."""
    f = features(panel)
    y = panel[TARGET]
    t0 = y.dropna().index.max()
    out = []
    for h in horizons:
        target = y.shift(-h) - y
        tm = target.notna() & y.notna()
        keep, means = _prepare(f, tm)
        cal = _calendar(f.index, h)
        X = pd.concat([f[keep].fillna(means), cal], axis=1)
        model, alpha = _fit_h(X[tm], target[tm])
        x0 = X.loc[[t0]].values
        d = float(model.predict(x0)[0])
        g = oos[(oos["h"] == h) & (oos["origin"] >= t0 - pd.Timedelta(days=BAND_DAYS))]
        z = ((g["actual"] - g["pred"]) / g["vol"].clip(lower=1)).dropna()
        vol = float(f["vol30"].loc[t0]) if pd.notna(f["vol30"].loc[t0]) else float(f["vol30"].dropna().iloc[-1])
        q = z.quantile([0.1, 0.5, 0.9]).values if len(z) > 50 else np.array([-1.28, 0, 1.28]) * np.sqrt(h)
        base = float(y.loc[t0])
        out.append({"h": h, "date": t0 + pd.Timedelta(days=h), "p50": base + d + q[1] * vol,
                    "p10": base + d + q[0] * vol, "p90": base + d + q[2] * vol, "alpha": alpha,
                    "n_features": X.shape[1]})
    res = pd.DataFrame(out)
    log.info("forecast: short-term models fitted on data to %s (%d features)", t0.date(), int(res["n_features"].max()))
    return res
