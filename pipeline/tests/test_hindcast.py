"""Checks for past predictions (ukpp/forecast/hindcast.py).

    python tests/test_hindcast.py

A short-term prediction is the price at the origin plus the predicted change, dated h days later, with the actual
price and the no-change forecast beside it; the band surrounds the median once enough errors are known; long-term
rows keep the month and are widened by the calibration factor; only the last KEEP_YEARS years are kept.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ukpp.forecast import hindcast as HC  # noqa: E402


def main():
    rng = np.random.default_rng(0)
    origins = pd.date_range("2015-01-01", "2026-11-30", freq="D")
    level = pd.Series(80 + 20 * np.sin(np.arange(len(origins)) / 50), index=origins)
    rows = []
    for h in HC.SHORT_H:
        change = level.shift(-h).ffill() - level
        pred = change + rng.normal(0, 3, len(origins))
        rows.append(pd.DataFrame({"h": h, "origin": origins, "pred": pred.values, "actual": change.values,
                                  "vol": 5.0, "level": level.values}))
    oos = pd.concat(rows, ignore_index=True)

    lr = pd.DataFrame({"origin": pd.to_datetime(["2023-01-01", "2023-04-01", "2010-01-01"]), "h": [12, 12, 12],
                       "target": pd.to_datetime(["2024-01-01", "2024-04-01", "2011-01-01"]),
                       "p10": [80.0, 70.0, 50.0], "p50": [100.0, 90.0, 60.0], "p90": [130.0, 120.0, 70.0],
                       "actual": [95.0, 99.0, 61.0], "naive": [110.0, 85.0, 55.0]})
    bt = pd.DataFrame({"n": [3]}, index=pd.Index([12], name="h"))
    bt.attrs.update(rows=lr, band_scale=1.5)

    t0 = pd.Timestamp("2026-12-13")
    d = HC.build(oos, bt, t0, run_id=7)
    assert list(d.columns) == HC.COLS, d.columns
    assert (d["run_id"] == 7).all()
    assert pd.to_datetime(d["target_date"]).min() > t0 - pd.DateOffset(years=HC.KEEP_YEARS), "old rows kept"

    s7 = d[(d["model"] == "short") & (d["h"] == 7)].set_index("target_date")
    o = pd.Timestamp("2025-06-01")
    g = oos[(oos["h"] == 7) & (oos["origin"] == o)].iloc[0]
    r = s7.loc[(o + pd.Timedelta(days=7)).date()]
    assert abs(r["actual"] - round(g["level"] + g["actual"], 2)) < 0.011, "actual price"
    assert abs(r["naive"] - round(g["level"], 2)) < 0.011, "no-change forecast is the price at the origin"
    assert abs(r["p50"] - (g["level"] + g["pred"])) < 5, "median near level + predicted change"
    assert r["p10"] < r["p50"] < r["p90"], "band around the median"
    assert (d["money"][d["model"] == "short"] == "nominal").all()

    lo = d[d["model"] == "long"].set_index("target_date")
    assert len(lo) == 2, "the 2011 row is older than KEEP_YEARS"
    x = lo.loc[pd.Timestamp("2024-01-01").date()]
    assert x["p50"] == 100 and x["p10"] == 70 and x["p90"] == 145, "band widened by 1.5 around the median"
    assert x["money"] == "real"
    print("hindcast: ok")


if __name__ == "__main__":
    main()
