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
             "CAP.OPER.NUCLEAR.GBR", "CAP.OPER.WIND_ALL.GB", "CAP.OPER.SOLAR.GB", "CAP.OPER.NUCLEAR.GB", "UK.DESNZ.SOLAR.CAP", "UK.CARBON.UKA", "EU.CARBON.EUA", "FX.GBPEUR",
             "FX.GBPUSD", "GAS.EUROPE.IMF"]
    d = lake.read_daily(codes=codes)
    w = d.pivot_table(index="obs_date", columns="series_code", values="value")
    w.index = pd.to_datetime(w.index)
    w = w.reindex(pd.date_range(w.index.min(), w.index.max(), freq="D"))
    for c in [c for c in w.columns if c.startswith("CAP.") or c in ("GAS.EUROPE.IMF",)]:
        w[c] = w[c].ffill(limit=None if c.startswith("CAP.") else 31)
    m = w.resample("MS").mean()
    cnt = w["UK.POWER.MID.BASE"].resample("MS").count()
    out = pd.DataFrame(index=m.index)
    out["price"] = m["UK.POWER.MID.BASE"].where(cnt >= 20)
    out["gas"] = m.get("UK.GAS.SAP.GBPMWH")
    out["gas_hist"] = gas_history(m, out["gas"])
    out["carbon_th"] = carbon_cost(m)
    if "EU.CARBON.EUA" in m and "FX.GBPEUR" in m:            # the EU allowance in GBP, for the UK-EU link
        out["eua_gbp"] = m["EU.CARBON.EUA"] * m["FX.GBPEUR"]
    if real_year is not None:
        from ..outlook.basis import Deflator
        f = Deflator.from_lake(lake).to_real(np.ones(len(m)), m.index, "nominal", real_year).values
        out["deflator"] = f
        for c in ("price", "gas", "gas_hist", "carbon_th"):
            out[c] = out[c] * f
    emb_w = m.get("UK.NESO.EMBEDDED.WIND", pd.Series(np.nan, index=m.index)) * MW_TO_GWH_DAY
    emb_s = m.get("UK.NESO.EMBEDDED.SOLAR", pd.Series(np.nan, index=m.index)) * MW_TO_GWH_DAY
    has_emb = emb_w.notna() & emb_s.notna()
    out["wind_gen"] = m.get("UK.GEN.WIND") + emb_w.fillna(0)
    out["solar_gen"] = emb_s.fillna(0)
    out["nuclear_gen"] = m.get("UK.GEN.NUCLEAR")
    out["total_gen"] = m.get("UK.GEN.TOTAL") + emb_w.fillna(0) + emb_s.fillna(0)
    out["embedded_included"] = has_emb
    out["lowcarbon"] = (out["wind_gen"] + out["solar_gen"] + out["nuclear_gen"]) / out["total_gen"]
    # capacities in Great Britain (*.GB: the UK without Northern Ireland, matching GB generation); the UK series
    # (*.GBR) only until the GB ones are built (`ukpp rollup`)
    cap = lambda t: m[f"CAP.OPER.{t}.GB"] if f"CAP.OPER.{t}.GB" in m else m.get(f"CAP.OPER.{t}.GBR")
    out["wind_cap"] = cap("WIND_ALL")
    out["solar_cap"] = cap("SOLAR")
    if "UK.DESNZ.SOLAR.CAP" in m and m["UK.DESNZ.SOLAR.CAP"].notna().sum() >= 24:
        # all solar incl. rooftops (DESNZ): output per MW is then measured against the whole fleet, matching the
        # capacity path (REPD pipeline + small solar, pipeline_build.small_solar_path)
        out["solar_cap"] = m["UK.DESNZ.SOLAR.CAP"].where(m["UK.DESNZ.SOLAR.CAP"].notna(), out["solar_cap"])
    out["nuclear_cap"] = cap("NUCLEAR")
    return out


MWH_PER_MMBTU = 0.293071
EF_GAS_T_PER_MWH_TH = 0.184          # tCO2 per MWh of gas burned (gross calorific value)
UK_ETS_START = pd.Timestamp("2021-05-01")
# Carbon Price Support (GBP/tCO2) by the financial year it took effect; frozen at 18 since April 2016
CPS = [(pd.Timestamp("2013-04-01"), 4.94), (pd.Timestamp("2014-04-01"), 9.55), (pd.Timestamp("2015-04-01"), 18.08),
       (pd.Timestamp("2016-04-01"), 18.00)]


def gas_history(m: pd.DataFrame, sap: pd.Series) -> pd.Series:
    """SAP where published; before it, the World Bank's European gas price (USD/MMBtu, from 1995) in GBP/MWh,
    scaled to SAP over the months both exist. Used only to estimate how fast gas prices revert, which needs
    decades rather than the nine years of SAP in the lake."""
    if "GAS.EUROPE.IMF" not in m or "FX.GBPUSD" not in m:
        return sap.copy()
    wb = m["GAS.EUROPE.IMF"] / m["FX.GBPUSD"] / MWH_PER_MMBTU
    both = (sap > 0) & (wb > 0)
    k = float((sap[both] / wb[both]).median()) if both.sum() >= 12 else 1.0
    return sap.where(sap.notna(), wb * k)


def carbon_cost(m: pd.DataFrame) -> pd.Series:
    """Carbon cost of burning gas, GBP per MWh thermal: 0.184 t/MWh x (UK ETS allowance from May 2021, EU ETS
    allowance in GBP before, + Carbon Price Support). NaN where no allowance price is in the lake."""
    ets = pd.Series(np.nan, index=m.index)
    if "EU.CARBON.EUA" in m and "FX.GBPEUR" in m:
        ets = m["EU.CARBON.EUA"] * m["FX.GBPEUR"]
    if "UK.CARBON.UKA" in m:
        ets = ets.where(m.index < UK_ETS_START, m["UK.CARBON.UKA"]).where(
            ~((m.index >= UK_ETS_START) & m["UK.CARBON.UKA"].isna()), ets)
    cps = pd.Series(0.0, index=m.index)
    for start, v in CPS:
        cps[m.index >= start] = v
    return EF_GAS_T_PER_MWH_TH * (ets + cps)


def _fuel(df: pd.DataFrame, carbon: bool) -> pd.Series:
    return df["gas"] + df["carbon_th"] if carbon else df["gas"]


def _design(df: pd.DataFrame, carbon: bool = False) -> pd.DataFrame:
    """'gas' is the fuel cost per MWh thermal: SAP, plus carbon when the model uses it (model['carbon'])."""
    mo = df.index.month
    g = _fuel(df, carbon)
    return pd.DataFrame({"const": 1.0, "gas": g, "lowcarbon": df["lowcarbon"],
                         "gas_x_lc": g * df["lowcarbon"],
                         "sin": np.sin(2 * np.pi * mo / 12), "cos": np.cos(2 * np.pi * mo / 12)}, index=df.index)


GAS_HISTORY_FROM = "2005-01-01"      # months used to estimate how fast gas reverts and how volatile it is
GAS_LEVEL_YEARS = 15                 # the long-run level is the average (log, real) of the most recent years
# Tested 6 Dec 2026: gas forecast from every third month since 2005 (fitted reversion speed, real prices since 1999),
# mean absolute error 1-5 years ahead, for the long-run level set as the mean or median of the last 10 or 15 years,
# of all history, or of the last 10 years leaving out the 2021-23 crisis. Differences were small; 15 years was best
# by 2-4% at 2-5 years ahead; leaving out the crisis was slightly worse at every horizon. 10 -> 15 years moved the
# level from GBP 29.3 to 28.2/MWh (real 2026).


def fit(df: pd.DataFrame, history_from: str = GAS_HISTORY_FROM, level_years: int = GAS_LEVEL_YEARS) -> dict:
    d = df.dropna(subset=["price", "gas", "lowcarbon"])
    # keep a consistent definition of the low-carbon share: if NESO embedded data covers only part of the
    # sample, use the months that include it when there are enough of them
    if d["embedded_included"].sum() >= 48 and not d["embedded_included"].all():
        d = d[d["embedded_included"]]
    # carbon enters as part of the fuel cost only if the allowance price covers (nearly) the whole sample
    carbon = "carbon_th" in d and d["carbon_th"].notna().mean() >= 0.95
    if carbon:
        d = d[d["carbon_th"].notna()]
    X, y = _design(d, carbon), d["price"]
    res = sm.OLS(y, X).fit(cov_type="HAC", cov_kwds={"maxlags": 6})
    e = res.resid
    phi_e = float(np.clip(e.autocorr(1), 0, 0.95)) if len(e) > 12 else 0.0
    sd_innov = float(np.std(e[1:].values - phi_e * e[:-1].values, ddof=1))
    # gas: speed and volatility from the long history, level from the recent years
    gh = df["gas_hist"] if "gas_hist" in df else df["gas"]
    gh = gh[gh.index >= pd.Timestamp(history_from)].dropna()
    lg = np.log(gh.clip(lower=1))
    g = sm.OLS(lg.iloc[1:].values, sm.add_constant(lg.iloc[:-1].values)).fit()
    phi_g = float(np.clip(g.params[1], 0, 0.99))
    sd_g = float(np.std(g.resid, ddof=2))
    recent = lg[lg.index >= lg.index.max() - pd.DateOffset(years=level_years)]
    mu_g = float(recent.mean())
    last_c = float(df["carbon_th"].dropna().iloc[-1]) if carbon else 0.0
    return {"params": res.params, "cov": res.cov_params(), "r2": float(res.rsquared), "n": int(res.nobs),
            "phi_e": phi_e, "sd_e": sd_innov, "phi_g": phi_g, "mu_g": mu_g, "sd_g": sd_g,
            "gas_long_run": float(np.exp(mu_g)), "last_gas": float(df["gas"].dropna().iloc[-1]),
            "gas_history": (str(gh.index.min().date()), str(gh.index.max().date())), "gas_level_years": level_years,
            "carbon": bool(carbon), "last_carbon_th": last_c,
            "last_eua_gbp": float(df["eua_gbp"].dropna().iloc[-1]) if "eua_gbp" in df and df["eua_gbp"].notna().any() else None,
            "resid_last": float(e.iloc[-1]), "sample": (str(d.index.min().date()), str(d.index.max().date()))}


def implied_gas(model: dict, power: pd.Series, lc: pd.Series, carbon_th: pd.Series | None = None) -> pd.Series:
    """The gas price (GBP/MWh th) at which the fitted model gives `power` (e.g. a forward price), month by month:
    gas = (power - a - c*lc - seasonal) / (b + d*lc) - carbon. Clipped to 3-300."""
    p = model["params"]
    mo = power.index.month
    lcv = lc.reindex(power.index).values
    seas = p["sin"] * np.sin(2 * np.pi * mo / 12) + p["cos"] * np.cos(2 * np.pi * mo / 12)
    slope = p["gas"] + p["gas_x_lc"] * lcv
    fuel = (power.values - p["const"] - p["lowcarbon"] * lcv - seas) / np.where(slope > 0.5, slope, np.nan)
    c = carbon_th.reindex(power.index).values if (carbon_th is not None and model.get("carbon")) else 0.0
    return pd.Series(np.clip(fuel - c, 3, 300), index=power.index)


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


def lowcarbon_path(df: pd.DataFrame, caps: pd.DataFrame, months: pd.DatetimeIndex, demand_growth: float,
                   demand_index: pd.Series | None = None) -> pd.Series:
    """Projected low-carbon share: generation per MW by calendar month (last 3 years) x capacity / demand,
    held at lowcarbon_cap(). Demand grows by `demand_index` (FES, 1.0 in the first month) when given, else at
    `demand_growth` a year."""
    prof = lowcarbon_profiles(df)
    out = {}
    for group in ("wind", "solar", "nuclear"):
        out[group] = prof[group].reindex(months.month).values * caps[group].values
    gen = pd.DataFrame(out, index=months).fillna(0.0)
    dem_prof = prof["demand"]
    years = (months - months[0]).days / 365.25
    growth = demand_index.reindex(months).values if demand_index is not None else (1 + demand_growth) ** years
    demand = dem_prof.reindex(months.month).values * growth
    return (gen.sum(axis=1) / demand).clip(0, lowcarbon_cap(df))


def gas_centre(model: dict, months: pd.DatetimeIndex, gas_anchor: float = 1.0,
               forward: pd.Series | None = None) -> np.ndarray:
    """Log of the central gas path by month. Without forwards: the long-run level (x gas_anchor). With forwards
    (GBP/MWh th, real, by month): the forward curve while it lasts, then back to the long-run level at the fitted
    speed. A scenario's multiplier phases in across the forward months, so near-term scenarios stay near the market."""
    mu = model["mu_g"] + np.log(gas_anchor)
    T = len(months)
    if forward is None or forward.dropna().empty:
        return np.full(T, mu)
    f = forward.reindex(months)
    if not f.notna().any():                       # the curve lies wholly outside the forecast months
        return np.full(T, mu)
    k_last = int(np.flatnonzero(f.notna().values).max())
    # months before the curve's first contract (e.g. the rest of this month, when the curve starts next month) take
    # its first price. Before 6 Dec 2026 they read an unset value, which wrecked any run with a current curve.
    f = np.log(f.interpolate(limit_area="inside").bfill().values)
    out = np.empty(T)
    for t in range(T):
        if t <= k_last and np.isfinite(f[t]):
            out[t] = f[t] + np.log(gas_anchor) * (t + 1) / (k_last + 1)
        else:
            base = out[k_last] if k_last >= 0 else mu
            out[t] = mu + model["phi_g"] ** (t - k_last) * (base - mu)
    return out


def simulate(model: dict, months: pd.DatetimeIndex, lc: pd.Series, gas_anchor: float = 1.0,
             n: int = N_SIMS, seed: int = 7, start_gas: float | None = None, forward: pd.Series | None = None,
             carbon_path: pd.Series | None = None) -> np.ndarray:
    """Price and gas paths. Gas = central path (gas_centre) x a log-AR(1) deviation that starts from today's gas
    and fades at the fitted speed; the fuel cost in the price equation adds the carbon path when the model uses it."""
    rng = np.random.default_rng(seed)
    T = len(months)
    m = gas_centre(model, months, gas_anchor, forward)
    x = np.full(n, np.log(start_gas or model["last_gas"]) - m[0])
    gas = np.empty((n, T))
    for t in range(T):
        x = model["phi_g"] * x + rng.normal(0, model["sd_g"], n)
        gas[:, t] = np.exp(m[t] + x)
    cpath = (carbon_path.reindex(months).ffill().bfill().fillna(model.get("last_carbon_th", 0.0)).values
             if (model.get("carbon") and carbon_path is not None) else np.full(T, model.get("last_carbon_th", 0.0)))
    beta = rng.multivariate_normal(model["params"].values, model["cov"].values, n)
    mo = months.month.values
    X = np.stack([np.ones(T), np.zeros(T), lc.values, np.zeros(T), np.sin(2 * np.pi * mo / 12),
                  np.cos(2 * np.pi * mo / 12)])                          # gas columns filled per path below
    price = np.empty((n, T))
    e = np.full(n, model["resid_last"])
    for t in range(T):
        e = model["phi_e"] * e + rng.normal(0, model["sd_e"], n)
        xg = gas[:, t] + cpath[t]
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
                q50 = p50[h - 1]
                rows.append({"origin": T, "h": h, "target": tgt, "actual": a, "model": q50, "naive": naive,
                             "p10": float(p10[h - 1]), "p50": float(q50), "p90": float(p90[h - 1]),
                             "inside80": p10[h - 1] <= a <= p90[h - 1],
                             "band_ratio": (a - q50) / max(p90[h - 1] - q50, 1e-6) if a >= q50
                             else (q50 - a) / max(q50 - p10[h - 1], 1e-6)})
    r = pd.DataFrame(rows)
    if r.empty:
        return r
    g = r.groupby("h")
    out = pd.DataFrame({"n": g.size(), "mae": g.apply(lambda x: (x["model"] - x["actual"]).abs().mean()),
                        "mae_naive": g.apply(lambda x: (x["naive"] - x["actual"]).abs().mean()),
                        "coverage80_raw": g["inside80"].mean()}).assign(skill=lambda x: 1 - x["mae"] / x["mae_naive"])
    # band calibration as for the hourly model: the live bands are widened by the factor that would have held 80%
    # of these outcomes; the coverage reported judges each outcome against a factor from earlier outcomes only
    out.attrs["band_scale"] = float(np.clip(np.quantile(r["band_ratio"], 0.8), 1.0, 3.0))
    r = r.sort_values("origin").reset_index(drop=True)
    out.attrs["rows"] = r                       # per-origin predictions, for the Forecast page's past predictions
    # an origin T includes month T itself, so the outcome for horizon h is the month starting h months after T and
    # is complete only at the end of that month
    seen = r["origin"] + pd.to_timedelta((r["h"] + 1) * 30.44, unit="D")
    sc = pd.Series([float(np.clip(np.quantile(r.loc[seen <= o, "band_ratio"], 0.8), 1.0, 3.0))
                    if int((seen <= o).sum()) >= 8 else np.nan for o in r["origin"]])
    out["coverage80"] = r.assign(inside=(r["band_ratio"] <= sc).where(sc.notna())).groupby("h")["inside"].mean()
    return out
