"""Long-term hourly model: the GB price from residual demand, half-hour by half-hour.

Why. The monthly regression (fundamentals.py) links the monthly price to gas and the low-carbon SHARE. It cannot
see that, as wind and solar grow, more and more half-hours have surplus low-carbon power and a price near zero or
below while the rest are still set by gas. It therefore had to be stopped at an 80% share. This model works where
the price is actually set.

1. Supply curve, fitted on every half-hour since 2019 (real money):
       price_hh = a(R) + b(R) x fuel
   R    = residual demand, GW = underlying demand (NESO national demand + embedded wind + embedded solar)
          - all wind (transmission + embedded) - embedded solar - nuclear
   fuel = gas (SAP) + carbon cost of a gas plant, GBP/MWh thermal (fundamentals.carbon_cost)
   a(R), b(R) are piecewise-linear in R (knots every 5 GW): with a large R, b is the heat rate of the marginal gas
   plant and a the scarcity premium; with R near or below zero, b falls towards 0 and a towards the surplus price.
2. Future half-hours: the last three years' half-hourly shapes for the same calendar month (demand, and output
   per MW of wind, solar and nuclear), scaled to the future month's capacities (pipeline_build, incl. rooftop
   solar) and demand (FES index). Batteries added since that year shift residual demand within each day: they
   charge in the lowest-R half-hours and discharge in the highest (2-hour duration, 85% round trip).
3. Monthly price = A_m + B_m x fuel_m, where A_m, B_m are the half-hourly a(R), b(R) averaged over the month for
   one of the weather years; each simulated path draws a weather year and uses the gas path from the gas model,
   plus the monthly residual (AR(1)) of the fit.

Bands: the simulated spread (gas paths, weather years, monthly residual) is widened by the factor that would have
held 80% of the backtest's outcomes (`band_scale`), as the short-term bands are.

Backtest (`backtest`): rolling quarterly origins since 2021, refitted on the data before each origin, capacity and
demand held at their origin values, compared with the monthly regression on the same origins. `run.py` uses this
model when `forecast.long_model` = "hourly", or "auto" (default) when its backtest error at 12 and 24 months is no
worse than the monthly model's.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..runlog import log
from . import fundamentals as F

KNOTS = np.arange(-20.0, 50.0, 5.0)           # GW
HH_CODES = {"price": "UK.POWER.MID.HH", "wind_tx": "UK.GEN.WIND.HH", "nuclear": "UK.GEN.NUCLEAR.HH",
            "nd": "UK.NESO.ND.HH", "emb_wind": "UK.NESO.EMB_WIND.HH", "emb_solar": "UK.NESO.EMB_SOLAR.HH"}
FIT_FROM = "2019-01-01"
PROFILE_YEARS = 3
BATTERY_HOURS, BATTERY_EFF = 2.0, 0.85
MIN_HALF_HOURS = 365 * 48
MIN_SUPPORT = 500            # half-hours of weight a knot needs before the curve is trusted there


# ------------------------------------------------------------------------------------------------ data
def dataset(lake, real_year: int, mdf: pd.DataFrame | None = None) -> pd.DataFrame | None:
    """One row per half-hour: price, R (GW), fuel, output per MW, month. None when the half-hourly history is short."""
    parts = []
    for k, code in HH_CODES.items():
        d = lake.read_hh(code)
        if d.empty:
            return None
        d = d.assign(settlement_date=pd.to_datetime(d["settlement_date"]))
        parts.append(d[["settlement_date", "settlement_period", "value"]].rename(columns={"value": k})
                     .drop_duplicates(["settlement_date", "settlement_period"], keep="last")
                     .set_index(["settlement_date", "settlement_period"]))
    hh = pd.concat(parts, axis=1, join="inner").reset_index()
    hh = hh[hh["settlement_date"] >= pd.Timestamp(FIT_FROM)].dropna()
    hh = hh[~((hh["wind_tx"] == 0) & (hh["nuclear"] == 0))]          # FUELHH publication outages stored as 0
    if len(hh) < MIN_HALF_HOURS:
        return None
    mdf = mdf if mdf is not None else F.monthly_inputs(lake, real_year=real_year)
    hh["month"] = hh["settlement_date"].dt.to_period("M").dt.to_timestamp()
    m = mdf.reindex(hh["month"].unique())
    defl = (m["deflator"] if "deflator" in m else pd.Series(1.0, index=m.index))
    hh["price"] = hh["price"] * hh["month"].map(defl).values
    gas_d = lake.read_daily(codes=["UK.GAS.SAP.GBPMWH"])
    g = pd.Series(gas_d["value"].values, index=pd.to_datetime(gas_d["obs_date"])).sort_index()
    g = g.reindex(pd.date_range(g.index.min(), hh["settlement_date"].max(), freq="D")).ffill(limit=5)
    hh["gas"] = hh["settlement_date"].map(g).values * hh["month"].map(defl).values
    carbon = m["carbon_th"] if "carbon_th" in m else pd.Series(np.nan, index=m.index)
    use_c = bool(carbon.notna().mean() >= 0.95)
    hh["fuel"] = hh["gas"] + (hh["month"].map(carbon).values if use_c else 0.0)
    hh.attrs["carbon"] = use_c
    wind = hh["wind_tx"] + hh["emb_wind"]
    demand = hh["nd"] + hh["emb_wind"] + hh["emb_solar"]
    hh["demand"] = demand / 1000
    hh["R"] = (demand - wind - hh["emb_solar"] - hh["nuclear"]) / 1000
    caps = m[["wind_cap", "solar_cap", "nuclear_cap"]]
    for col, cap in (("cf_wind", "wind_cap"), ("cf_solar", "solar_cap"), ("cf_nuclear", "nuclear_cap")):
        num = {"cf_wind": wind, "cf_solar": hh["emb_solar"], "cf_nuclear": hh["nuclear"]}[col]
        hh[col] = (num / hh["month"].map(caps[cap]).values).clip(0, 1.2)
    return hh.dropna(subset=["price", "fuel", "R"]).reset_index(drop=True)


# ------------------------------------------------------------------------------------------------ fit
def basis(R: np.ndarray) -> np.ndarray:
    """Hat functions on KNOTS (linear interpolation weights); R outside the knots is held at the end knot."""
    r = np.clip(np.asarray(R, dtype=float), KNOTS[0], KNOTS[-1])
    i = np.clip(np.searchsorted(KNOTS, r, side="right") - 1, 0, len(KNOTS) - 2)
    w = (r - KNOTS[i]) / (KNOTS[i + 1] - KNOTS[i])
    B = np.zeros((len(r), len(KNOTS)))
    B[np.arange(len(r)), i] = 1 - w
    B[np.arange(len(r)), i + 1] = w
    return B


def fit(hh: pd.DataFrame, smooth: float = 1e-4) -> dict:
    """Least squares with a penalty on the second differences of a(R) and b(R) across the knots: where half-hours
    are scarce (very high or very negative R) the curve continues smoothly instead of jumping."""
    Phi = basis(hh["R"].values)
    X = np.hstack([Phi, Phi * hh["fuel"].values[:, None]])
    y = hh["price"].values
    XtX = X.T @ X
    k = len(KNOTS)
    D2 = np.diff(np.eye(k), n=2, axis=0)
    P = np.zeros((2 * k, 2 * k))
    P[:k, :k] = D2.T @ D2
    P[k:, k:] = D2.T @ D2 * 400.0                  # b is per GBP of fuel: scale its roughness like a's at ~20/MWh
    lam = smooth * np.trace(XtX) / X.shape[1]
    coef = np.linalg.solve(XtX + lam * P + 1e-9 * np.trace(XtX) * np.eye(2 * k), X.T @ y)
    a, b = coef[:len(KNOTS)].copy(), coef[len(KNOTS):].copy()
    fitted = X @ coef
    # outside the residual demand seen often enough (MIN_SUPPORT half-hours' weight on a knot), hold the curve flat
    # at the last well-supported knot: a straight-line extrapolation into deep surplus (R far below anything seen)
    # would invent ever more negative prices
    support = Phi.sum(axis=0)
    ok = np.flatnonzero(support >= MIN_SUPPORT)
    if len(ok):
        lo, hi = ok.min(), ok.max()
        a[:lo], b[:lo] = a[lo], b[lo]
        a[hi + 1:], b[hi + 1:] = a[hi], b[hi]
    b = np.clip(b, 0, None)
    # monthly residual (what the half-hour model misses on average in a month): AR(1)
    res_m = pd.Series(y - fitted).groupby(hh["month"].values).mean()
    phi = float(np.clip(res_m.autocorr(1), 0, 0.95)) if len(res_m) > 12 else 0.0
    sd = float(np.std(res_m.values[1:] - phi * res_m.values[:-1], ddof=1)) if len(res_m) > 2 else 0.0
    r2_hh = 1 - np.var(y - fitted) / np.var(y)
    mon = pd.DataFrame({"y": y, "f": fitted}).groupby(hh["month"].values).mean()
    r2_m = 1 - np.var(mon["y"] - mon["f"]) / np.var(mon["y"])
    return {"a": a, "b": b, "support": support.round(0), "phi_m": phi, "sd_m": sd, "resid_last": float(res_m.iloc[-1]),
            "r2_halfhour": float(r2_hh), "r2_month": float(r2_m), "n": int(len(hh)), "carbon": hh.attrs.get("carbon", False),
            "sample": (str(hh["settlement_date"].min().date()), str(hh["settlement_date"].max().date()))}


def curve(model: dict) -> pd.DataFrame:
    """The fitted supply curve at each knot, for the portal: price = a + b x fuel."""
    return pd.DataFrame({"R_gw": KNOTS, "a": model["a"].round(3), "b": model["b"].round(4),
                         "half_hours": model.get("support", np.full(len(KNOTS), np.nan))})


# ------------------------------------------------------------------------------------------------ profiles
def profiles(hh: pd.DataFrame, years: int = PROFILE_YEARS) -> dict:
    """{(weather_year, month_number): arrays of demand (GW), cf_wind, cf_solar, cf_nuclear, day index,
    plus that month's battery GW reference (set by the caller)} from the last `years` years."""
    end = hh["settlement_date"].max()
    h = hh[hh["settlement_date"] > end - pd.DateOffset(years=years)]
    h = h.dropna(subset=["demand", "cf_wind", "cf_solar", "cf_nuclear"])
    out = {}
    for (y, mo), g in h.groupby([h["settlement_date"].dt.year, h["settlement_date"].dt.month]):
        if len(g) < 20 * 48:                       # skip part months
            continue
        out[(int(y), int(mo))] = {"demand": g["demand"].values, "cf_wind": g["cf_wind"].values,
                                  "cf_solar": g["cf_solar"].values, "cf_nuclear": g["cf_nuclear"].values,
                                  "day": g["settlement_date"].values, "month": pd.Timestamp(int(y), int(mo), 1)}
    return out


def shift_storage(R: np.ndarray, day: np.ndarray, gw: float, hours: float = BATTERY_HOURS,
                  eff: float = BATTERY_EFF) -> np.ndarray:
    """Within each day, extra batteries of `gw` charge in the lowest-R half-hours and discharge in the highest."""
    if gw <= 0:
        return R
    R = R.copy()
    n = max(1, int(round(hours * 2)))              # half-hours at full power
    for d in np.unique(day):
        idx = np.flatnonzero(day == d)
        if len(idx) < 2 * n:
            continue
        order = idx[np.argsort(R[idx])]
        R[order[:n]] += gw                          # charging adds demand
        R[order[-n:]] -= gw * eff                   # discharging serves demand
    return R


def month_terms(model: dict, prof: dict, months: pd.DatetimeIndex, caps: pd.DataFrame, demand_index: pd.Series | None,
                battery_gw: pd.Series | None, battery_then: dict | None) -> dict:
    """{month: [(A, B) per weather year]} for future months (caps in MW)."""
    out = {}
    for m in months:
        cands = sorted(k for k in prof if k[1] == m.month)          # by weather year, so simulate can keep one
        terms = []
        for k in cands:
            p = prof[k]
            di = float(demand_index.get(m, 1.0)) if demand_index is not None else 1.0
            R = (p["demand"] * di - p["cf_wind"] * caps.at[m, "wind"] / 1000 - p["cf_solar"] * caps.at[m, "solar"] / 1000
                 - p["cf_nuclear"] * caps.at[m, "nuclear"] / 1000)
            if battery_gw is not None:
                # batteries already in the shapes: those of the year the half-hours come from (a reanalysis weather
                # year uses a recent year's half-hours, weather_years.build)
                extra = float(battery_gw.get(m, 0.0)) - float((battery_then or {}).get(p.get("base_year", k[0]), 0.0))
                R = shift_storage(R, p["day"], max(extra, 0.0))
            Phi = basis(R)
            dem = p["demand"] * di
            # share of demand met by wind, solar and nuclear in each half-hour, after batteries; output beyond
            # demand (exported, curtailed or stored and lost) is not counted
            served = float(1 - np.clip(R, 0, None).sum() / max(dem.sum(), 1e-9))
            terms.append((float((Phi @ model["a"]).mean()), float((Phi @ model["b"]).mean()), float((R < 0).mean()), served))
        out[m] = terms
    return out


def simulate(model: dict, terms: dict, months: pd.DatetimeIndex, fuel: np.ndarray, seed: int = 7) -> np.ndarray:
    """fuel: (n paths, T months) GBP/MWh thermal incl. carbon. Returns monthly price paths (n, T)."""
    rng = np.random.default_rng(seed)
    n, T = fuel.shape
    price = np.full((n, T), np.nan)
    e = np.full(n, model["resid_last"])
    # each path keeps one weather year for a whole calendar year (terms are listed by weather year), so a still or
    # cold year moves all of its months together; before 6 Dec 2026 each month drew its own year
    u = {}
    for t, m in enumerate(months):
        e = model["phi_m"] * e + rng.normal(0, model["sd_m"], n)
        tm = terms.get(m) or []
        if not tm:
            continue
        if m.year not in u:
            u[m.year] = rng.random(n)
        pick = np.minimum((u[m.year] * len(tm)).astype(int), len(tm) - 1)
        A = np.array([tm[i][0] for i in pick])
        B = np.array([tm[i][1] for i in pick])
        price[:, t] = A + B * fuel[:, t] + e
    return price


def served_share(terms: dict) -> pd.Series:
    """Share of demand met by low-carbon output (wind, solar, nuclear), half-hour by half-hour, surplus not counted,
    by month (average over weather years). Unlike output / demand it cannot pass 100%."""
    return pd.Series({m: float(np.mean([x[3] for x in v])) if v else np.nan for m, v in terms.items()})


def surplus_share(terms: dict) -> pd.Series:
    """Share of half-hours with residual demand below zero, by month (average over weather years)."""
    return pd.Series({m: float(np.mean([x[2] for x in v])) if v else np.nan for m, v in terms.items()})


# ------------------------------------------------------------------------------------------------ backtest
def backtest(hh: pd.DataFrame, mdf: pd.DataFrame, horizons=(3, 6, 12, 24), start: str = "2021-01-01",
             wx: pd.DataFrame | None = None) -> pd.DataFrame:
    """Rolling-origin test against the monthly regression on the same origins (same gas model and information)."""
    rows = []
    act = mdf["price"].dropna()
    origins = [o for o in pd.date_range(start, act.index.max(), freq="QS") if o - pd.DateOffset(years=2) > hh["month"].min()]
    for T0 in origins:
        past = hh[hh["month"] < T0]
        if len(past) < MIN_HALF_HOURS:
            continue
        try:
            hm = fit(past)
            mm = F.fit(mdf[mdf.index < T0])
        except Exception:
            continue
        if wx is not None and len(wx):                 # weather years from reanalysis known at the origin
            from .weather_years import build
            prof, _ = build(past, wx[wx.index < T0], until=T0)
        else:
            prof = profiles(past)
        months = pd.date_range(T0, periods=max(horizons), freq="MS")
        last = mdf[mdf.index < T0].iloc[-1]
        caps = pd.DataFrame({"wind": last["wind_cap"], "solar": last["solar_cap"], "nuclear": last["nuclear_cap"]}, index=months)
        terms = month_terms(hm, prof, months, caps, None, None, None)
        # gas paths from the monthly model's gas process; the same paths feed both models
        rec = mdf[(mdf.index < T0) & (mdf.index >= T0 - pd.DateOffset(years=3))]
        lc = pd.Series(rec["lowcarbon"].groupby(rec.index.month).mean().reindex(months.month).values, index=months)
        if lc.isna().any():
            continue
        p_month, gas = F.simulate(mm, months, lc, n=400, seed=1)
        c_last = float(mdf["carbon_th"][mdf.index < T0].dropna().iloc[-1]) if hm["carbon"] else 0.0
        p_hour = simulate(hm, terms, months, gas + c_last, seed=1)
        naive = float(act[act.index < T0].iloc[-3:].mean())
        for h in horizons:
            tgt = months[h - 1]
            if tgt in act.index and np.isfinite(p_hour[:, h - 1]).all():
                q10, q50, q90 = np.percentile(p_hour[:, h - 1], [10, 50, 90])
                a_ = float(act[tgt])
                # how far outside its band the outcome fell (1 = on the edge), for calibration
                rows.append({"origin": T0, "h": h, "target": tgt, "actual": a_, "hourly": float(np.median(p_hour[:, h - 1])),
                             "p10": float(q10), "p50": float(np.median(p_hour[:, h - 1])), "p90": float(q90),
                             "band_ratio": (a_ - q50) / max(q90 - q50, 1e-6) if a_ >= q50 else (q50 - a_) / max(q50 - q10, 1e-6),
                             "monthly": float(np.median(p_month[:, h - 1])), "naive": naive,
                             "hourly_in80": bool(np.percentile(p_hour[:, h - 1], 10) <= act[tgt] <= np.percentile(p_hour[:, h - 1], 90))})
    r = pd.DataFrame(rows)
    if r.empty:
        return r
    g = r.groupby("h")
    out = pd.DataFrame({"n": g.size(),
                        "mae_hourly": g.apply(lambda x: (x["hourly"] - x["actual"]).abs().mean()),
                        "mae_monthly": g.apply(lambda x: (x["monthly"] - x["actual"]).abs().mean()),
                        "mae_naive": g.apply(lambda x: (x["naive"] - x["actual"]).abs().mean()),
                        "coverage80_hourly": g["hourly_in80"].mean()})
    # band calibration: widen the simulated spread around the median by the factor that would have put 80% of
    # these outcomes inside the 10-90% band (never narrower than simulated, at most 3x)
    out.attrs["band_scale"] = float(np.clip(np.quantile(r["band_ratio"], 0.8), 1.0, 3.0))
    # the coverage reported is out of sample: each outcome is judged against a band scaled only from outcomes
    # already known at its origin (at least 8), as the short-term bands are; scaling with all outcomes and then
    # counting the same outcomes would give 80% by construction
    r = r.sort_values("origin").reset_index(drop=True)
    seen = r["origin"] + pd.to_timedelta(r["h"] * 30.44, unit="D")
    sc = pd.Series([float(np.clip(np.quantile(r.loc[seen <= o, "band_ratio"], 0.8), 1.0, 3.0))
                    if int((seen <= o).sum()) >= 8 else np.nan for o in r["origin"]])
    r["inside_cal"] = (r["band_ratio"] <= sc).where(sc.notna())
    out["coverage80_calibrated"] = r.groupby("h")["inside_cal"].mean()
    out.attrs["rows"] = r                       # per-origin predictions, for the Forecast page's past predictions
    log.info("hourly model backtest (band scale %.2f):\n%s", out.attrs["band_scale"], out.round(2).to_string())
    return out


def widen(sims: np.ndarray, scale: float) -> np.ndarray:
    """Spread the simulated paths around their median by `scale` (from backtest's band calibration)."""
    if not scale or scale == 1.0:
        return sims
    med = np.nanmedian(sims, axis=0, keepdims=True)
    return med + scale * (sims - med)
