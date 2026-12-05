"""Checks for the build-out model's history (forecast/pipeline_build.py) and the hourly served share (no network).

    python tests/test_pipeline.py

1. build_curve: pending projects are censored, not failures; cancelled ones are never built; capacity-weighted.
2. _km_stats: chance given age falls as a consent ages unbuilt; the remaining wait is measured from that age.
3. The nuclear schedule: AGR closures and new reactors at the operators' dates; announced SMRs not counted.
4. served_share: output beyond demand is not counted, so the share stays at or below 100%.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ukpp.forecast import hourly as H, pipeline_build as PB  # noqa: E402
from ukpp.projects import corrections as C  # noqa: E402


def main():
    today = pd.Timestamp("2026-12-01")
    # 10 consents in 2016: 4 built after 2 years, 2 cancelled, 4 still pending (10 years old) -> 40% built
    a = pd.Series(pd.Timestamp("2016-01-01"), index=range(10))
    b = pd.Series([pd.Timestamp("2018-01-01")] * 4 + [pd.NaT] * 6, index=range(10))
    st = pd.Series(["operating"] * 4 + ["cancelled"] * 2 + ["permitted"] * 4, index=range(10))
    F = PB.build_curve(a, b, st, pd.Series(1.0, index=range(10)), today)
    assert abs(F.loc[2.25] - 0.4) < 1e-9 and abs(F.iloc[-1] - 0.4) < 1e-9, F
    # same, but the pending ones are only 1 year old: they are censored, so the curve is estimated from the rest
    a2 = pd.Series([pd.Timestamp("2016-01-01")] * 6 + [pd.Timestamp("2025-12-01")] * 4, index=range(10))
    F2 = PB.build_curve(a2, b, st, pd.Series(1.0, index=range(10)), today)
    assert abs(F2.loc[2.25] - 4 / 6) < 1e-9, F2          # pending ones leave the denominator after their age
    # capacity weighting: a big cancelled project weighs more than many small built ones
    F3 = PB.build_curve(a, b, st, pd.Series([1.0] * 4 + [100.0] * 2 + [1.0] * 4, index=range(10)), today)
    assert F3.iloc[-1] < 0.05
    k = PB._km_stats(F)
    assert k["p_at"](0) > k["p_at"](3) >= 0 and abs(k["wait_at"](0) - 2.0) < 0.3, (k["p_at"](0), k["p_at"](3), k["wait_at"](0))
    # nuclear schedule
    s = C.NUCLEAR_SCHEDULE
    assert s["G100000501029"]["close"] == "2030-03-31" and s["G100000501025"]["close"] == "2028-03-31"
    assert s["G100000501035"]["online"].startswith("2030") and s["G100001017733"]["online"] >= "2037"
    assert all(v["p"] <= 0.9 for v in s.values() if "p" in v)
    # served share
    prof = {(2025, 1): {"demand": np.array([30.0, 30.0, 30.0, 30.0]), "cf_wind": np.array([0.1, 0.9, 0.9, 0.1]),
                        "cf_solar": np.zeros(4), "cf_nuclear": np.zeros(4), "day": np.array([1, 1, 2, 2])}}
    months = pd.DatetimeIndex(["2030-01-01"])
    caps = pd.DataFrame({"wind": [60000.0], "solar": [0.0], "nuclear": [0.0]}, index=months)
    model = {"a": np.zeros(len(H.KNOTS)), "b": np.zeros(len(H.KNOTS))}
    t = H.month_terms(model, prof, months, caps, None, None, None)
    sv = H.served_share(t).iloc[0]
    assert abs(sv - (6 + 30 + 30 + 6) / 120) < 1e-9, sv              # 54 GW of wind in a 30 GW hour counts as 30
    assert H.surplus_share(t).iloc[0] == 0.5
    print("[ok] build-out: censored build curve, chance and wait by consent age, nuclear schedule; served share <= 100%")


def rollup_never_negative():
    """An end dated before its start (source data error) must not push a stock below zero."""
    from ukpp.projects import rollup as R
    p = pd.DataFrame({"id": [1, 2], "tech_group": ["SOLAR", "SOLAR"], "status": ["operating", "construction"],
                      "qty": [10.0, 20.0]})
    dates = pd.DataFrame({"first_mention": [pd.Timestamp("2020-06-01"), pd.Timestamp("2021-01-01")],
                          "commissioned": [pd.Timestamp("2020-01-01"), pd.NaT],          # built before first mention
                          "construction_start": [pd.Timestamp("2020-03-01"), pd.Timestamp("2022-01-01")],
                          "cancelled": [pd.NaT, pd.Timestamp("2021-06-01")]},          # cancelled before start
                         index=pd.Index([1, 2], dtype="int64"))
    ev = R._events(p, dates, pd.Timestamp("2015-01-01"), pd.Timestamp("2026-12-01"))
    for metric in ("PIPE", "CONS"):
        e = ev[ev["metric"] == metric].sort_values(["date", "delta"], ascending=[True, False])
        stock = e["delta"].cumsum()
        assert stock.min() >= -1e-9 and abs(stock.iloc[-1]) < 1e-9, (metric, e)
    print("[ok] rollup: windows that end before they start close at once; stocks never go below zero")


if __name__ == "__main__":
    main()
    rollup_never_negative()
