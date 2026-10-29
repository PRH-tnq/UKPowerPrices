"""Daily/monthly benchmark prices from FRED (no API key needed).

FRED republishes EIA spot prices (Brent since 1987, WTI 1986, Henry Hub 1997),
Fed exchange rates and IMF monthly commodity benchmarks.
"""
from __future__ import annotations

import io
from datetime import timedelta

import pandas as pd

from .. import registry
from ..runlog import log

FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"

# series code -> FRED id
MAP = {
    "OIL.BRENT": "DCOILBRENTEU",
    "OIL.WTI": "DCOILWTICO",
    "GAS.HENRYHUB": "DHHNGSP",
    "FX.GBPUSD": "DEXUSUK",
    "FX.USDEUR": "DEXUSEU",
    "GAS.EUROPE.IMF": "PNGASEUUSDM",
    "GAS.JAPAN_LNG.IMF": "PNGASJPUSDM",
    "COAL.AUSTRALIA.IMF": "PCOALAUUSDM",
}


def parse_fred_csv(raw: bytes, code: str) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(raw))
    date_col = df.columns[0]           # "observation_date" (new) or "DATE" (old)
    val_col = df.columns[1]
    out = pd.DataFrame({
        "obs_date": pd.to_datetime(df[date_col], errors="coerce"),
        "value": pd.to_numeric(df[val_col], errors="coerce"),   # FRED marks gaps with "."
    }).dropna()
    out["series_code"] = code
    return out


def fetch(http, lake, start) -> int:
    total = 0
    for code, fred_id in MAP.items():
        last = lake.last_date(code)
        since = max(start, last - timedelta(days=10)) if last else start   # re-pull recent: revisions
        raw = http.get(FRED_CSV, params={"id": fred_id, "cosd": since.isoformat()}, as_json=False)
        df = parse_fred_csv(raw, code)
        n = lake.write_daily(df)
        log.info("FRED %-20s %-12s %6d rows (%s -> %s)", code, fred_id, n,
                 df["obs_date"].min().date() if n else "-", df["obs_date"].max().date() if n else "-")
        total += n
    return total
