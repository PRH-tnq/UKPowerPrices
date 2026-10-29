"""EIA Open Data API v2 — optional, needs a free key (config api_keys.eia).

FRED already mirrors the core EIA daily spot prices without a key, so this
module adds what FRED lacks: refined-product spots and international annual
proved reserves / production by country (used for the reserves series).
Discover more routes with:  https://api.eia.gov/v2/<route>?api_key=KEY
"""
from __future__ import annotations

import pandas as pd

from .. import registry
from ..runlog import log

BASE = "https://api.eia.gov/v2"

# code -> (route, series facet, name, unit)
SPOT = {
    "OIL.PRODUCT.ULSD_NYH": ("petroleum/pri/spt", "EER_EPD2DXL0_PF4_Y35NY_DPG", "NY Harbor ULSD spot", "USD/gal"),
    "OIL.PRODUCT.GASOLINE_NYH": ("petroleum/pri/spt", "EER_EPMRU_PF4_Y35NY_DPG", "NY Harbor conventional gasoline spot", "USD/gal"),
    "OIL.PRODUCT.JET_USGC": ("petroleum/pri/spt", "EER_EPJK_PF4_RGC_DPG", "US Gulf Coast jet fuel spot", "USD/gal"),
}


def _paged(http, route, params, key):
    out, offset = [], 0
    while True:
        p = dict(params, api_key=key, offset=offset, length=5000)
        js = http.get(f"{BASE}/{route}/data/", params=p)
        data = js.get("response", {}).get("data", [])
        out.extend(data)
        total = int(js.get("response", {}).get("total", 0) or 0)
        offset += len(data)
        if not data or offset >= total:
            return out


def fetch_spot(http, lake, key: str, start) -> int:
    if not key:
        log.info("EIA: no api key configured — skipping (FRED covers Brent/WTI/Henry Hub)")
        return 0
    total = 0
    for code, (route, facet, name, unit) in SPOT.items():
        registry.define_series(code, name, "oil_price", unit, "EIA", region_code="USA", fill_method="ffill_limited")
        rows = _paged(http, route, {"frequency": "daily", "data[0]": "value", "facets[series][]": facet,
                                    "start": start.isoformat(), "sort[0][column]": "period",
                                    "sort[0][direction]": "asc"}, key)
        if not rows:
            continue
        df = pd.DataFrame(rows)
        df = pd.DataFrame({"series_code": code, "obs_date": pd.to_datetime(df["period"]),
                           "value": pd.to_numeric(df["value"], errors="coerce")})
        total += lake.write_daily(df)
    return total
