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
from ukpp import registry  # noqa: E402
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


def ec_routes(req):
    _, url, params, _ = req
    assert url == entsoe.EC_URL
    if params["bzn"] == "IE(SEM)":
        raise RuntimeError("404 Client Error: Not Found")
    tz = {"FR": "Europe/Paris", "NL": "Europe/Amsterdam", "NO2": "Europe/Oslo"}.get(params["bzn"], "Europe/Paris")
    a = pd.Timestamp(params["start"], tz=tz)
    b = pd.Timestamp(params["end"], tz=tz) + pd.Timedelta(days=1)
    idx = pd.date_range(a, b, freq="h", inclusive="left")
    price = [10.0 if params["bzn"] == "FR" else 20.0] * len(idx)
    if len(price) > 30:
        price[5] = None                          # a missing hour is dropped, not counted as zero
    return {"unix_seconds": [int(t.timestamp()) for t in idx], "price": price, "unit": "EUR / MWh"}


def check_energy_charts():
    lake = lake_tmp()
    http = FakeHttp(ec_routes)
    clock = iter(range(0, 10000, 200))           # each request appears to take 200 s
    n = entsoe.fetch_energy_charts(http, lake, date(2024, 1, 1), date(2025, 6, 30), minutes=7.0,
                                   sleep=lambda s: None, clock=lambda: next(clock))
    fr = lake.read_daily(codes=["EU.POWER.DA.FR"])
    assert len(fr) == 547 and fr["value"].eq(10.0).all(), (len(fr), fr["value"].unique())
    nl = lake.read_daily(codes=["EU.POWER.DA.NL"])
    assert len(nl) == 366 and nl["obs_date"].max() == pd.Timestamp("2024-12-31"), nl["obs_date"].max()   # budget hit
    first = len(http.calls)
    entsoe.fetch_energy_charts(http, lake, date(2024, 1, 1), date(2025, 6, 30), minutes=60.0, sleep=lambda s: None)
    nl = lake.read_daily(codes=["EU.POWER.DA.NL"])
    assert nl["obs_date"].max() == pd.Timestamp("2025-06-30") and len(nl) == 547, len(nl)        # resumed
    assert http.calls[first][2]["bzn"] == "FR" and http.calls[first][2]["start"] >= "2025-06-27"   # only the last days again
    assert lake.read_daily(codes=["EU.POWER.DA.IE"]).empty                  # 404 = no data, not an error
    assert registry.get("EU.POWER.DA.FR").source == "ENERGY_CHARTS"
    print(f"[ok] Energy-Charts: hourly prices to local days, time budget stops and resumes, 404 is empty ({n} rows first run)")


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


def check_agsi_gaps():
    """0% full with 0 TWh is a reporting gap: not stored, and removed from the lake if already there."""
    js = {"data": [{"gasDayStart": "2020-12-30", "full": "0", "gasInStorage": "0", "netWithdrawal": "0"},
                   {"gasDayStart": "2020-12-31", "full": "41.2", "gasInStorage": "4.1", "netWithdrawal": "1"}]}
    df = agsi.parse(js, "GB")
    assert set(df["obs_date"].dt.strftime("%Y-%m-%d")) == {"2020-12-31"}, df
    lake = lake_tmp()
    agsi.define_all()
    rows = pd.DataFrame({"series_code": [agsi.code("GB", "full"), agsi.code("GB", "gasInStorage")] * 2,
                         "obs_date": pd.to_datetime(["2020-12-30", "2020-12-30", "2020-12-31", "2020-12-31"]),
                         "value": [0.0, 0.0, 41.2, 4.1]})
    lake.write_daily(rows)
    assert agsi.clean_gaps(lake) == 1
    assert len(lake.read_daily(codes=[agsi.code("GB", "full")])) == 1
    print("[ok] GIE AGSI+: days reported as 0% and 0 TWh are treated as gaps")


def check_fuelhh_outages():
    """FUELHH periods where every fuel reads 0 are outages: dropped, and the day is scaled from the rest."""
    from ukpp.fetchers import elexon as E
    rows = [{"settlementDate": "2026-06-01", "settlementPeriod": sp, "fuelType": f, "generation": 0 if sp in (5, 6) else v}
            for sp in range(1, 49) for f, v in (("WIND", 1000), ("NUCLEAR", 4000))]
    d = E.fuelhh_to_daily(rows).set_index("series_code")["value"]
    assert abs(d["UK.GEN.WIND"] - 24.0) < 1e-9 and abs(d["UK.GEN.NUCLEAR"] - 96.0) < 1e-9, d
    hh = E.fuelhh_to_hh(rows)
    assert len(hh["UK.GEN.NUCLEAR.HH"]) == 46 and (hh["UK.GEN.NUCLEAR.HH"]["value"] > 0).all()
    assert [E.periods_in_day(x) for x in ("2026-03-29", "2026-10-25", "2026-06-01")] == [46, 50, 48]
    print("[ok] Elexon FUELHH: all-zero periods dropped as outages; days scaled from the periods published")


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


# ---------------------------------------------------------------- news web pages
CGEP_HTML = """<nav><a href="/about-us/">About the Center on Global Energy Policy team</a></nav>
<div class="card"><span class="date">November 30, 2026</span><h3><a href="https://www.ft.com/content/043a8073">Letter: End
 the energy price cap, as it no longer protects the vulnerable</a></h3></div>
<div class="card"><span class="date">November 23, 2026</span><h3><a href="https://foreignpolicy.com/2026/11/23/x-y">Democrats
 Want to Make Life More Affordable. They Could Begin With Permitting Reform.</a></h3></div>
<footer><a href="https://twitter.com/cgep">Follow us on Twitter for updates and more</a> (c) 2026</footer>"""
WEN_HTML = """<a href="/news/dutch-grant-backs-solarduck-offshore-solar-power-776189"><img src="x.jpg"></a>
<a href="/news/dutch-grant-backs-solarduck-offshore-solar-power-776189">Dutch Grant Backs SolarDuck's Offshore Solar Power Hub</a>
<a href="/news/russia-threatens-divert-lng-cargo-from-europe-772891">Russia Threatens to Divert LNG Cargo From Europe</a>
<a href="/news/energy/europe">Europe energy news section and more</a>"""


def web_routes(req):
    _, url, params, _ = req
    if "columbia" in url and "op-eds" in url:
        return CGEP_HTML.encode()
    if url == "https://www.worldenergynews.com/news/energy/europe":
        return WEN_HTML.encode()
    if url.endswith("-776189"):
        return b'<html><head><meta property="article:published_time" content="2026-12-01T08:00:00Z"></head></html>'
    if url.endswith("-772891"):
        return b'<script type="application/ld+json">{"datePublished": "2026-11-20T10:00:00+00:00"}</script>'
    raise RuntimeError("404 Not Found")


def check_web_pages():
    def tz(x):
        return pd.Timestamp(x)
    df = news_sources.parse_listing(CGEP_HTML, news_sources.WEB_PAGES[0][0], news_sources.WEB_PAGES[0][2], "near")
    got = dict(zip(df["url"], df["pub_date"]))
    assert got == {"https://www.ft.com/content/043a8073": tz("2026-11-30"),
                   "https://foreignpolicy.com/2026/11/23/x-y": tz("2026-11-23")}, got   # its own date, not the next one's
    after = CGEP_HTML.replace('<span class="date">November 30, 2026</span>', "").replace(
        "</a></h3></div>\n<div", '</a></h3><span>November 30, 2026</span></div>\n<div', 1)
    after = after.replace('<span class="date">November 23, 2026</span>', "").replace(
        "Reform.</a></h3></div>", "Reform.</a></h3><span>November 23, 2026</span></div>")
    df2 = news_sources.parse_listing(after, news_sources.WEB_PAGES[0][0], news_sources.WEB_PAGES[0][2], "near")
    assert dict(zip(df2["url"], df2["pub_date"])) == got, df2          # dates printed after the headline
    store = NewsStore(lake_tmp().root)
    http = FakeHttp(web_routes)
    n, status, first = news_sources.fetch_web_pages(http, store, sleep=lambda s: None)
    a = store.articles().set_index("url")
    assert n == 4 and first == date(2026, 11, 20), (n, first, status)
    assert a.loc["https://www.worldenergynews.com/news/dutch-grant-backs-solarduck-offshore-solar-power-776189",
                 "pub_date"] == tz("2026-12-01")
    assert a.loc["https://www.worldenergynews.com/news/russia-threatens-divert-lng-cargo-from-europe-772891",
                 "pub_date"] == tz("2026-11-20")
    assert set(a["origin"]) == {"web"} and status["Euronews energy"].startswith("error")    # one page down, rest fine
    calls = len(http.calls)
    n2, _, _ = news_sources.fetch_web_pages(http, store, sleep=lambda s: None)
    assert n2 == 0 and len(http.calls) - calls == len(news_sources.WEB_PAGES), "known articles are not re-fetched"
    print("[ok] news web pages: headlines and dates read, articles dated from their own page, known ones skipped")


if __name__ == "__main__":
    check_nationalgas()
    check_neso()
    check_entsoe()
    check_energy_charts()
    check_agsi()
    check_agsi_gb_join()
    check_agsi_gaps()
    check_fuelhh_outages()
    check_gdelt()
    check_web_pages()
    print("all source checks passed")
