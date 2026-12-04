"""Offline checks for the National Gas, NESO, ENTSO-E and GIE AGSI+ fetchers.

    python tests/test_sources.py

Each fetcher runs against a fake HTTP client that answers in the documented response shapes, including the
awkward cases: revised values, mixed date styles, omitted repeated prices, 15-minute periods, a "no data"
acknowledgement, paging. Live checks are `python -m ukpp probe` on your PC.
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ukpp.fetchers import agsi, entsoe, nationalgas, neso  # noqa: E402
from ukpp.lake import Lake  # noqa: E402
from ukpp.news import sources as news_sources  # noqa: E402
from ukpp.news.store import NewsStore  # noqa: E402


class FakeHttp:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, as_json=True, timeout=60, cache=False, headers=None):
        self.calls.append(("GET", url, params, headers))
        out = self.routes(("GET", url, params or {}, headers or {}))
        return out

    def post_json(self, url, body, timeout=120, headers=None):
        self.calls.append(("POST", url, body, headers))
        return self.routes(("POST", url, body, headers or {}))


def lake_tmp():
    return Lake(Path(tempfile.mkdtemp()) / "lake")


# ---------------------------------------------------------------- National Gas
CATALOGUE = [
    {"name": "SAP, Actual Day", "publicationId": "PUBOB_SAP", "unitOfMeasure": "p/kWh", "status": "Active"},
    {"name": "SAP, 7-Day Rolling Average", "publicationId": "PUBOB_SAP7", "unitOfMeasure": "p/kWh", "status": "Active"},
    {"name": "Allocations, Energy, NTS Powerstations Total D+2", "publicationId": "PUBOB1286", "unitOfMeasure": "kWh"},
    {"name": "Allocations, Energy, NTS Powerstations Total,M+30", "publicationId": "PUBOB1298", "unitOfMeasure": "kWh"},
    {"name": "Allocations, Energy, LNG Importation Total, D+2", "publicationId": "PUBOB518", "unitOfMeasure": "kWh"},
]


def ng_routes(req):
    method, url, body, _ = req
    if url.endswith("/catalogue"):     # the live nesting: data -> subCategory -> catalogueEntries
        return {"catalogueVersion": "API Data Item List v2.3.7", "meta": {},
                "data": [{"name": "Balancing", "subCategory": [{"name": "Prices", "catalogueEntries": CATALOGUE[:2]}]},
                         {"name": "Flows", "subCategory": [{"name": "Allocations", "catalogueEntries": CATALOGUE[2:]}]}]}
    assert method == "POST" and url.endswith("/publications/gasday"), url
    pid = body["publicationIds"][0]
    d0 = date.fromisoformat(body["fromDate"])
    pubs = []
    for i in range(3):
        day = pd.Timestamp(d0) + pd.Timedelta(days=i)
        v = {"PUBOB_SAP": 7.5 + i, "PUBOB1286": 900000000, "PUBOB518": 300000000}[pid]   # whole kWh, as live
        pubs.append({"applicableAt": f"{day.date()}T06:00:00+00:00", "applicableFor": f"{day.date()}", "value": str(v),
                     "generatedTimeStamp": f"{day.date()}T07:00:00+00:00", "qualityIndicator": "", "substituted": "N"})
    # a later revision of day 0 must win
    pubs.append({"applicableFor": f"{d0}", "value": str(99.0 if pid == "PUBOB_SAP" else 950000000),
                 "generatedTimeStamp": f"{d0}T23:00:00+00:00"})
    return [{"publicationId": pid, "publicationName": "x", "publications": pubs}]


def check_nationalgas():
    cat = nationalgas.entries(ng_routes(("GET", "x/catalogue", {}, {})))
    assert len(cat) == len(CATALOGUE), cat
    m = nationalgas.match(cat)
    assert m["UK.GAS.SAP"]["id"] == "PUBOB_SAP", m["UK.GAS.SAP"]           # not the 7-day average
    assert m["UK.GAS.BURN.POWER"]["id"] == "PUBOB1286"                     # D+2, not M+30
    lake = lake_tmp()
    cfg = SimpleNamespace(cache_dir=Path(tempfile.mkdtemp()))
    n = nationalgas.fetch(FakeHttp(ng_routes), lake, cfg, date(2026, 11, 1), date(2026, 11, 3))
    df = lake.read_daily(codes=["UK.GAS.SAP", "UK.GAS.BURN.POWER", "UK.GAS.SUPPLY.LNG"])
    w = df.pivot_table(index="obs_date", columns="series_code", values="value")
    assert abs(w.loc["2026-11-01", "UK.GAS.SAP"] - 99.0 * 29.3071) < 1e-6, "revision must win, p/kWh -> p/therm"
    assert abs(w.loc["2026-11-02", "UK.GAS.SAP"] - 8.5 * 29.3071) < 1e-6
    assert w.loc["2026-11-02", "UK.GAS.BURN.POWER"] == 900.0, "kWh -> GWh"
    print(f"[ok] National Gas: {n} rows, SAP {w.loc['2026-11-02', 'UK.GAS.SAP']:.1f} p/therm, gas burn 900 GWh/d")


# ---------------------------------------------------------------- NESO
CSV_2001 = """SETTLEMENT_DATE,SETTLEMENT_PERIOD,ND,TSD,EMBEDDED_WIND_GENERATION,IFA_FLOW,MOYLE_FLOW
01-JAN-2001,1,30000,32000,0,1000,-200
01-JAN-2001,2,32000,34000,0,2000,-400
02-JAN-2001,1,40000,42000,0,-500,0
"""
CSV_2026 = """SETTLEMENT_DATE,SETTLEMENT_PERIOD,ND,TSD,EMBEDDED_SOLAR_GENERATION,EMBEDDED_SOLAR_CAPACITY,VIKING_FLOW,GREENLINK_FLOW
2026-11-30,1,25000,27000,0,21000,1400,-300
2026-11-30,2,27000,29000,100,21000,1400,-500
"""


def neso_routes(req):
    _, url, params, _ = req
    if "package_show" in url:
        return {"success": True, "result": {"resources": [
            {"name": "Historic Demand Data 2001", "url": "https://x/demanddata_2001.csv"},
            {"name": "Historic Demand Data 2026", "url": "https://x/demanddataupdate_2026.csv"},
            {"name": "Data description", "url": "https://x/readme.docx"}]}}
    return (CSV_2001 if "2001" in url else CSV_2026).encode()


def check_neso():
    lake = lake_tmp()
    n = neso.fetch(FakeHttp(neso_routes), lake, date(2001, 1, 1))
    d = lake.read_daily(categories=["demand", "interconnector", "generation", "capacity_gb"])
    w = d.pivot_table(index="obs_date", columns="series_code", values="value")
    assert w.loc["2001-01-01", "UK.NESO.DEMAND.ND"] == 31000.0
    assert w.loc["2001-01-01", "UK.NESO.IC.IFA"] == 1500.0 and w.loc["2001-01-01", "UK.NESO.IC.MOYLE"] == -300.0
    assert w.loc["2026-11-30", "UK.NESO.IC.VIKING"] == 1400.0 and w.loc["2026-11-30", "UK.NESO.EMBEDDED.SOLAR"] == 50.0
    print(f"[ok] NESO: {n} rows; 2001 and 2026 date styles; net interconnector flows signed (import +)")


# ---------------------------------------------------------------- ENTSO-E
def _doc(periods):
    ns = "urn:iec62325.351:tc57wg16:451-3:publicationdocument:7:3"
    body = "".join(f"""<TimeSeries><Period><timeInterval><start>{s}</start><end>{e}</end></timeInterval>
        <resolution>{res}</resolution>{''.join(f'<Point><position>{p}</position><price.amount>{v}</price.amount></Point>' for p, v in pts)}
        </Period></TimeSeries>""" for s, e, res, pts in periods)
    return f'<?xml version="1.0"?><Publication_MarketDocument xmlns="{ns}">{body}</Publication_MarketDocument>'.encode()


def check_entsoe():
    # winter day in Paris = 23:00 UTC to 23:00 UTC; hourly, with positions 3-24 omitted (all equal to position 2)
    hourly = _doc([("2025-01-14T23:00Z", "2025-01-15T23:00Z", "PT60M", [(1, 100.0), (2, 50.0)])])
    s = entsoe.daily_mean(entsoe.parse_xml(hourly), "Europe/Paris")
    expect = (100 + 23 * 50) / 24
    assert abs(s.loc["2025-01-15"] - expect) < 1e-9, s
    # 15-minute day (after Oct 2025): 96 points
    q = _doc([("2025-11-14T23:00Z", "2025-11-15T23:00Z", "PT15M", [(i, float(i)) for i in range(1, 97)])])
    s2 = entsoe.daily_mean(entsoe.parse_xml(q), "Europe/Paris")
    assert abs(s2.loc["2025-11-15"] - 48.5) < 1e-9, s2
    ack = b'<?xml version="1.0"?><Acknowledgement_MarketDocument xmlns="x"><Reason><code>999</code><text>No matching data found for Data item</text></Reason></Acknowledgement_MarketDocument>'
    assert entsoe.parse_xml(ack).empty
    print("[ok] ENTSO-E: omitted repeated points, 15-minute periods and local delivery days handled; 'no data' is empty")


# ---------------------------------------------------------------- AGSI+
def agsi_routes(req):
    _, url, params, headers = req
    assert headers.get("x-key") == "KEY"
    page = params["page"]
    day = 1 + (page - 1) * 2
    data = [{"gasDayStart": f"2026-11-{day + i:02d}", "full": str(80 + day + i), "gasInStorage": "900.5",
             "netWithdrawal": "-", "injection": "10", "withdrawal": "5"} for i in range(2)]
    return {"last_page": 2, "total": 2, "data": data}


def check_agsi():
    lake = lake_tmp()
    http = FakeHttp(agsi_routes)
    n = agsi.fetch(http, lake, "KEY", date(2026, 11, 1), date(2026, 11, 4))
    d = lake.read_daily(codes=[agsi.code("EU", "full")])
    assert len(d) == 4 and d["value"].max() == 84.0, d
    gb = [c[2]["country"] for c in http.calls if c[2].get("country", "").lower() == "gb" or c[2].get("country") == "GB*"]
    assert gb and set(gb) == {"GB*"}, gb          # after Brexit the UK is only listed as GB*
    assert len(lake.read_daily(codes=[agsi.code("GB", "full")])) == 4
    print(f"[ok] GIE AGSI+: paging and blank values handled ({n} rows over 4 areas)")


def agsi_gb_routes(req):
    _, url, params, _ = req
    if params.get("country") not in ("gb", "GB*"):
        return {"last_page": 1, "data": []}
    assert params["page"] == 1
    if params["country"] == "gb":           # pre-Brexit listing ends 2020-12-30
        assert params["to"] <= "2020-12-30", params
        days = pd.date_range(params["from"], "2020-12-30")
    else:
        assert params["from"] >= "2020-12-31", params
        days = pd.date_range(params["from"], params["to"])
    return {"last_page": 1, "data": [{"gasDayStart": d.strftime("%Y-%m-%d"), "full": "70", "gasInStorage": "10",
                                      "netWithdrawal": "1"} for d in days]}


def check_agsi_gb_join():
    """GB before Brexit (country=gb) and after (country=GB*) are joined into one series without a gap."""
    lake = lake_tmp()
    http = FakeHttp(agsi_gb_routes)
    agsi.fetch(http, lake, "KEY", date(2020, 12, 25), date(2021, 1, 5))
    d = lake.read_daily(codes=[agsi.code("GB", "full")]).sort_values("obs_date")
    assert len(d) == 12 and d["obs_date"].diff().dt.days.dropna().eq(1).all(), d
    print("[ok] GIE AGSI+: GB (pre-Brexit) and GB* (post-Brexit) joined into one GB series")


# ---------------------------------------------------------------- GDELT
def gdelt_routes(req):
    _, url, params, _ = req
    assert url == news_sources.GDELT_URL and params["mode"] == "artlist" and "domain:" in params["query"]
    a = pd.Timestamp(params["startdatetime"])
    b = pd.Timestamp(params["enddatetime"])
    if a == pd.Timestamp("2026-06-08") and "telegraph" in params["query"]:
        return b"Please limit requests to one every 5 seconds"            # GDELT's errors are plain text
    # a busy first week for group 0: 60 a day, so the whole week (420) is over the cap of 250
    busy = a < pd.Timestamp("2026-06-08") and "telegraph" in params["query"]
    n = min(250, int(60 * (b - a) / pd.Timedelta(days=1))) if busy else 3
    arts = []
    for i in range(n):
        t = a + (b - a) * (i + 0.5) / n
        arts.append({"url": f"https://www.telegraph.co.uk/{a:%Y%m%d%H}/{i}" if "telegraph" in params["query"]
                     else f"https://www.reuters.com/{a:%Y%m%d%H}/{i}",
                     "title": f"UK energy bills story {i} {a:%Y%m%d%H}" if i % 3 else f"Football result {i}",
                     "seendate": t.strftime("%Y%m%dT%H%M%SZ"),
                     "domain": "telegraph.co.uk" if "telegraph" in params["query"] else "reuters.com"})
    arts.append({"url": "https://telegraph.co.uk.fake.example/x", "title": "Energy prices lookalike domain",
                 "seendate": a.strftime("%Y%m%dT%H%M%SZ"), "domain": "telegraph.co.uk.fake.example"})
    return json.dumps({"articles": arts}).encode()


def check_gdelt():
    store = NewsStore(lake_tmp().root)
    http = FakeHttp(gdelt_routes)
    n, first = news_sources.fetch_gdelt(http, store, start="2026-06-01", end=date(2026, 6, 17), sleep=lambda s: None)
    a = store.articles()
    assert n == len(a) and n > 0 and first == date(2026, 6, 1), (n, first)
    assert set(a["source"]) == {"The Telegraph", "Reuters"} and a["origin"].eq("gdelt").all()
    assert not a["title"].str.contains("Football").any(), "non-energy headlines are dropped"
    assert not a["url"].str.contains("fake").any(), "only the listed outlets are kept"
    busy = a[(a["source"] == "The Telegraph") & (a["pub_date"] < "2026-06-08")]
    assert len(busy) > 250, "a window at GDELT's 250 cap must be split, not truncated"
    done = json.loads((store.dir / "gdelt_progress.json").read_text())["done"]
    assert "telegraph.co.uk|2026-06-01" in done and "telegraph.co.uk|2026-06-08" not in done, done     # the failed week is retried
    assert not any(k.endswith("2026-06-15") for k in done), "the current week is read again next run"
    calls = len(http.calls)
    news_sources.fetch_gdelt(http, store, start="2026-06-01", end=date(2026, 6, 17), sleep=lambda s: None)
    assert len(http.calls) - calls == 1 + len(news_sources.GDELT_OUTLETS), "finished weeks are not fetched again"
    assert all(len(news_sources.gdelt_query(g)) <= news_sources.GDELT_MAX_QUERY for g in news_sources.GDELT_OUTLETS)
    # a time budget: with the clock already past the deadline nothing is fetched and the progress is kept
    store2 = NewsStore(lake_tmp().root)
    http2 = FakeHttp(gdelt_routes)
    n2, _ = news_sources.fetch_gdelt(http2, store2, start="2026-06-01", end=date(2026, 6, 17), sleep=lambda s: None,
                                     minutes=0)
    assert n2 == 0 and not http2.calls
    # the current week comes first
    t = iter(range(0, 10 ** 6, 100))
    news_sources.fetch_gdelt(http2, store2, start="2026-06-01", end=date(2026, 6, 17), sleep=lambda s: None,
                             minutes=0.5 / 60 * 100 * 6, clock=lambda: next(t))
    assert http2.calls and http2.calls[0][2]["startdatetime"].startswith("20260615"), http2.calls[0][2]
    print(f"[ok] GDELT: {n} headlines, 250-cap windows split, plain-text errors retried, finished weeks skipped")


if __name__ == "__main__":
    check_nationalgas()
    check_neso()
    check_entsoe()
    check_agsi()
    check_agsi_gb_join()
    check_gdelt()
    print("all source checks passed")
