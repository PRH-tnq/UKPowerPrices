"""Checks that the statistics do what they claim, on data where the truth is known.

    python tests/validate_stats.py

1. Point-in-time dating: monthly values move to month end + 5 days; project series move 183 days; series
   calculated by UKPP (gas in GBP/MWh) take their slowest input's delay.
2. Transforms are causal: changing future data never changes a past transformed value.
3. Granger verdicts on planted cases (daily, ~10 years with a volatile spell like 2021-22):
     leader      price depends on x two days earlier           -> predictive
     follower    x copies yesterday's price plus noise           -> not predictive
     same-day    price and x share a same-day shock only         -> not predictive
     decoy       an unrelated random walk                         -> not predictive
4. False positives: 200 unrelated series, half sharing the price's volatile spell, give about 5-6% raw
   rejections and no "predictive" verdicts.
5. Monthly look-ahead: a monthly average of a same-day driver looks like a strong "1-day lead"
   when dated at the start of its month, and not once dated by publication.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ukpp.analysis import correlate, granger, timing  # noqa: E402

RNG = np.random.default_rng(7)


@dataclass
class Def:
    native_freq: str = "D"
    source: str = "ELEXON"
    category: str = "x"


def check_timing():
    long = pd.DataFrame({"series_code": ["M1", "M1", "CAP", "D1"],
                         "obs_date": pd.to_datetime(["2020-01-01", "2020-02-01", "2020-03-10", "2020-03-10"]),
                         "value": [1.0, 2.0, 3.0, 4.0]})
    defs = {"M1": Def("M", "WB_PINK"), "CAP": Def("D", "DERIVED", "capacity"), "D1": Def()}
    out = timing.point_in_time(long, defs.get).set_index(["series_code", "value"])["obs_date"]
    assert out[("M1", 1.0)] == pd.Timestamp("2020-02-05"), out[("M1", 1.0)]
    assert out[("M1", 2.0)] == pd.Timestamp("2020-03-05"), out[("M1", 2.0)]     # leap-year February
    assert out[("CAP", 3.0)] == pd.Timestamp("2020-09-09")
    assert out[("D1", 4.0)] == pd.Timestamp("2020-03-10")
    # a series calculated by UKPP takes its slowest input's delay: gas in GBP/MWh is known when the SAP is (next day)
    from ukpp import registry
    registry.define_series("UK.GAS.SAP", "GB gas price (System Average Price, SAP)", "gas_price", "p/therm", "NGT_SAP",
                           region_code="GBR", fill_method="ffill_limited")     # as the SAP import registers it
    codes = ["UK.GAS.SAP", "UK.GAS.SAP.GBPMWH", "UK.POWER.SPARK.CLEAN", "OIL.BRENT.GBP"]
    long2 = pd.DataFrame({"series_code": codes, "obs_date": pd.Timestamp("2020-03-10"), "value": range(4)})
    out2 = timing.point_in_time(long2, registry.get).set_index("series_code")["obs_date"]
    assert out2["UK.GAS.SAP.GBPMWH"] == out2["UK.GAS.SAP"] == pd.Timestamp("2020-03-11"), out2
    assert out2["UK.POWER.SPARK.CLEAN"] == pd.Timestamp("2020-03-11") and out2["OIL.BRENT.GBP"] == pd.Timestamp("2020-03-10")
    print("[ok] point-in-time dating (derived series carry their inputs' delay)")


def check_causal():
    idx = pd.date_range("2012-01-01", periods=2500, freq="D")
    s = pd.Series(np.cumsum(RNG.normal(size=len(idx))) + 5 * np.sin(np.arange(len(idx)) * 2 * np.pi / 365.25), idx)
    s2 = s.copy()
    cut = 2000
    s2.iloc[cut:] += RNG.normal(0, 50, len(idx) - cut)          # rewrite the future
    for tf in ("diff", "anom", "yoy"):
        a = correlate.transform(s, tf, True).iloc[:cut]
        b = correlate.transform(s2, tf, True).iloc[:cut]
        assert np.allclose(a.fillna(0), b.fillna(0)), f"{tf} uses future data"
    print("[ok] transforms use only past data")


def _world(n=3650):
    idx = pd.date_range("2016-01-01", periods=n, freq="D")
    vol = np.where((idx >= "2021-07-01") & (idx < "2023-01-01"), 4.0, 1.0)      # a volatile spell
    leader = pd.Series(RNG.normal(size=n), idx)
    common = RNG.normal(size=n)
    y = np.zeros(n)
    e = RNG.standard_t(4, n) * vol
    for t in range(2, n):
        y[t] = 0.5 * y[t - 1] + 0.6 * leader.iloc[t - 2] * vol[t] + 0.8 * common[t] * vol[t] + e[t]
    weekday = np.where(idx.dayofweek >= 5, -3.0, 0.0)
    price = pd.Series(50 + np.cumsum(y) * 0.2 + y + weekday, idx)
    follower = price.shift(1) + RNG.normal(0, 2, n)
    sameday = pd.Series(common + RNG.normal(0, 0.3, n), idx).cumsum()
    decoy = pd.Series(np.cumsum(RNG.normal(size=n)), idx)
    panel = pd.DataFrame({"PRICE": price, "LEADER": leader.cumsum(), "FOLLOWER": follower,
                          "SAMEDAY": sameday, "DECOY": decoy})
    return panel


def check_granger():
    panel = _world()
    meta = {c: {"daily": True, "fill": "none", "name": c, "category": "x"} for c in panel.columns}
    feats = ["LEADER", "FOLLOWER", "SAMEDAY", "DECOY"]
    out = granger.run(panel, meta, "PRICE", feats, 1, correlate.transform).set_index("feature_code")
    print(out[["best_lag", "f_stat", "q_value", "oos_r2", "oos_p", "verdict"]].round(4).to_string())
    assert out.loc["LEADER", "verdict"] == "predictive", "planted 2-day leader must be found"
    for f in ("FOLLOWER", "SAMEDAY", "DECOY"):
        assert out.loc[f, "verdict"] != "predictive", f"{f} must not be called predictive"
    print("[ok] Granger verdicts on planted cases")


def check_false_positives(k=200):
    """Unrelated series, half of them volatile in the same spell as the price (the case where an
    ordinary F-test over-rejects). None may be called predictive."""
    panel = _world()
    idx = panel.index
    vol = np.where((idx >= "2021-07-01") & (idx < "2023-01-01"), 4.0, 1.0)
    cols = {}
    for i in range(k):
        e = RNG.standard_t(4, len(idx)) * (vol if i % 2 else 1.0)
        cols[f"NULL{i}"] = np.cumsum(e)
    panel = pd.concat([panel[["PRICE"]], pd.DataFrame(cols, index=idx)], axis=1)
    meta = {c: {"daily": True, "fill": "none", "name": c, "category": "x"} for c in panel.columns}
    out = granger.run(panel, meta, "PRICE", list(cols), 1, correlate.transform)
    raw = int((out["p_value"] < 0.05).sum())
    pred = int((out["verdict"] == "predictive").sum())
    print(f"  {k} unrelated series: {raw} with raw p < 0.05 (nominal {k // 20}), "
          f"{int((out['q_value'] < 0.05).sum())} after FDR, {pred} called predictive")
    assert raw <= 0.1 * k and pred == 0, "too many false rejections"
    print("[ok] false-positive control")


def check_monthly_leak():
    """A monthly average of a same-day driver, stored at the start of its month vs at publication."""
    n = 3650
    idx = pd.date_range("2016-01-01", periods=n, freq="D")
    z = pd.Series(RNG.normal(size=n), idx).rolling(20, min_periods=1).mean() * 10   # short memory
    price = 50 + z + RNG.normal(0, 1, n)
    monthly = z.resample("MS").mean()
    results = {}
    for label, dates in (("start of month", monthly.index),
                         ("publication", timing.available_dates(pd.Series(monthly.index), "month", 5))):
        x = pd.Series(monthly.values, index=pd.DatetimeIndex(dates)).reindex(idx).ffill()
        r = price.corr(x.shift(1))
        results[label] = r
    print(f"  r(price, monthly average lagged 1 day): dated at {results['start of month']:.2f} at month start, "
          f"{results['publication']:.2f} at publication")
    assert results["start of month"] > 0.5 and abs(results["publication"]) < 0.2
    print("[ok] monthly look-ahead removed by publication dating")


if __name__ == "__main__":
    check_timing()
    check_causal()
    check_monthly_leak()
    check_granger()
    check_false_positives()
    print("all statistics checks passed")
