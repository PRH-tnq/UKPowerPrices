"""EIA Open Data API v2 — daily oil and gas benchmarks (free key: config api_keys.eia).

Primary source for Brent, WTI and Henry Hub daily spot prices (the same EIA series FRED
republishes), plus refined-product spots. Register at https://www.eia.gov/opendata/register.php
Discover more routes with:  https://api.eia.gov/v2/<route>?api_key=KEY
"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd

from .. import registry
from ..runlog import log

BASE = "https://api.eia.gov/v2"

# code -> (route, series facet)
BENCHMARKS = {
    "OIL.BRENT": ("petroleum/pri/spt", "RBRTE"),       # Europe Brent spot FOB, USD/bbl, from 1987
    "OIL.WTI": ("petroleum/pri/spt", "RWTC"),          # Cushing WTI spot, USD/bbl, from 1986
    "GAS.HENRYHUB": ("natural-gas/pri/fut", "RNGWHHD"),  # Henry Hub spot, USD/MMBtu, from 1997
}

# code -> (route, series facet, name, unit)
PRODUCTS = {
    "OIL.PRODUCT.ULSD_NYH": ("petroleum/pri/spt", "EER_EPD2DXL0_PF4_Y35NY_DPG", "NY Harbor ULSD spot", "USD/gal"),
    "OIL.PRODUCT.GASOLINE_NYH": ("petroleum/pri/spt", "EER_EPMRU_PF4_Y35NY_DPG", "NY Harbor conventional gasoline spot", "USD/gal"),
    "OIL.PRODUCT.JET_USGC": ("petroleum/pri/spt", "EER_EPJK_PF4_RGC_DPG", "US Gulf Coast jet fuel spot", "USD/gal"),
}


def _paged(http, route, params, key):
    out, offset = [], 0
    while True:
        p = dict(params, api_key=key, offset=offset, length=5000)
        js = http.get(f"{BASE}/{route}/data/", params=p)
        resp = js.get("response", {}) if isinstance(js, dict) else {}
        data = resp.get("data", [])
        out.extend(data)
        total = int(resp.get("total", 0) or 0)
        offset += len(data)
        if not data or offset >= total:
            return out


def series_frame(rows: list[dict], code: str) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    df = pd.DataFrame(rows)
    out = pd.DataFrame({"series_code": code,
                        "obs_date": pd.to_datetime(df["period"], errors="coerce"),
                        "value": pd.to_numeric(df["value"], errors="coerce")})   # "NA" -> NaN
    return out.dropna(subset=["obs_date", "value"])


def _fetch(http, lake, key, items, start) -> int:
    total = 0
    for code, (route, facet) in items:
        last = lake.last_date(code)
        since = max(start, last - timedelta(days=10)) if last else start   # re-pull recent: revisions
        rows = _paged(http, route, {"frequency": "daily", "data[0]": "value", "facets[series][]": facet,
                                    "start": since.isoformat(), "sort[0][column]": "period",
                                    "sort[0][direction]": "asc"}, key)
        df = series_frame(rows, code)
        n = lake.write_daily(df)
        log.info("EIA %-26s %-28s %6d rows (%s -> %s)", code, facet, n,
                 df["obs_date"].min().date() if n else "-", df["obs_date"].max().date() if n else "-")
        total += n
    return total


def fetch_benchmarks(http, lake, key: str, start) -> int:
    """Brent, WTI, Henry Hub. Returns -1 when no key is configured (caller falls back to FRED)."""
    if not key:
        return -1
    return _fetch(http, lake, key, BENCHMARKS.items(), start)


def fetch_spot(http, lake, key: str, start) -> int:
    if not key:
        log.info("EIA: no api key configured — skipping refined-product spots")
        return 0
    for code, (route, facet, name, unit) in PRODUCTS.items():
        registry.define_series(code, name, "oil_price", unit, "EIA", region_code="USA", fill_method="ffill_limited")
    return _fetch(http, lake, key, [(c, (r, f)) for c, (r, f, _, _) in PRODUCTS.items()], start)


def probe(http, key: str):
    if not key:
        return "error", "no api key in config.toml [api_keys] eia (register free at eia.gov/opendata/register.php)"
    from datetime import date
    rows = _paged(http, "petroleum/pri/spt", {"frequency": "daily", "data[0]": "value", "facets[series][]": "RBRTE",
                                              "start": (date.today() - timedelta(days=20)).isoformat(),
                                              "sort[0][column]": "period", "sort[0][direction]": "asc"}, key)
    df = series_frame(rows, "OIL.BRENT")
    if df.empty:
        return "empty", "no Brent rows returned for the last 20 days"
    return "ok", f"Brent last {df['obs_date'].max().date()} = {df['value'].iloc[-1]}"
