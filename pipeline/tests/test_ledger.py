"""Checks for the forecast ledger (ukpp/forecast/ledger.py).

    python tests/test_ledger.py

A perfect forecast scores 0 error and full coverage; a forecast 10 too high scores bias +10; actual prices are put
into the forecast's money with CPI; the no-change benchmark uses the last price at the forecast date; pooling
weights by days scored.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ukpp.forecast import ledger as LG  # noqa: E402
from ukpp.outlook.basis import Deflator  # noqa: E402


def main():
    days = pd.date_range("2025-01-01", "2025-12-31", freq="D")
    actual = pd.Series(100 + 10 * np.sin(np.arange(len(days)) / 9), index=days)
    flat = Deflator(pd.Series([100.0] * 36, index=pd.date_range("2024-01-01", periods=36, freq="MS")), 0.0)
    as_of = pd.Timestamp("2025-03-31")
    tgt = days[days > as_of]
    a = actual.reindex(tgt).values
    fp = pd.concat([pd.DataFrame({"scenario": "central", "target_date": tgt, "p50": a, "p10": a - 5, "p90": a + 5}),
                    pd.DataFrame({"scenario": "model_only", "target_date": tgt, "p50": a + 10, "p10": a + 5, "p90": a + 15})])
    r = LG.score_run(fp, actual, as_of, 1, flat).set_index(["scenario", "bucket"])
    assert (r.loc["central", "mae"] < 1e-9).all() and (r.loc["central", "coverage"] == 1).all()
    assert np.allclose(r.loc["model_only", "bias"], 10) and (r.loc["model_only", "coverage"] == 0).all()
    assert abs(r.loc[("central", "1-7 days"), "mae_naive"]
               - np.abs(actual[as_of] - actual.reindex(tgt[:7])).mean()) < 1e-9
    assert r.loc[("central", "1-7 days"), "n"] == 7 and "3-10 years" not in r.loc["central"].index
    # CPI: prices 10% higher in money terms after a 10% price-level rise are the same in real terms
    cpi = pd.Series([100.0] * 12 + [110.0] * 12, index=pd.date_range("2025-01-01", periods=24, freq="MS"))
    d2 = Deflator(cpi, 0.0)
    act2 = pd.Series(100.0, index=pd.date_range("2025-01-01", "2026-06-30", freq="D"))
    act2[act2.index.year == 2026] = 110.0
    fp2 = pd.DataFrame({"scenario": "central", "target_date": act2.index[act2.index > "2025-06-30"], "p50": 100.0,
                        "p10": 90.0, "p90": 110.0})
    r2 = LG.score_run(fp2, act2, pd.Timestamp("2025-06-30"), 2, d2)
    assert (r2["mae"] < 1e-9).all(), r2
    s = LG.summary(pd.concat([r.reset_index(), r2], ignore_index=True))
    assert set(s["scenario"]) == {"central", "model_only"} and (s["n"] > 0).all()
    # hits: the central forecast 1, 7 and 30 days ahead beside the actual and the no-change forecast
    hit = LG.hits_run(fp, actual, as_of, 1, flat).set_index("h")
    assert list(hit.index) == [1, 7, 30] and np.allclose(hit["p50"], hit["actual"])
    assert hit.loc[7, "target_date"] == (as_of + pd.Timedelta(days=7)).date() and np.allclose(hit["naive"], actual[as_of])
    assert list(LG.hits_run(fp, actual, pd.Timestamp("2025-12-30"), 1, flat)["h"]) == [1]   # 7 and 30 not yet known
    print("[ok] forecast ledger: errors, bias, coverage, no-change benchmark, real terms, pooling, hits")


if __name__ == "__main__":
    main()
