"""Checks for the short-term forecaster on data where the truth is known.

    python tests/test_forecast.py

1. A price that follows a wind index two days late: the model must beat 'no change' clearly at 1-3 days.
2. A random-walk price with unrelated drivers: the model must not claim skill (no look-ahead, no overfitting),
   and the 10-90% band must contain roughly 80% of outcomes.
"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ukpp.forecast import short  # noqa: E402

warnings.simplefilter("ignore")
RNG = np.random.default_rng(11)


def panel(n=2600, lead=True):
    idx = pd.date_range("2018-01-01", periods=n, freq="D")
    wind = pd.Series(RNG.normal(size=n), idx).rolling(3, min_periods=1).mean()
    gas = pd.Series(30 + np.cumsum(RNG.normal(0, 0.5, n)), idx)
    if lead:
        price = 2.2 * gas - 25 * wind.shift(2).fillna(0) + RNG.normal(0, 6, n)
    else:
        price = pd.Series(80 + np.cumsum(RNG.normal(0, 8, n)), idx)
    return pd.DataFrame({short.TARGET: price, "UK.WX.WINDPOWER": wind, "UK.GAS.SAP.GBPMWH": gas,
                         "UK.DEMAND.INDO": RNG.normal(size=n)}, index=idx)


def main():
    oos, _ = short.walk_forward(panel(lead=True), horizons=[1, 2, 3, 7])
    sk = short.skill_table(oos)
    print(sk.round(3).to_string())
    assert (sk.loc[[1, 2], "skill"] > 0.2).all(), "a 2-day leading driver must give clear skill"
    oos2, _ = short.walk_forward(panel(lead=False), horizons=[1, 7, 30])
    sk2 = short.skill_table(oos2)
    print(sk2.round(3).to_string())
    assert (sk2["skill"] < 0.05).all(), "no skill may be claimed on a random walk"
    assert sk2["coverage80"].between(0.72, 0.88).all(), "the 10-90% band should hold about 80%"
    print("[ok] short-term forecaster: finds a planted lead, claims nothing on a random walk, bands hold ~80%")
    # EU storage enters as a level and a year-on-year gap, using only past values
    p = panel(n=800)
    p["EU.GAS.STORAGE.FULL.EU"] = 50 + 40 * np.sin(2 * np.pi * np.arange(800) / 365.25)
    f = short.features(p)
    assert f["eu_storage_full_level"].iloc[500] == p["EU.GAS.STORAGE.FULL.EU"].iloc[500]
    assert abs(f["eu_storage_full_yoy"].iloc[500] - (p["EU.GAS.STORAGE.FULL.EU"].iloc[500] - p["EU.GAS.STORAGE.FULL.EU"].iloc[136])) < 1e-9
    assert f["eu_storage_full_yoy"].iloc[:364].isna().all()
    print("[ok] short-term forecaster: EU storage level and year-on-year features")


if __name__ == "__main__":
    main()
