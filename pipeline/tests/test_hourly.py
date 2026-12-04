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
    print(f"[ok] hourly model: curve recovered (R2 {m['r2_halfhour']:.2f}), wind lowers price with no cap "
          f"({np.nanmean(p0):.0f} -> {np.nanmean(p2):.0f}), batteries shave peaks, fuel passes through")


if __name__ == "__main__":
    main()
