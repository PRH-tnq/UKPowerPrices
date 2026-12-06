"""Smart Energy market desk: GB baseload power and NBP gas forward prices (SEFE end-of-day settlements).

One request to the public page, at most once a day, exactly as a person would open it:
    GET https://www.smart-energy.uk/market-desk
The page carries its data as JSON (<script type="application/json" id="md-data">, schema "market-desk-public/1"):
today's contracts (months M+1..M+3, quarters, seasons, calendar years to about three years ahead) for power (GBP/MWh)
and gas (p/therm), and each contract's daily history since April 2026. Source named on the page: SEFE Energy Daily
Energy Report; © Smart Energy Company, all rights reserved - used here for your own research only: the page copy and
the prices stay under data/ (not in git) and are shown only in your portal.

Into the third-party store (forecast/anchors.py and the Synthesis page read it):
  * "Smart Energy power forwards"           GBP/MWh, money of the day (basis nominal)
  * "Smart Energy NBP gas forwards (p/therm)"  p/therm, nominal - the forecast's gas path follows these while fresh
Only the latest settlement's curve is kept there (it replaces the previous one); the price history is in the lake.
The edition holds the monthly curve (every delivery month priced by its finest contract: month, else quarter, else season, else calendar
year; flat within a contract) and the calendar years as annual values.
Daily series: UK.POWER.FWD.FRONT_MONTH and UK.GAS.NBP.FRONT_MONTH (the next delivery month's price on each settlement
date) and the NBP / UK spot prices the page quotes.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pandas as pd

from .. import registry
from ..runlog import log

URL = "https://www.smart-energy.uk/market-desk"
POWER = "Smart Energy power forwards"
GAS = "Smart Energy NBP gas forwards (p/therm)"
RANK = {"month": 0, "quarter": 1, "season": 2, "calendar": 3}
MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
SERIES = {
    "UK.POWER.FWD.FRONT_MONTH": ("GB baseload power, front-month forward (SEFE settlement)", "power_price", "GBP/MWh"),
    "UK.GAS.NBP.FRONT_MONTH": ("NBP gas, front-month forward (SEFE settlement)", "gas_price", "p/therm"),
    "UK.GAS.NBP.SPOT": ("NBP gas spot (SEFE daily report)", "gas_price", "p/therm"),
}


def define_all():
    for code, (name, cat, unit) in SERIES.items():
        registry.define_series(code, name, cat, unit, "SMART_ENERGY", region_code="GBR", fill_method="ffill_limited")


def months_of(key: str, kind: str) -> list[date]:
    """Delivery months of a contract key: jan27, q127, sum27 (Apr-Sep), win27 (Oct 27-Mar 28), cal27."""
    k = str(key).lower()
    m = re.fullmatch(r"([a-z]{3})(\d{2})", k)
    if kind == "month" and m and m.group(1) in MON:
        return [date(2000 + int(m.group(2)), MON[m.group(1)], 1)]
    m = re.fullmatch(r"q([1-4])(\d{2})", k)
    if kind == "quarter" and m:
        y, q = 2000 + int(m.group(2)), int(m.group(1))
        return [date(y, 3 * (q - 1) + i, 1) for i in (1, 2, 3)]
    m = re.fullmatch(r"(sum|win)(\d{2})", k)
    if kind == "season" and m:
        y = 2000 + int(m.group(2))
        start = pd.Timestamp(y, 4 if m.group(1) == "sum" else 10, 1)
        return [(start + pd.DateOffset(months=i)).date() for i in range(6)]
    m = re.fullmatch(r"cal(\d{2})", k)
    if kind == "calendar" and m:
        y = 2000 + int(m.group(1))
        return [date(y, i, 1) for i in range(1, 13)]
    return []


def page_data(html: str | bytes) -> dict:
    text = html.decode("utf-8", "replace") if isinstance(html, bytes) else html
    i = text.find('id="md-data"')
    if i < 0:
        raise ValueError("market desk data block (md-data) not found - the page layout has changed")
    j = text.find("{", i)
    data, _ = json.JSONDecoder().raw_decode(text, j)
    schema = data.get("snapshot", {}).get("schema", "")
    if not str(schema).startswith("market-desk-public/"):
        log.warning("Smart Energy: unexpected data schema %r - check the parsed prices", schema)
    return data


def quotes(data: dict) -> pd.DataFrame:
    """Every contract price: fuel, key, type, settlement date, report date, price (history + today's snapshot)."""
    rows = []
    for fuel in ("power", "gas"):
        for c in (data.get("history", {}) or {}).get(fuel, []) or []:
            for p in c.get("points", []) or []:
                if len(p) >= 3 and p[1] is not None:
                    rows.append((fuel, c.get("key"), c.get("type"), p[2], p[0], p[1]))
        snap = data.get("snapshot", {}) or {}
        sd = (snap.get("freshness") or {}).get("settlementDate")
        rd = (snap.get("freshness") or {}).get("reportDate")
        for c in snap.get(fuel, []) or []:
            if c.get("price") is not None and sd:
                rows.append((fuel, c.get("key"), c.get("type"), sd, rd, c.get("price")))
    q = pd.DataFrame(rows, columns=["fuel", "key", "type", "settlement", "report", "price"])
    if q.empty:
        return q
    q["settlement"] = pd.to_datetime(q["settlement"], errors="coerce")
    q["report"] = pd.to_datetime(q["report"], errors="coerce")
    q["price"] = pd.to_numeric(q["price"], errors="coerce")
    q = q.dropna(subset=["settlement", "price"])
    q = q[q["type"].isin(RANK.keys())]
    return q.drop_duplicates(["fuel", "key", "settlement"], keep="last").reset_index(drop=True)


def curve(day: pd.DataFrame) -> tuple[list, list]:
    """One settlement date's contracts -> (monthly [(month, price)], annual [(year start, price)])."""
    best: dict = {}
    for r in day.itertuples():
        for m in months_of(r.key, r.type):
            rk = RANK[r.type]
            if m not in best or rk < best[m][0]:
                best[m] = (rk, float(r.price))
    monthly = sorted((m, v[1]) for m, v in best.items())
    annual = sorted((months_of(r.key, r.type)[0], float(r.price)) for r in day.itertuples() if r.type == "calendar"
                    and months_of(r.key, r.type))
    return monthly, annual


def editions(q: pd.DataFrame) -> list[pd.Timestamp]:
    """Settlement dates written to the store: the latest only."""
    return [] if q.empty else [pd.Timestamp(q["settlement"].max())]


def to_store_rows(q: pd.DataFrame) -> pd.DataFrame:
    from ..outlook.third_party import COLUMNS
    rows = []
    for sd in editions(q):
        for fuel, prov in (("power", POWER), ("gas", GAS)):
            day = q[(q["fuel"] == fuel) & (q["settlement"] == sd)]
            if day.empty:
                continue
            monthly, annual = curve(day)
            first_month = (sd + pd.offsets.MonthBegin(1)).date()
            rows += [(prov, sd.date(), "forward", m, "M", v) for m, v in monthly if m >= first_month]
            rows += [(prov, sd.date(), "forward", y, "A", v) for y, v in annual]
    df = pd.DataFrame(rows, columns=["provider", "vintage", "scenario", "period_start", "granularity", "value"])
    return df.assign(basis="nominal", source_file=URL, file_hash="")[COLUMNS]


def daily_series(data: dict, q: pd.DataFrame) -> pd.DataFrame:
    """Front-month prices by settlement date, and today's spot quotes."""
    out = []
    for fuel, code in (("power", "UK.POWER.FWD.FRONT_MONTH"), ("gas", "UK.GAS.NBP.FRONT_MONTH")):
        m = q[(q["fuel"] == fuel) & (q["type"] == "month")].copy()
        if m.empty:
            continue
        m["month"] = [months_of(k, "month")[0] if months_of(k, "month") else None for k in m["key"]]
        m = m.dropna(subset=["month"])
        nxt = (m["settlement"] + pd.offsets.MonthBegin(1)).dt.date
        f = m[m["month"] == nxt]
        out.append(pd.DataFrame({"series_code": code, "obs_date": f["settlement"].values, "value": f["price"].values}))
    spot = (data.get("snapshot", {}) or {}).get("spot", {}) or {}
    g = spot.get("gas") or {}
    if g.get("price") is not None and spot.get("reportDate"):
        rows = [(g.get("previousReportDate"), g.get("previousPrice")), (spot["reportDate"], g["price"])]
        rows = [(pd.Timestamp(d) - pd.Timedelta(days=1), v) for d, v in rows if d and v is not None]
        out.append(pd.DataFrame({"series_code": "UK.GAS.NBP.SPOT", "obs_date": [r[0] for r in rows],
                                 "value": [r[1] for r in rows]}))   # spot quoted on the report day = previous day
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["series_code", "obs_date", "value"])


def raw_dir(cfg) -> Path:
    return Path(cfg.inbox_dir) / "smart_energy"


def fetch(http, lake, cfg, today: date | None = None, force: bool = False) -> int:
    from ..outlook.third_party import Store
    today = today or date.today()
    st = lake.state()
    if not force and st.get("smart_energy_fetched") == today.isoformat():
        log.info("Smart Energy: already read today - one visit a day")
        return 0
    get = getattr(http, "get_once", None) or http.get
    html = get(URL, timeout=60, as_json=False)
    folder = raw_dir(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "market-desk_latest.html").write_bytes(html if isinstance(html, bytes) else html.encode("utf-8"))
    data = page_data(html)
    q = quotes(data)
    if q.empty:
        log.warning("Smart Energy: no prices found on the page")
        return 0
    define_all()
    rows = to_store_rows(q)
    Store(lake.root).replace_providers(rows)
    n = lake.write_daily(daily_series(data, q))
    st = lake.state()
    st["smart_energy_fetched"] = today.isoformat()
    lake.save_state(st)
    last = q["settlement"].max()
    cal = q[(q["settlement"] == last) & (q["type"] == "calendar")].sort_values(["fuel", "key"])
    log.info("Smart Energy: settlement %s, %d contracts (history from %s); %s", last.date(),
             int((q["settlement"] == last).sum()), q["settlement"].min().date(),
             ", ".join(f"{r.fuel} {r.key} {r.price:g}" for r in cal.itertuples()))
    return len(rows) + n


def probe(http):
    get = getattr(http, "get_once", None) or http.get
    q = quotes(page_data(get(URL, timeout=60, as_json=False)))
    if q.empty:
        return "empty", "no prices on the page"
    last = q["settlement"].max()
    p = q[(q["settlement"] == last) & (q["fuel"] == "power") & (q["type"] == "calendar")].sort_values("key")
    return "ok", f"settlement {last.date()}; power " + ", ".join(f"{r.key} {r.price:g}" for r in p.itertuples())
