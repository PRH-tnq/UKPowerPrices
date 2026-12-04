"""Where articles come from.

1. OilForecast archive (C:/Projects/OilForecast/data/news_raw.csv and news_categorized.csv): about 22,000
   energy and geopolitics headlines from 2010, collected by the oil project (NYT backfill, 65+ RSS feeds,
   Alpha Vantage, Finnhub). Re-imported on every run, so whatever OilForecast collects flows in too.
   Company-specific stock news (Finnhub tickers) and the sources OilForecast already blocks as noisy are left out.
2. UK power RSS feeds (below): GB energy press, government, gas and European power news.
3. NYT backfill with GB power queries (`ukpp news --backfill`), quarter by quarter from 2016, resumable
   (NYT allows 500 requests a day: about 500 are needed, so it finishes in one or two days); uses the NYT key from config.toml [api_keys] nyt or OilForecast's .env.
   `--backfill-from YEAR` starts it later (e.g. 2026 to fill only the recent gap).
4. Guardian Open Platform (free key): energy stories since May 2026, where the archive import ends.
5. GDELT DOC 2.0 (free, no key): headlines from a fixed, politically mixed set of UK and international outlets
   (Telegraph, Times, FT, Reuters, Bloomberg, City AM, Daily Mail, Independent, BBC, Sky), so no single
   outlet's framing carries the news features. Resumable week by week from GDELT_FROM; headlines only.
   One short query per outlet, because GDELT rejects long ones and OR-ed domains returned nothing.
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
    ("https://www.cityam.com/feed/", "City AM"),
]
# Only these words make a general-news item worth labelling; energy-specific feeds are taken whole.
ENERGY_WORDS = ("energy", "power", "electric", "gas", "lng", "wind", "solar", "nuclear", "grid", "ofgem", "price cap",
                "interconnector", "carbon", "emission", "coal", "oil", "pipeline", "norway", "north sea", "heatwave",
                "cold snap", "storm", "battery", "hydrogen", "neso", "national grid", "edf", "centrica", "sse",
                "drax", "iberdrola", "scottishpower", "octopus", "sanction", "russia", "ukraine", "middle east")
GENERAL_FEEDS = {"BBC Business", "BBC Science & Environment", "Sky News Business", "City AM"}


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


# --------------------------------------------------------------------------- GDELT DOC 2.0
GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_FROM = "2026-05-01"           # where the archive import ends; earlier years are covered by it
GDELT_MAX = 250                     # GDELT returns at most 250 articles per query: busier windows are split
GDELT_PAUSE = 10.0                  # GDELT asks for one request every 5 seconds; it throttles at that pace
# one outlet per query: GDELT rejects long queries ("too short or too long"), and OR-ed domain: filters returned
# nothing on the PC (4 Dec 2026) while a single domain: works
GDELT_OUTLETS = [{"telegraph.co.uk": "The Telegraph"}, {"thetimes.com": "The Times"}, {"dailymail.co.uk": "Daily Mail"},
                 {"cityam.com": "City AM"}, {"independent.co.uk": "The Independent"}, {"ft.com": "Financial Times"},
                 {"reuters.com": "Reuters"}, {"bloomberg.com": "Bloomberg"}, {"bbc.co.uk": "BBC News"},
                 {"news.sky.com": "Sky News"}]
GDELT_TERMS = ('("energy bills" OR "energy prices" OR "electricity prices" OR "gas prices" OR Ofgem OR "price cap" '
               'OR "National Grid")')
GDELT_MAX_QUERY = 180                # characters; kept well inside GDELT's undocumented limit


def gdelt_query(outlets: dict) -> str:
    doms = " OR ".join("domain:" + d for d in outlets)
    return f"{GDELT_TERMS} {doms if len(outlets) == 1 else '(' + doms + ')'}"


def parse_gdelt(js, outlets: dict) -> pd.DataFrame:
    rows = []
    for it in (js or {}).get("articles") or []:
        dom = (it.get("domain") or "").lower()
        dom = dom[4:] if dom.startswith("www.") else dom
        name = outlets.get(dom) or next((n for d, n in outlets.items() if dom.endswith("." + d)), None)
        if not name:                       # GDELT's domain: also matches look-alike domains; keep the listed ones
            continue
        rows.append({"pub_date": pd.to_datetime(it.get("seendate"), format="%Y%m%dT%H%M%SZ", errors="coerce"),
                     "title": (it.get("title") or "").strip(), "url": it.get("url", ""), "description": "",
                     "source": name, "query": "gdelt", "origin": "gdelt"})
    df = pd.DataFrame(rows, columns=["pub_date", "title", "url", "description", "source", "query", "origin"])
    if len(df):                            # the search is full text; keep headlines that are about energy
        df = df[df["title"].str.lower().apply(lambda t: any(w in t for w in ENERGY_WORDS))]
    return df


GDELT_BUSY_WAITS = (20, 60)          # GDELT answers 429 when busy or when an address asks too often: wait, retry


def _gdelt_get(http, q: str, a: datetime, b: datetime, sleep=time.sleep):
    get = getattr(http, "get_once", None) or http.get       # one try each: a stalled GDELT costs one timeout, not minutes
    params = {"query": q, "mode": "artlist", "format": "json", "maxrecords": GDELT_MAX, "sort": "datedesc",
              "startdatetime": a.strftime("%Y%m%d%H%M%S"), "enddatetime": b.strftime("%Y%m%d%H%M%S")}
    for i in range(len(GDELT_BUSY_WAITS) + 1):
        try:
            raw = get(GDELT_URL, params=params, as_json=False, timeout=45)
            break
        except Exception as e:
            busy = "429" in str(e) or "Too Many Requests" in str(e)
            if not busy or i == len(GDELT_BUSY_WAITS):
                raise
            log.info("news: GDELT busy (429), waiting %ds", GDELT_BUSY_WAITS[i])
            sleep(GDELT_BUSY_WAITS[i])
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    if "limit requests" in text.lower()[:200]:
        raise RuntimeError(f"GDELT answered: {text.strip()[:120]}")
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError:
        raise RuntimeError(f"GDELT answered: {text.strip()[:120]}")   # its errors are plain text


def _gdelt_window(http, q, outlets, a: datetime, b: datetime, sleep) -> pd.DataFrame:
    """Articles between a and b; a window that hits the 250 cap is halved (down to 6 hours)."""
    js = _gdelt_get(http, q, a, b, getattr(sleep, "raw", sleep))   # busy waits are not requests
    sleep(GDELT_PAUSE)
    n = len((js or {}).get("articles") or [])
    if n >= GDELT_MAX and (b - a) > pd.Timedelta(hours=6):
        mid = a + (b - a) / 2
        return pd.concat([_gdelt_window(http, q, outlets, a, mid, sleep),
                          _gdelt_window(http, q, outlets, mid, b, sleep)], ignore_index=True)
    return parse_gdelt(js, outlets)


def fetch_gdelt(http, store: NewsStore, start: str = GDELT_FROM, end: date | None = None,
                sleep=time.sleep, minutes: float = 3.0, clock=time.monotonic) -> tuple[int, object]:
    """Week by week from `start`; finished weeks are remembered (lake/news/gdelt_progress.json). The current week
    comes first (so recent news is always read), then the oldest missing weeks, all outlet groups per week so the
    outlets fill in evenly. Stops after `minutes` (GDELT is slow to answer and often busy) and resumes next run.
    Returns (articles added, earliest week start with new articles or None)."""
    prog_path = store.dir / "gdelt_progress.json"
    done = set(json.loads(prog_path.read_text()).get("done", [])) if prog_path.exists() else set()
    end = end or date.today()
    weeks = list(pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="7D"))
    weeks = weeks[-1:] + weeks[:-1]
    deadline = clock() + minutes * 60
    total, first, calls, failed, left = 0, None, [0], 0, 0
    replies, hits = 0, 0

    def counted(t):                          # called once after each answered request
        calls[0] += 1
        sleep(t)
    counted.raw = sleep
    for w0 in weeks:
        w1 = min(w0 + pd.Timedelta(days=7), pd.Timestamp(end) + pd.Timedelta(days=1))
        for outlets in GDELT_OUTLETS:
            k = f"{next(iter(outlets))}|{w0.date()}"
            if k in done:
                continue
            if clock() >= deadline or failed >= 4:
                left += 1
                continue
            try:
                df = _gdelt_window(http, gdelt_query(outlets), outlets, w0.to_pydatetime(), w1.to_pydatetime(), counted)
            except Exception as e:
                failed += 1
                left += 1
                log.warning("news: GDELT %s week %s: %s", "/".join(list(outlets)[:2]), w0.date(), str(e)[:150])
                sleep(GDELT_PAUSE * 2)
                continue
            replies += 1
            hits += len(df)
            n = store.add_articles(df)
            total += n
            if n and (first is None or w0.date() < first):
                first = w0.date()
            if w1.date() <= end:             # a complete week is not read again
                done.add(k)
        prog_path.write_text(json.dumps({"done": sorted(done)}))
    log.info("news: GDELT %d new articles (%d energy headlines) from %d answered requests%s", total, hits, calls[0],
             f"; {left} outlet-weeks left for the next run" if left else "")
    if replies >= 5 and hits == 0:
        log.warning("news: GDELT answered %d times but returned no energy headlines; check `python -m ukpp probe`",
                    replies)
    return total, first


def probe_gdelt(http, sleep=time.sleep):
    """Two outlets (Telegraph, Reuters) for the last week; GDELT is slow and often busy, so not all ten."""
    end = datetime.utcnow().replace(minute=0, second=0, microsecond=0)
    parts, ok = [], 0
    probe_set = [o for o in GDELT_OUTLETS if next(iter(o)) in ("telegraph.co.uk", "reuters.com")]
    for i, outlets in enumerate(probe_set):
        if i:
            sleep(GDELT_PAUSE)
        name = "/".join(dict.fromkeys(outlets.values()))
        try:
            df = parse_gdelt(_gdelt_get(http, gdelt_query(outlets), end - pd.Timedelta(days=7), end, sleep), outlets)
            parts.append(f"{name} {len(df)}")
            ok += 1
        except Exception as e:
            parts.append(f"{name} failed ({str(e)[:60]})")
    return ("ok" if ok == len(probe_set) else "error" if not ok else "part"), \
        "energy headlines last week: " + "; ".join(parts)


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
