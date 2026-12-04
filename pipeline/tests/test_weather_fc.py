"""Weather forecasts in the short-term model (forecast/short.py weather_fc): no look-ahead, real gain when the price
depends on the target day's wind, and archived forecasts preferred over the noisy proxy.

    python tests/test_weather_fc.py
"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
warnings.simplefilter("ignore")

from ukpp.forecast import short as S  # noqa: E402


def world(n=2200, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=n, freq="D")
    wind = pd.Series(np.clip(0.4 + 0.25 * rng.standard_normal(n), 0, 1), index=idx)
    price = 120 - 60 * wind + 5 * rng.standard_normal(n)
    panel = pd.DataFrame({S.TARGET: price, "UK.WX.WINDPOWER": wind})
    rows = []
    for k in range(1, 8):                 # archived forecasts for the last 700 days, error growing with lead
        t = idx[-700:]
        rows.append(pd.DataFrame({"lead": k, "target": t, "series_code": "UK.WX.WINDPOWER",
                                  "value": wind[t].values + rng.normal(0, 0.03 * k, len(t))}))
    leads = pd.concat(rows, ignore_index=True)
    t0 = idx[-1]
    issued = pd.DataFrame({"issued": t0 + pd.Timedelta(days=1), "target": [t0 + pd.Timedelta(days=k) for k in range(1, 8)],
                           "series_code": "UK.WX.WINDPOWER", "value": 0.9})
    return panel, leads, issued


def main():
    panel, leads, issued = world()
    hist, live, info = S.weather_fc(panel, leads, issued, horizons=[1, 3, 7, 14])
    assert set(hist) == {1, 3, 7} and info["used"], info                  # none beyond 7 days
    assert info["fc_windpower_lead3"]["archived_days"] == 700
    # before the archive: proxy = actual target-day wind + noise of the archived error size (never exact)
    h3 = hist[3]["fc_windpower"]
    early = h3.iloc[:1000] - panel["UK.WX.WINDPOWER"].shift(-3).iloc[:1000]
    assert 0.05 < early.std() < 0.15, early.std()
    assert abs(live[3]["fc_windpower"] - 0.9) < 1e-12
    oos0, _ = S.walk_forward(panel, horizons=[3])
    oos1, _ = S.walk_forward(panel, horizons=[3], wx=hist)
    s0, s1 = S.skill_table(oos0).loc[3, "skill"], S.skill_table(oos1).loc[3, "skill"]
    assert s1 > s0 + 0.2, (s0, s1)
    # the live forecast follows the issued wind forecast (0.9 = very windy -> much lower price)
    now = S.forecast_now(panel, oos1, horizons=[3], wx=hist, wx_live=live)
    base = float(panel[S.TARGET].iloc[-1])
    assert now["p50"].iloc[0] < min(base, 120 - 60 * 0.6), now
    print(f"[ok] weather forecasts: skill at 3 days {s0:+.2f} -> {s1:+.2f}; proxy noisy before the archive; live issue used")


if __name__ == "__main__":
    main()
