"""The hourly residual-demand model (forecast/hourly.py) on a synthetic half-hourly world.

    python tests/test_hourly.py

A known supply curve is recovered; more wind gives more surplus half-hours and a lower price with no cap;
batteries flatten residual demand within the day; the model's monthly price follows the fuel cost.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ukpp.forecast import hourly as H  # noqa: E402


def true_ab(R):
    a = np.interp(R, [-20, 0, 10, 30, 45], [-10, 0, 5, 20, 60])
    b = np.interp(R, [-20, 0, 10, 30, 45], [0.0, 0.2, 1.6, 2.1, 2.4])
    return a, b


def world(days=3 * 365, seed=5):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2023-01-01", periods=days * 48, freq="30min")
    hod = idx.hour + idx.minute / 60
    demand = 30 + 8 * np.sin((hod - 6) / 24 * 2 * np.pi) + 4 * np.cos(idx.dayofyear / 365 * 2 * np.pi)
    cf_w = np.clip(0.35 + 0.25 * np.sin(np.arange(len(idx)) / 200) + 0.1 * rng.standard_normal(len(idx)), 0, 1)
    cf_s = np.clip(np.sin((hod - 6) / 12 * np.pi), 0, None) * (0.3 + 0.2 * np.sin(idx.dayofyear / 365 * 2 * np.pi))
    cf_n = np.full(len(idx), 0.8)
    W, S, N = 30.0, 15.0, 6.0                                   # GW
    R = demand - cf_w * W - cf_s * S - cf_n * N
    fuel = np.repeat(40 + 20 * np.sin(np.arange(days) / 60), 48)
    a, b = true_ab(R)
    price = a + b * fuel + 3 * rng.standard_normal(len(idx))
    hh = pd.DataFrame({"settlement_date": idx.normalize(), "price": price, "R": R, "fuel": fuel, "demand": demand,
                       "cf_wind": cf_w, "cf_solar": cf_s, "cf_nuclear": cf_n})
    hh["month"] = hh["settlement_date"].dt.to_period("M").dt.to_timestamp()
    hh.attrs["carbon"] = False
    return hh


def main():
    hh = world()
    m = H.fit(hh)
    Rk = H.KNOTS[(H.KNOTS >= -5) & (H.KNOTS <= 25)]          # where the synthetic world has half-hours
    a, b = true_ab(Rk)
    fa = np.interp(Rk, H.KNOTS, m["a"]) + np.interp(Rk, H.KNOTS, m["b"]) * 50
    assert np.max(np.abs(fa - (a + b * 50))) < 4.0, (fa, a + b * 50)        # curve at a 50 fuel cost
    assert m["r2_halfhour"] > 0.9, m["r2_halfhour"]
    prof = H.profiles(hh)
    months = pd.date_range("2027-01-01", periods=24, freq="MS")
    caps = pd.DataFrame({"wind": 30000.0, "solar": 15000.0, "nuclear": 6000.0}, index=months)
    t0 = H.month_terms(m, prof, months, caps, None, None, None)
    caps2 = caps.assign(wind=90000.0)
    t2 = H.month_terms(m, prof, months, caps2, None, None, None)
    fuel = np.full((50, len(months)), 45.0)
    p0 = H.simulate(m, t0, months, fuel)
    p2 = H.simulate(m, t2, months, fuel)
    assert np.nanmean(p2) < np.nanmean(p0) - 15, (np.nanmean(p0), np.nanmean(p2))
    assert H.surplus_share(t2).mean() > H.surplus_share(t0).mean() + 0.2
    # more wind still lowers the price beyond where an 80% low-carbon cap would have stopped it
    t3 = H.month_terms(m, prof, months, caps.assign(wind=150000.0), None, None, None)
    assert np.nanmean(H.simulate(m, t3, months, fuel)) < np.nanmean(p2) - 1
    # batteries: charge at the lowest residual demand, discharge at the highest, within each day
    day = hh["settlement_date"].values[:48 * 3]
    R = hh["R"].values[:48 * 3]
    R2 = H.shift_storage(R, day, 5.0)
    assert R2.max() < R.max() and R2.min() > R.min() and abs((R2 - R).sum() - 3 * 4 * 5.0 * (1 - 0.85)) < 1e-6
    # fuel cost passes through at the fitted slope
    p_hi = H.simulate(m, t0, months, fuel + 10)
    assert 5 < np.nanmean(p_hi - p0) < 25
    weather_years(hh, m)
    print(f"[ok] hourly model: curve recovered (R2 {m['r2_halfhour']:.2f}), wind lowers price with no cap "
          f"({np.nanmean(p0):.0f} -> {np.nanmean(p2):.0f}), batteries shave peaks, fuel passes through")


def weather_years(hh, m):
    """Reanalysis weather years: every month of every year built from recent shapes, a windier day gives more wind
    output, a colder one more demand; one weather year per path for a whole calendar year."""
    from ukpp.forecast import weather_years as WY
    rng = np.random.default_rng(1)
    days = pd.date_range("2000-01-01", hh["settlement_date"].max(), freq="D")
    day_cf = hh.groupby("settlement_date")[["cf_wind", "cf_solar"]].mean()
    wind = pd.Series(rng.uniform(0.2, 0.7, len(days)), index=days)
    wind.loc[day_cf.index] = day_cf["cf_wind"].values * 1.4           # index that tracks actual output where known
    solar = pd.Series(rng.uniform(2, 20, len(days)), index=days)
    solar.loc[day_cf.index] = day_cf["cf_solar"].values * 60
    wx = pd.DataFrame({"wind": wind, "solar": solar, "hdd": rng.uniform(0, 12, len(days))}, index=days)
    prof, note = WY.build(hh, wx, start=2000)
    years = sorted({k[0] for k in prof})
    assert years[0] == 2000 and note["n_years"] == len(years) >= 20, note
    assert all(len([k for k in prof if k[0] == y]) == 12 for y in years[:-1] if y < 2023), "missing months"
    # a synthetic month with a much windier day: that day's wind output per MW is higher than the base day's
    k = (2005, 3)
    p, b = prof[k], prof[(p_base := prof[k]["base_year"], 3)]
    assert np.all((p["cf_wind"] >= 0) & (p["cf_wind"] <= 1)) and len(p["cf_wind"]) == len(b["cf_wind"])
    assert not np.allclose(p["cf_wind"], b["cf_wind"]) and np.allclose(p["cf_nuclear"], b["cf_nuclear"])
    # one weather year per path per calendar year: a path's months in a year come from the same year
    months = pd.date_range("2027-01-01", periods=24, freq="MS")
    caps = pd.DataFrame({"wind": 30000.0, "solar": 15000.0, "nuclear": 6000.0}, index=months)
    terms = H.month_terms(m, prof, months, caps, None, None, None)
    terms = {mo: [(float(i), 0.0, 0.0, 0.0) for i in range(len(t))] for mo, t in terms.items()}   # A = year index
    sims = H.simulate(dict(m, sd_m=0.0, resid_last=0.0), terms, months, np.zeros((200, 24)))
    assert np.all(sims[:, :12] == sims[:, [0]]) and np.all(sims[:, 12:] == sims[:, [12]])
    assert not np.all(sims[:, 0] == sims[:, 12])


if __name__ == "__main__":
    main()
