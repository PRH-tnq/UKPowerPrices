"""UK consumer prices index (CPI, 2015=100) from the ONS time-series API (free, no key).

    https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23/data   (JSON)

Stored monthly as UK.CPI.D7BT (first of the month). The outlook module uses it to put forecasts quoted in
different years' money (Aurora: real 2024; Cornwall Insight: real 2024-25; Bloomberg: nominal) on one basis.
"""
from __future__ import annotations

import pandas as pd

from ..runlog import log

URL = "https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7bt/mm23/data"
CODE = "UK.CPI.D7BT"
MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def parse(js: dict) -> pd.Series:
    """ONS 'months' entries look like {"date": "2024 FEB", "value": "132.3", ...}."""
    out = {}
    for r in js.get("months", []):
        parts = str(r.get("date", "")).split()
        if len(parts) != 2 or parts[1][:3].upper() not in MONTHS:
            continue
        try:
            out[pd.Timestamp(int(parts[0]), MONTHS[parts[1][:3].upper()], 1)] = float(r["value"])
        except (TypeError, ValueError, KeyError):
            continue
    return pd.Series(out, dtype=float).sort_index()


def fetch(http, lake) -> int:
    s = parse(http.get(URL, timeout=60))
    if s.empty:
        raise ValueError("ONS CPI: no monthly values in the response")
    n = lake.write_daily(pd.DataFrame({"series_code": CODE, "obs_date": s.index, "value": s.values}))
    log.info("ONS CPI: %d months to %s (latest %.1f)", n, s.index.max().date(), s.iloc[-1])
    return n


def probe(http):
    s = parse(http.get(URL, timeout=60))
    return ("ok", f"CPI {s.index.max():%b %Y} = {s.iloc[-1]}") if len(s) else ("empty", "no months")
