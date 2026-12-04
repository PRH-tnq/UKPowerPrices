"""Where articles come from.

1. OilForecast archive (C:/Projects/OilForecast/data/news_raw.csv and news_categorized.csv): about 22,000
   energy and geopolitics headlines from 2010, collected by the oil project (NYT backfill, 65+ RSS feeds,
   Alpha Vantage, Finnhub). Re-imported on every run, so whatever OilForecast collects flows in too.
   Company-specific stock news (Finnhub tickers) and the sources OilForecast already blocks as noisy are left out.
2. UK power RSS feeds (below): GB energy press, government, gas and European power news.
3. NYT backfill with GB power queries (`ukpp news --backfill`), quarter by quarter from 2016, resumable
   (NYT allows 500 requests a day: about 500 are needed, so it finishes in one or two days); uses the NYT key from config.toml [api_keys] nyt or OilForecast's .env.
"""
from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import pandas as pd

from ..runlog import log
from .store import NewsStore

# --------------------------------------------------------------------------- OilForecast
NOISY_SOURCES = {
    "Crypto Briefing", "AV:Stock Traders Daily", "Financial Post", "Ibtimes.com.au", "Naturalnews.com",
    "AV:Simply Wall Street", "AV:MarketBeat", "AV:Benzinga", "AV:TipRanks", "AV:Tokenist", "AV:GuruFocus",
    "AV:Stock Titan", "AV:MT Newswires", "AV:Motley Fool", "AV:24/7 Wall St.", "AV:Insider Monkey", "SeekingAlpha",
    "Benzinga", "GlobeNewswire", "ChartMill", "Fintel", "CNA", "Times of India", "The Times of India", "AV:MSN",
    "BusinessLine", "AV:AD HOC NEWS", "MarketBeat", "AV:MarketWatch", "Stock Titan",
}


def oilforecast_dir(cfg) -> Path | None:
    p = cfg.get("news", "oilforecast_dir", default="C:/Projects/OilForecast")
    path = Path(p) if p else None
    return path if path and (path / "data").exists() else None


def import_oilforecast(cfg, store: NewsStore) -> int:
    root = oilforecast_dir(cfg)
    if root is None:
        log.info("news: OilForecast folder not found (config [news] oilforecast_dir) — skipping its archive")
        return 0
    frames = []
    for name in ("news_raw.csv", "news_categorized.csv"):
        f = root / "data" / name
        if not f.exists():
            continue
        df = pd.read_csv(f, dtype=str, encoding="utf-8", encoding_errors="replace", on_bad_lines="skip")
        desc = df.get("description", pd.Series("", index=df.index)).fillna("")
        if "summary" in df:
            desc = desc.where(desc.str.len() > 0, df["summary"].fillna(""))
        frames.append(pd.DataFrame({"pub_date": df.get("date"), "title": df.get("title"), "description": desc,
                                    "url": df.get("url"), "source": df.get("source"), "query": df.get("query"),
                                    "origin": "oilforecast"}))
    if not frames:
        return 0
    df = pd.concat(frames, ignore_index=True)
    src = df["source"].fillna("")
    keep = ~src.isin(NOISY_SOURCES) & ~src.str.startswith("Finnhub:")
    n = store.add_articles(df[keep])
    log.info("news: OilForecast archive %d rows, %d kept after removing stock and noisy sources, %d new",
             len(df), int(keep.sum()), n)
    return n


# --------------------------------------------------------------------------- RSS
UK_FEEDS = [
    ("https://www.theguardian.com/environment/energy/rss", "Guardian Energy"),
    ("https://www.theguardian.com/business/energy-industry/rss", "Guardian Energy Industry"),
    ("https://www.carbonbrief.org/feed/", "Carbon Brief"),
    ("https://www.current-news.co.uk/feed/", "Current News"),
    ("https://www.energylivenews.com/feed/", "Energy Live News"),
    ("https://www.gov.uk/government/organisations/department-for-energy-security-and-net-zero.atom", "DESNZ"),
    ("https://www.gov.uk/government/organisations/ofgem.atom", "Ofgem (gov.uk)"),
    ("https://feeds.bbci.co.uk/news/business/rss.xml", "BBC Business"),
    ("https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "BBC Science & Environment"),
    ("https://feeds.skynews.com/feeds/rss/business.xml", "Sky News Business"),
    ("https://www.offshore-energy.biz/feed/", "Offshore Energy"),
    ("https://www.lngworldnews.com/feed/", "LNG World News"),
    ("https://www.oxfordenergy.org/feed/", "Oxford Energy"),
    ("https://www.euractiv.com/sections/energy-environment/feed/", "Euractiv Energy"),
    ("https://renews.biz/feed/", "reNEWS"),
]
# Only these words make a general-news item worth labelling; energy-specific feeds are taken whole.
ENERGY_WORDS = ("energy", "power", "electric", "gas", "lng", "wind", "solar", "nuclear", "grid", "ofgem", "price cap",
                "interconnector", "carbon", "emission", "coal", "oil", "pipeline", "norway", "north sea", "heatwave",
                "cold snap", "storm", "battery", "hydrogen", "neso", "national grid", "edf", "centrica", "sse",
                "drax", "iberdrola", "scottishpower", "octopus", "sanction", "russia", "ukraine", "middle east")
GENERAL_FEEDS = {"BBC Business", "BBC Science & Environment", "Sky News Business"}


def _text(el, *names):
    for n in names:
        for c in el:
            if c.tag.rsplit("}", 1)[-1] == n:
                if n == "link" and not (c.text or "").strip():
                    return c.get("href") or ""
                return (c.text or "").strip()
    return ""


def parse_feed(raw: bytes, source: str) -> pd.DataFrame:
    root = ET.fromstring(raw)
    items = [e for e in root.iter() if e.tag.rsplit("}", 1)[-1] in ("item", "entry")]
    rows = []
    for it in items:
        title = _text(it, "title")
        link = _text(it, "link", "guid", "id")
        when = _text(it, "pubDate", "published", "updated", "date")
        desc = _text(it, "description", "summary", "content")
        try:
            d = parsedate_to_datetime(when) if "," in when else pd.Timestamp(when)
        except Exception:
            d = pd.NaT
        rows.append({"pub_date": d, "title": title, "url": link, "description": _strip_html(desc)[:600],
                     "source": source, "query": "rss", "origin": "rss"})
    return pd.DataFrame(rows)


def _strip_html(s: str) -> str:
    import re
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def fetch_rss(http, store: NewsStore) -> tuple[int, dict]:
    total, status = 0, {}
    for url, name in UK_FEEDS:
        try:
            df = parse_feed(http.get_once(url, as_json=False, timeout=20), name)   # one try: dead feeds are skipped fast
            if name in GENERAL_FEEDS and len(df):
                text = (df["title"] + " " + df["description"]).str.lower()
                df = df[text.apply(lambda t: any(w in t for w in ENERGY_WORDS))]
            n = store.add_articles(df)
            status[name] = f"ok, {len(df)} items, {n} new"
            total += n
        except Exception as e:
            status[name] = f"error: {type(e).__name__}: {str(e)[:80]}"
    bad = [k for k, v in status.items() if v.startswith("error")]
    log.info("news: RSS %d new articles from %d feeds%s", total, len(UK_FEEDS) - len(bad),
             f"; failed: {', '.join(bad)}" if bad else "")
    return total, status


# --------------------------------------------------------------------------- NYT backfill
NYT_URL = "https://api.nytimes.com/svc/search/v2/articlesearch.json"
NYT_QUERIES = [
    ("Britain electricity prices", "gb_power_price"),
    ("British energy bills Ofgem", "gb_bills_ofgem"),
    ("North Sea gas", "north_sea_gas"),
    ("European natural gas prices", "eu_gas_price"),
    ("Norway gas pipeline", "norway_gas"),
    ("liquefied natural gas Europe", "lng_europe"),
    ("Britain wind power", "gb_wind"),
    ("France nuclear reactors outage", "fr_nuclear"),
    ("Britain nuclear power plant", "gb_nuclear"),
    ("Europe heat wave electricity", "eu_heat_power"),
    ("Europe cold snap energy", "eu_cold_energy"),
    ("European carbon emissions trading price", "eu_carbon"),
]


def nyt_key(cfg) -> str:
    key = cfg.get("api_keys", "nyt", default="") or ""
    if not key:
        key = env_value(cfg, "NYT_API_KEY")
    return key


def env_value(cfg, name: str) -> str:
    """Read one value from OilForecast's .env (never logged)."""
    import os
    if os.environ.get(name):
        return os.environ[name]
    root = oilforecast_dir(cfg)
    if root and (root / ".env").exists():
        for line in (root / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def nyt_backfill(http, cfg, store: NewsStore, start_year: int = 2016, pages: int = 1, max_requests: int = 450) -> int:
    key = nyt_key(cfg)
    if not key:
        log.info("news: no NYT key (config [api_keys] nyt or OilForecast .env) — skipping backfill")
        return 0
    prog_path = store.dir / "nyt_progress.json"
    done = set(json.loads(prog_path.read_text()).get("done", [])) if prog_path.exists() else set()
    total, requests = 0, 0
    today = date.today()
    for query, label in NYT_QUERIES:
        for year in range(start_year, today.year + 1):
            for q in range(4):
                b = date(year, q * 3 + 1, 1)
                if b > today:
                    continue
                e = (pd.Timestamp(b) + pd.offsets.QuarterEnd(0)).date()
                for page in range(pages):
                    k = f"{label}|{year}Q{q + 1}|{page}"
                    if k in done:
                        continue
                    if requests >= max_requests:
                        prog_path.write_text(json.dumps({"done": sorted(done)}))
                        log.info("news: NYT backfill paused after %d requests (daily limit); run again tomorrow", requests)
                        return total
                    try:
                        js = http.get(NYT_URL, params={"q": query, "begin_date": b.strftime("%Y%m%d"),
                                                       "end_date": e.strftime("%Y%m%d"), "sort": "newest", "page": page,
                                                       "api-key": key}, timeout=30)
                    except Exception as ex:
                        log.warning("news: NYT %s %s page %d: %s", label, b, page, str(ex)[:120])
                        time.sleep(15)
                        continue
                    requests += 1
                    docs = (js.get("response") or {}).get("docs") or []
                    rows = [{"pub_date": d.get("pub_date", "")[:10], "title": (d.get("headline") or {}).get("main", ""),
                             "description": f"{d.get('abstract') or ''} {d.get('lead_paragraph') or ''}".strip()[:600],
                             "url": d.get("web_url", ""), "source": "NYT", "query": f"nyt_uk:{label}", "origin": "nyt_uk"}
                            for d in docs]
                    total += store.add_articles(pd.DataFrame(rows))
                    if e < today:                     # the current quarter is re-read next time
                        done.add(k)
                    time.sleep(12.5)                  # NYT allows 5 requests a minute and 500 a day
                    if len(docs) < 10:
                        for p2 in range(page + 1, pages):   # no further pages exist
                            if e < today:
                                done.add(f"{label}|{year}Q{q + 1}|{p2}")
                        break
        prog_path.write_text(json.dumps({"done": sorted(done)}))
    log.info("news: NYT backfill %d new articles from %d requests", total, requests)
    return total


# --------------------------------------------------------------------------- Guardian Open Platform
GUARDIAN_URL = "https://content.guardianapis.com/search"
GUARDIAN_QUERY = ('"electricity price" OR "electricity prices" OR "power price" OR "power prices" OR "energy prices" '
                  'OR "energy bills" OR "gas price" OR "gas prices" OR "wholesale gas" OR Ofgem OR "National Grid" OR NESO '
                  'OR "wind farm" OR "offshore wind" OR "solar farm" OR "nuclear power" OR "Sizewell" OR "Hinkley" '
                  'OR LNG OR "North Sea gas" OR "carbon price" OR "price cap" OR "interconnector"')
GUARDIAN_FROM = "2026-05-01"        # the archive import ends in May 2026; the backfill starts there


def fetch_guardian(http, cfg, store: NewsStore) -> tuple[int, object]:
    """Energy and power stories from the Guardian's Content API (free developer key, [api_keys] guardian).
    Fetches everything since the newest Guardian article already stored (or GUARDIAN_FROM on the first run), so a
    missed day or a gap is filled automatically. Returns (articles added, earliest date fetched or None)."""
    key = cfg.get("api_keys", "guardian", default="")
    if not key:
        log.info("news: no Guardian key in config.toml [api_keys] guardian - skipping (free: open-platform.theguardian.com)")
        return 0, None
    a = store.articles()
    g = a[a["origin"] == "guardian"] if len(a) else a
    since = (pd.to_datetime(g["pub_date"]).max() - pd.Timedelta(days=2)).date() if len(g) else pd.Timestamp(GUARDIAN_FROM).date()
    rows, page, pages = [], 1, 1
    while page <= pages and page <= 200:            # 50 a page; the developer key allows 500 calls a day
        js = http.get(GUARDIAN_URL, params={"q": GUARDIAN_QUERY, "from-date": since.isoformat(), "page-size": 50,
                                            "page": page, "order-by": "oldest", "show-fields": "trailText"},
                     headers={"api-key": key}, timeout=60)     # in a header, so the key never appears in a logged URL
        r = js.get("response", {})
        pages = int(r.get("pages", 0) or 0)
        for it in r.get("results", []):
            rows.append({"pub_date": it.get("webPublicationDate"), "title": it.get("webTitle"), "url": it.get("webUrl"),
                         "description": _strip_html((it.get("fields") or {}).get("trailText", ""))[:600],
                         "source": "The Guardian", "query": "guardian api", "origin": "guardian"})
        page += 1
    n = store.add_articles(pd.DataFrame(rows))
    log.info("news: Guardian %d new articles since %s (%d fetched)", n, since, len(rows))
    return n, (since if n else None)
