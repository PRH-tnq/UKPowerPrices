"""LCCC (Low Carbon Contracts Company) forecast market reference prices: a quarter-ahead GB baseload price taken
from the forward market. Open data, UK Open Government Licence v3.

    GET https://dp.lowcarboncontracts.uk/api/3/action/datastore_search?resource_id=<Forecast IMRP>&limit=5000

For each CfD quarterly obligation period LCCC forecasts the Intermittent Market Reference Price (the GB day-ahead
price) from forward prices on a stated "market price date", simulating hourly prices across scenarios and averaging
over the quarter. The time-weighted figure is therefore the market's expected average day-ahead (baseload) price for
that quarter as at the market price date: a free, official quarter-ahead forward. History from 2017.

Kept two ways:
  * data/lake/lccc/quarter_forwards.parquet: every quarter's forecast (one row per quarter and market date), for
    comparing UKPP's forecasts with the forward market after the event;
  * the third-party store as provider "LCCC quarter-ahead forwards" (the latest market price date's quarters only,
    money of the day), so it appears on the Synthesis page beside the other market and forecaster views.
In-period adjustments are skipped: the determinations are the regular quarterly forecasts.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..runlog import log

URL = "https://dp.lowcarboncontracts.uk/api/3/action/datastore_search"
RESOURCE = "0ab8dc88-2309-4ba8-9199-2377c67bc3e4"          # dataset forecast-imrp, resource "Forecast IMRP"
PROVIDER = "LCCC quarter-ahead forwards"
ATTRIBUTION = "Contains public sector information licensed under the Open Government Licence v3.0 (LCCC)."


def table_path(lake) -> Path:
    return Path(lake.root) / "lccc" / "quarter_forwards.parquet"


def parse(js) -> pd.DataFrame:
    """datastore_search JSON -> quarter, period_end, market_date, price (GBP/MWh), weighted (gen-weighted)."""
    recs = (js or {}).get("result", {}).get("records", []) if isinstance(js, dict) else []
    d = pd.DataFrame(recs)
    cols = ["quarter", "period_end", "market_date", "price", "gen_weighted"]
    if d.empty or "Forecast_Time_Weighted_IMRP_GBP_Per_MWh" not in d:
        return pd.DataFrame(columns=cols)
    d = d[d["Quarterly_Obligation_Period"].astype(str).str.lower().str.startswith("determination")]
    md = d["Market_Price_Date"].where(d["Market_Price_Date"].notna(), d.get("Market_Price_date"))
    out = pd.DataFrame({
        "quarter": pd.to_datetime(d["Period_Start"], errors="coerce"),
        "period_end": pd.to_datetime(d["Period_End"], errors="coerce"),
        "market_date": pd.to_datetime(md, errors="coerce"),
        "price": pd.to_numeric(d["Forecast_Time_Weighted_IMRP_GBP_Per_MWh"], errors="coerce"),
        "gen_weighted": pd.to_numeric(d.get("Forecast_Generation_Weighted_IMRP_GBP_Per_MWh"), errors="coerce"),
    }).dropna(subset=["quarter", "market_date", "price"])
    out = out[out["price"] > 0]
    out["quarter"] = out["quarter"].dt.to_period("Q").dt.to_timestamp()
    return (out.sort_values(["quarter", "market_date"]).drop_duplicates(["quarter", "market_date"], keep="last")
            .reset_index(drop=True))


def to_store_rows(t: pd.DataFrame) -> pd.DataFrame:
    """One store edition per market price date: the quarters forecast on that date (scenario 'forward', nominal)."""
    from ..outlook.third_party import COLUMNS
    if t.empty:
        return pd.DataFrame(columns=COLUMNS)
    return pd.DataFrame({
        "provider": PROVIDER, "vintage": t["market_date"].dt.date, "scenario": "forward",
        "period_start": t["quarter"].dt.date, "granularity": "Q", "value": t["price"].round(4),
        "basis": "nominal", "source_file": f"{URL}?resource_id={RESOURCE}", "file_hash": "",
    })[COLUMNS]


def fetch(http, lake) -> int:
    from ..outlook.third_party import Store
    js = http.get(URL, params={"resource_id": RESOURCE, "limit": 5000}, timeout=90)
    t = parse(js)
    if t.empty:
        log.warning("LCCC: no quarter-ahead forecasts in the response")
        return 0
    p = table_path(lake)
    p.parent.mkdir(parents=True, exist_ok=True)
    t.to_parquet(p, index=False)
    Store(lake.root).replace_providers(to_store_rows(t[t["market_date"] == t["market_date"].max()]))
    last = t.sort_values(["quarter", "market_date"]).iloc[-1]
    log.info("LCCC: %d quarter-ahead forecasts %s..%s; latest %s at GBP %.2f/MWh (forward prices of %s)", len(t),
             t["quarter"].min().date(), t["quarter"].max().date(), pd.Period(last["quarter"], "Q"), last["price"],
             last["market_date"].date())
    return len(t)


def read(lake) -> pd.DataFrame:
    p = table_path(lake)
    return pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=["quarter", "period_end", "market_date", "price",
                                                                       "gen_weighted"])


def probe(http):
    t = parse(http.get(URL, params={"resource_id": RESOURCE, "limit": 5000}, timeout=60))
    if t.empty:
        return "empty", "no quarter-ahead forecasts"
    last = t.sort_values(["quarter", "market_date"]).iloc[-1]
    return "ok", (f"{len(t)} quarters; latest {pd.Period(last['quarter'], 'Q')} = GBP {last['price']:.2f}/MWh "
                  f"(forward prices of {last['market_date']:%d-%m-%Y})")
