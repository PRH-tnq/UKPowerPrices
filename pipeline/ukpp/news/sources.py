"""Where articles come from.

1. OilForecast archive (C:/Projects/OilForecast/data/news_raw.csv and news_categorized.csv): about 22,000
   energy and geopolitics headlines from 2010, collected by the oil project (NYT backfill, 65+ RSS feeds,
   Alpha Vantage, Finnhub). Re-imported on every run, so whatever OilForecast collects flows in too.
   Company-specific stock news (Finnhub tickers) and the sources OilForecast already blocks as noisy are left out.
2. UK power RSS feeds (below): GB energy press, government, gas and European power news.
3. Web pages without a feed (WEB_PAGES): Columbia CGEP op-eds, news and blog; Oxford Energy event reviews;
   Euronews energy; Energy Connects Europe; World Energy News Europe. Headlines and links are read from the
   listing page; an article's date comes from the page, its URL, or (if neither shows it) the article's own
   published-time tag, fetched once per new article. (The NYT backfill was removed on 5 Dec 2026: NYT is ending
   its API access. NYT articles already collected are kept.)
4. Guardian Open Platform (free key): energy stories since May 2026, where the archive import ends.
5. GDELT DOC 2.0 (free, no key): headlines from a fixed, politically mixed set of UK and international outlets
   (Telegraph, Times, FT, Reuters, Bloomberg, City AM, Daily Mail, Independent, BBC, Sky), so no single
   outlet's framing carries the news features. Resumable week by week from GDELT_FROM; headlines only.
   One short query per outlet, because GDELT rejects long ones and OR-ed domains returned nothing.
"""
from __future__ import annotations

import json
import re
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
    ("https://www.ft.com/eu-energy?format=rss", "FT EU Energy"),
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


# --------------------------------------------------------------------------- web pages without a feed
MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
_DATE_PATTERNS = [
    re.compile(rf"\b(?:{MONTHS})[a-z]*\.?\s+\d{{1,2}},?\s+\d{{4}}\b", re.I),    # November 30, 2026
    re.compile(rf"\b\d{{1,2}}\s+(?:{MONTHS})[a-z]*\.?,?\s+\d{{4}}\b", re.I),    # 02 Jun 2026, 30 November 2026
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
]
# (listing page, source name, link pattern on the absolute URL, how to date an item: url | near | article)
WEB_PAGES = [
    ("https://www.energypolicy.columbia.edu/category/op-eds-essays/", "Columbia CGEP op-eds",
     r"^https?://(?!(?:www\.)?energypolicy\.columbia\.edu|[^/]*(?:facebook|twitter|x|linkedin|youtube|instagram)\.com)"
     r"[^/]+/.{12,}", "near"),
    ("https://www.energypolicy.columbia.edu/news/?type=251&", "Columbia CGEP news",
     r"^https?://(?![^/]*(?:facebook|twitter|x|linkedin|youtube|instagram)\.com)[^/]+/[^?#]{12,}", "near"),
    ("https://www.energypolicy.columbia.edu/blog/", "Columbia CGEP blog",
     r"^https?://(?:www\.)?energypolicy\.columbia\.edu/(?!category/|tag/|author/|news/|blog/|events?/|experts?/|about|"
     r"people/|publications/|research/|contact|support|wp-)[a-z0-9-]{12,}/?$", "near"),
    ("https://www.energy.ox.ac.uk/events/reviews-and-slides/", "Oxford Energy events",
     r"^https?://(?:www\.)?energy\.ox\.ac\.uk/events/event/[a-z0-9-]+/?$", "near"),
    ("https://www.euronews.com/tag/energy", "Euronews energy",
     r"^https?://(?:www\.)?euronews\.com/(?:[a-z-]+/)*\d{4}/\d{2}/\d{2}/[a-z0-9-]+", "url"),
    ("https://www.energyconnects.com/world/europe/?page=1", "Energy Connects",
     r"^https?://(?:www\.)?energyconnects\.com/news/[a-z-]+/\d{4}/[a-z]+/[a-z0-9-]+/?$", "article"),
    ("https://www.worldenergynews.com/news/energy/europe", "World Energy News",
     r"^https?://(?:www\.)?worldenergynews\.com/news/[a-z0-9-]+-\d{5,}/?$", "article"),
]
WEB_ARTICLE_FETCHES = 40            # per page per run: dating new articles from their own page
_A = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S | re.I)
_HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
_ATTR_TITLE = re.compile(r"""(?:title|aria-label)\s*=\s*["']([^"']{20,})["']""", re.I)
_SKIP_TITLES = re.compile(r"^(read more|learn more|more|view|watch|listen|download|subscribe|share)\b", re.I)


def _find_date(text: str, last: bool = False, with_pos: bool = False):
    """The first (or last) date printed in `text` (with its position when asked)."""
    best = None
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(text):
            d = pd.to_datetime(m.group(0).replace(",", " ").replace(".", " "), errors="coerce", dayfirst=True)
            if pd.isna(d) or not 2000 < d.year < 2100:
                continue
            if best is None or (m.start() > best[0] if last else m.start() < best[0]):
                best = (m.start(), d)
    if with_pos:
        return best
    return best[1] if best else None


def parse_listing(html: str, base: str, link_re: str, how: str) -> pd.DataFrame:
    """Headline links on a listing page: one row per article URL (the longest anchor text wins). Dated from the URL
    (`how` = "url"), or from the date printed next to each link ("near"): a page prints dates either before or after
    its headlines, so the side is decided for the whole page from its last article, after which no other
    article's date can follow."""
    from html import unescape
    from urllib.parse import urljoin
    pat = re.compile(link_re, re.I)
    rows = []
    for m in _A.finditer(html or ""):
        h = _HREF.search(m.group(1))
        if not h:
            continue
        url = urljoin(base, unescape(h.group(1).strip()))
        if not pat.search(url) or url.rstrip("/") == base.rstrip("/"):
            continue
        title = unescape(_strip_html(m.group(2)))
        if len(title) < 20:
            t2 = _ATTR_TITLE.search(m.group(1))
            title = unescape(t2.group(1)).strip() if t2 else title
        if len(title) < 20 or _SKIP_TITLES.match(title):
            continue
        d_url = d_after = d_before = None
        if how == "url":
            u = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)
            d_url = pd.Timestamp(f"{u.group(1)}-{u.group(2)}-{u.group(3)}") if u else None
        elif how == "near":
            nxt = _A.search(html, m.end())                      # stop at the next link so as not to borrow its date
            stop = min(m.end() + 700, nxt.start() if nxt else len(html))
            after = _strip_html(html[m.end():stop])
            before = _strip_html(html[max(0, m.start() - 700):m.start()])
            d_after = _find_date(after[:250])
            d_before = _find_date(before[-250:], last=True)
            inside = _find_date(title)                        # a card link that wraps the headline and its date
            if inside is not None:
                d_after = d_before = inside
                for dp in _DATE_PATTERNS:
                    title = dp.sub("", title)
                title = re.sub(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", "", title, flags=re.I)
                title = re.sub(r"\s{2,}", " ", title).strip(" -|,")
        rows.append({"url": url, "title": title[:300], "d_url": d_url, "d_after": d_after, "d_before": d_before})
    if not rows:
        return pd.DataFrame(columns=["url", "title", "pub_date"])
    df = pd.DataFrame(rows)
    if how == "near":
        dated = df[df["d_after"].notna() | df["d_before"].notna()]
        side = "d_after" if len(dated) and pd.notna(dated["d_after"].iloc[-1]) else "d_before"
        df["pub_date"] = df[side]
    else:
        df["pub_date"] = df["d_url"]
    df["tlen"] = df["title"].str.len()
    df = (df.sort_values(["url", "pub_date", "tlen"], ascending=[True, True, False], na_position="last")
            .groupby("url", sort=False).agg(title=("title", "first"), pub_date=("pub_date", "first")).reset_index())
    if how == "near":                    # on these pages every article shows a date; links without one are navigation
        df = df[df["pub_date"].notna()]
    return df[["url", "title", "pub_date"]].reset_index(drop=True)


_PUBLISHED = [re.compile(p, re.I) for p in (
    r"""<meta[^>]+(?:property|name|itemprop)\s*=\s*["'](?:article:published_time|datePublished|publish[-_]?date|date|dc\.date|pubdate)["'][^>]*content\s*=\s*["']([^"']+)["']""",
    r"""<meta[^>]+content\s*=\s*["']([^"']+)["'][^>]*(?:property|name|itemprop)\s*=\s*["'](?:article:published_time|datePublished|publish[-_]?date|date|dc\.date|pubdate)["']""",
    r'"datePublished"\s*:\s*"([^"]+)"',
    r"""<time[^>]+datetime\s*=\s*["']([^"']+)["']""")]


def article_date(html: str):
    for p in _PUBLISHED:
        m = p.search(html or "")
        if m:
            d = pd.to_datetime(m.group(1), errors="coerce", utc=True)
            if pd.notna(d):
                return d.tz_localize(None)
    return _find_date(_strip_html((html or "")[:20000]))


def _get_text(http, url: str) -> str:
    get = getattr(http, "get_once", None) or http.get     # one try: a dead page is skipped fast
    raw = get(url, as_json=False, timeout=25)
    return raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)


def fetch_web_pages(http, store: NewsStore, sleep=time.sleep) -> tuple[int, dict, object]:
    """Every WEB_PAGES listing once a run. New articles (not yet in the store) that the listing does not date are
    dated from their own page; if that fails they get today's date (they were new today)."""
    from .store import uid_for
    have = set(store.articles()["uid"])
    total, status, first = 0, {}, None
    today = pd.Timestamp(date.today())
    for page, name, link_re, how in WEB_PAGES:
        try:
            df = parse_listing(_get_text(http, page), page, link_re, how)
            df = df[[uid_for(u, "", "") not in have for u in df["url"]]] if len(df) else df
            fetched = 0
            for i in df.index:
                if pd.notna(df.at[i, "pub_date"]) or how == "url":
                    continue
                if fetched >= WEB_ARTICLE_FETCHES:
                    break
                try:
                    sleep(1.0)
                    df.at[i, "pub_date"] = article_date(_get_text(http, df.at[i, "url"]))
                except Exception:
                    pass
                fetched += 1
            if len(df):
                df["pub_date"] = df["pub_date"].where(df["pub_date"].notna(), today)
                df = df.assign(description="", source=name, query="web", origin="web")
            n = store.add_articles(df)
            if n:
                d0 = pd.to_datetime(df["pub_date"]).min().date()
                first = d0 if first is None else min(first, d0)
            status[name] = f"ok, {len(df)} new links, {n} added"
            total += n
        except Exception as e:
            status[name] = f"error: {type(e).__name__}: {str(e)[:80]}"
    bad = [k for k, v in status.items() if v.startswith("error")]
    log.info("news: web pages %d new articles from %d pages%s", total, len(WEB_PAGES) - len(bad),
             f"; failed: {', '.join(bad)}" if bad else "")
    return total, status, first


def probe_web(http):
    """Each listing page once: how many dated headlines it shows (no article pages fetched)."""
    parts, ok = [], 0
    for page, name, link_re, how in WEB_PAGES:
        try:
            df = parse_listing(_get_text(http, page), page, link_re, how)
            parts.append(f"{name} {len(df)}")
            ok += bool(len(df))
        except Exception as e:
            parts.append(f"{name} failed ({type(e).__name__})")
    return ("ok" if ok == len(WEB_PAGES) else "error" if not ok else "part"), "headlines: " + "; ".join(parts)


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
