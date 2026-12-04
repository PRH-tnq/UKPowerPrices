"""Long-horizon (months to years) model: monthly GB baseload price from gas cost and low-carbon supply.

    price_m = a + b*gas_m + c*lowcarbon_m + d*gas_m*lowcarbon_m + seasonal terms + e_m

price_m, gas_m  monthly means in real GBP of the forecast year (ONS CPI); gas = SAP (GBP/MWh thermal)
lowcarbon_m  share of GB generation from wind, solar and nuclear (metered wind and nuclear from Elexon, plus
             NESO's embedded wind and solar estimates when they are in the lake)
The interaction lets cheap low-carbon supply matter more when gas is expensive (it displaces gas plants).
Carbon prices are not in the free data, so their effect sits inside a and b.

Projection (simulated, 2,000 paths):
  gas       log-AR(1) fitted to the monthly SAP history: shocks of the historical size that fade at the fitted
            speed towards the long-run level (central), or towards 0.7x / 1.5x that level (low / high gas)
  lowcarbon generation per MW of capacity by calendar month (last three years) x the capacity path from
            the project database (pipeline_build.py), divided by demand growing at `demand_growth` a year
  coefficients drawn from their estimated (HAC) uncertainty; residuals follow their fitted AR(1)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from ..runlog import log

N_SIMS = 2000
SCENARIOS = {
    "central": {"gas_anchor": 1.0, "build": 1.0},
    "low_gas": {"gas_anchor": 0.7, "build": 1.0},
    "high_gas": {"gas_anchor": 1.5, "build": 1.0},
    "slow_build": {"gas_anchor": 1.0, "build": 0.5},
    "fast_build": {"gas_anchor": 1.0, "build": 1.25},
}
MW_TO_GWH_DAY = 24 / 1000


def monthly_inputs(lake, real_year: int | None = None) -> pd.DataFrame:
    """Monthly price, gas, generation shares and capacities from the lake (as published, not shifted).

    With `real_year`, price and gas are converted to real GBP of that year with ONS CPI (outlook/basis.py), so the
    model, the gas mean reversion and the forecast are all in one year's money. Fitting nominal history and calling
    the result 'today's money' would understate every older month and pull the long-run gas level down."""
    codes = ["UK.POWER.MID.BASE", "UK.GAS.SAP.GBPMWH", "UK.GEN.WIND", "UK.GEN.NUCLEAR", "UK.GEN.TOTAL",
             "UK.NESO.EMBEDDED.WIND", "UK.NESO.EMBEDDED.SOLAR", "CAP.OPER.WIND_ALL.GBR", "CAP.OPER.SOLAR.GBR",
             "CAP.OPER.NUCLEAR.GBR"]
    d = lake.read_daily(codes=codes)
    w = d.pivot_table(index="obs_date", columns="series_code", values="value")
    w.index = pd.to_datetime(w.index)
    w = w.reindex(pd.date_range(w.index.min(), w.index.max(), freq="D"))
    for c in [c for c in w.columns if c.startswith("CAP.")]:
        w[c] = w[c].ffill()
    m = w.resample("MS").mean()
    cnt = w["UK.POWER.MID.BASE"].resample("MS").count()
    out = pd.DataFrame(index=m.index)
    out["price"] = m["UK.POWER.MID.BASE"].where(cnt >= 20)
    out["gas"] = m.get("UK.GAS.SAP.GBPMWH")
    if real_year is not None:
        from ..outlook.basis import Deflator
        f = Deflator.from_lake(lake).to_real(np.ones(len(m)), m.index, "nominal", real_year).values
        out["deflator"] = f
        out["price"] = out["price"] * f
        out["gas"] = out["gas"] * f
    emb_w = m.get("UK.NESO.EMBEDDED.WIND", pd.Series(np.nan, index=m.index)) * MW_TO_GWH_DAY
    emb_s = m.get("UK.NESO.EMBEDDED.SOLAR", pd.Series(np.nan, index=m.index)) * MW_TO_GWH_DAY
    has_emb = emb_w.notna() & emb_s.notna()
    out["wind_gen"] = m.get("UK.GEN.WIND") + emb_w.fillna(0)
    out["solar_gen"] = emb_s.fillna(0)
    out["nuclear_gen"] = m.get("UK.GEN.NUCLEAR")
    out["total_gen"] = m.get("UK.GEN.TOTAL") + emb_w.fillna(0) + emb_s.fillna(0)
    out["embedded_included"] = has_emb
    out["lowcarbon"] = (out["wind_gen"] + out["solar_gen"] + out["nuclear_gen"]) / out["total_gen"]
    out["wind_cap"] = m.get("CAP.OPER.WIND_ALL.GBR")
    out["solar_cap"] = m.get("CAP.OPER.SOLAR.GBR")
    out["nuclear_cap"] = m.get("CAP.OPER.NUCLEAR.GBR")
    return out


def _design(df: pd.DataFrame) -> pd.DataFrame:
    mo = df.index.month
    return pd.DataFrame({"const": 1.0, "gas": df["gas"], "lowcarbon": df["lowcarbon"],
                         "gas_x_lc": df["gas"] * df["lowcarbon"],
                         "sin": np.sin(2 * np.pi * mo / 12), "cos": np.cos(2 * np.pi * mo / 12)}, index=df.index)


def fit(df: pd.DataFrame) -> dict:
    d = df.dropna(subset=["price", "gas", "lowcarbon"])
    # keep a consistent definition of the low-carbon share: if NESO embedded data covers only part of the
    # sample, use the months that include it when there are enough of them
    if d["embedded_included"].sum() >= 48 and not d["embedded_included"].all():
        d = d[d["embedded_included"]]
    X, y = _design(d), d["price"]
    res = sm.OLS(y, X).fit(cov_type="HAC", cov_kwds={"maxlags": 6})
    e = res.resid
    phi_e = float(np.clip(e.autocorr(1), 0, 0.95)) if len(e) > 12 else 0.0
    sd_innov = float(np.std(e[1:].values - phi_e * e[:-1].values, ddof=1))
    lg = np.log(df["gas"].dropna().clip(lower=1))
    g = sm.OLS(lg.iloc[1:].values, sm.add_constant(lg.iloc[:-1].values)).fit()
    phi_g = float(np.clip(g.params[1], 0, 0.99))
    mu_g = float(g.params[0] / (1 - phi_g))
    sd_g = float(np.std(g.resid, ddof=2))
    return {"params": res.params, "cov": res.cov_params(), "r2": float(res.rsquared), "n": int(res.nobs),
            "phi_e": phi_e, "sd_e": sd_innov, "phi_g": phi_g, "mu_g": mu_g, "sd_g": sd_g,
            "gas_long_run": float(np.exp(mu_g)), "last_gas": float(df["gas"].dropna().iloc[-1]),
            "resid_last": float(e.iloc[-1]), "sample": (str(d.index.min().date()), str(d.index.max().date()))}


def lowcarbon_cap(df: pd.DataFrame) -> float:
    """Highest low-carbon share the model is allowed to use: the largest month seen + 0.15, at most 0.8.

    Beyond that the linear model would be extrapolating far outside its data (and surplus wind is curtailed or
    exported rather than lowering the price further), so the projection is held at this ceiling."""
    seen = float(df["lowcarbon"].dropna().max()) if df["lowcarbon"].notna().any() else 0.6
    return min(0.8, seen + 0.15)


def lowcarbon_profiles(df: pd.DataFrame) -> dict:
    """Calendar-month profiles behind lowcarbon_path (last 3 years): generation per MW of capacity for wind,
    solar and nuclear, and total generation (demand). Saved with each forecast so the portal can explain
    month-to-month bumps."""
    recent = df[df.index >= df.index.max() - pd.DateOffset(years=3)].copy()
    out = {}
    for comp, capcol, group in (("wind_gen", "wind_cap", "wind"), ("solar_gen", "solar_cap", "solar"),
                                ("nuclear_gen", "nuclear_cap", "nuclear")):
        per_mw = (recent[comp] / recent[capcol]).replace([np.inf, -np.inf], np.nan)
        out[group] = per_mw.groupby(recent.index.month).mean().reindex(range(1, 13))
    out["demand"] = recent["total_gen"].groupby(recent.index.month).mean().reindex(range(1, 13))
    return out


def lowcarbon_path(df: pd.DataFrame, caps: pd.DataFrame, months: pd.DatetimeIndex, demand_growth: float) -> pd.Series:
    """Projected low-carbon share: generation per MW by calendar month (last 3 years) x capacity / demand,
    held at lowcarbon_cap()."""
    prof = lowcarbon_profiles(df)
    out = {}
    for group in ("wind", "solar", "nuclear"):
        out[group] = prof[group].reindex(months.month).values * caps[group].values
    gen = pd.DataFrame(out, index=months).fillna(0.0)
    dem_prof = prof["demand"]
    years = (months - months[0]).days / 365.25
    demand = dem_prof.reindex(months.month).values * (1 + demand_growth) ** years
    return (gen.sum(axis=1) / demand).clip(0, lowcarbon_cap(df))


def simulate(model: dict, months: pd.DatetimeIndex, lc: pd.Series, gas_anchor: float = 1.0,
             n: int = N_SIMS, seed: int = 7, start_gas: float | None = None) -> np.ndarray:
    rng = np.random.default_rng(seed)
    T = len(months)
    mu = model["mu_g"] + np.log(gas_anchor)
    lg = np.full(n, np.log(start_gas or model["last_gas"]))
    gas = np.empty((n, T))
    for t in range(T):
        lg = mu + model["phi_g"] * (lg - mu) + rng.normal(0, model["sd_g"], n)
        gas[:, t] = np.exp(lg)
    beta = rng.multivariate_normal(model["params"].values, model["cov"].values, n)
    mo = months.month.values
    X = np.stack([np.ones(T), np.zeros(T), lc.values, np.zeros(T), np.sin(2 * np.pi * mo / 12),
                  np.cos(2 * np.pi * mo / 12)])                          # gas columns filled per path below
    price = np.empty((n, T))
    e = np.full(n, model["resid_last"])
    for t in range(T):
        e = model["phi_e"] * e + rng.normal(0, model["sd_e"], n)
        xg = gas[:, t]
        price[:, t] = (beta[:, 0] + beta[:, 1] * xg + beta[:, 2] * X[2, t] + beta[:, 3] * xg * X[2, t]
                       + beta[:, 4] * X[4, t] + beta[:, 5] * X[5, t] + e)
    return price, gas


def backtest(df: pd.DataFrame, horizons=(3, 6, 12, 24), min_train: int = 36) -> pd.DataFrame:
    """Rolling-origin test of the long-horizon model, using only data available at each origin.

    At each origin the model and the gas process are refitted on earlier months; the low-carbon share is
    projected as its calendar-month average of the previous three years (no knowledge of later build-out).
    Compared with the naive forecast 'the last three months' average price'."""
    d = df.dropna(subset=["price", "gas", "lowcarbon"])
    rows = []
    origins = d.index[min_train::3]
    for T in origins:
        hist = df[df.index <= T]
        try:
            mdl = fit(hist)
        except Exception:
            continue
        months = pd.date_range(T + pd.offsets.MonthBegin(1), periods=max(horizons), freq="MS")
        rec = hist[hist.index > T - pd.DateOffset(years=3)]
        lc = pd.Series(rec["lowcarbon"].groupby(rec.index.month).mean().reindex(months.month).values, index=months)
        if lc.isna().any():
            continue
        sims, _ = simulate(mdl, months, lc, n=400, seed=1)
        p50, p10, p90 = (np.percentile(sims, q, axis=0) for q in (50, 10, 90))
        naive = float(hist["price"].dropna().iloc[-3:].mean())
        for h in horizons:
            tgt = months[h - 1]
            if tgt in d.index:
                a = float(d.loc[tgt, "price"])
                rows.append({"origin": T, "h": h, "actual": a, "model": p50[h - 1], "naive": naive,
                             "inside80": p10[h - 1] <= a <= p90[h - 1]})
    r = pd.DataFrame(rows)
    if r.empty:
        return r
    g = r.groupby("h")
    return pd.DataFrame({"n": g.size(), "mae": g.apply(lambda x: (x["model"] - x["actual"]).abs().mean()),
                         "mae_naive": g.apply(lambda x: (x["naive"] - x["actual"]).abs().mean()),
                         "coverage80": g["inside80"].mean()}).assign(skill=lambda x: 1 - x["mae"] / x["mae_naive"])
