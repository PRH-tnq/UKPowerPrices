"""GIE AGSI+ — European gas storage (free API key).

Register at https://agsi.gie.eu (top right, "Register"), then copy the key from your account page into
config.toml [api_keys] gie = "...". Without a key this job is skipped.

    GET https://agsi.gie.eu/api?type=eu&from=YYYY-MM-DD&to=YYYY-MM-DD&size=300&page=N   header x-key: <key>
    GET https://agsi.gie.eu/api?country=de&from=…                                       (one country)

Series (per gas day): EU storage fullness (%) and stock (TWh), net withdrawal (GWh/d); the same for
Germany and the Netherlands, and GB. AGSI+ lists the UK twice: "GB" (EU, pre-Brexit, up to 2020-12-30) and
"GB*" (non-EU, post-Brexit, from 2020-12-31). The two are joined into one GB series (`GB_SEGMENTS`).

GB coverage is partial and changed at the join: before 2021 the GB figures cover Hornsea (Atwick), Aldbrough,
Stublach, Holford and Humbly Grove; after 2 Feb 2021 only Stublach, Holford and Humbly Grove report (about
1 bcm). Rough, the largest GB store (about half of GB capacity), has never reported to AGSI+. So the GB
fullness is the fullness of the reporting sites, not of all GB storage; GB stock (TWh) drops in Feb 2021
because two sites stopped reporting, not because gas was withdrawn. National Gas storage entry/exit flows
(nationalgas.py, UK.GAS.STORAGE.IN/OUT) cover every site including Rough.
Published once a day for the previous gas day, so treated as known one day later (timing.py).
The API allows 60 calls a minute; this fetch makes about one call per 300 days of history per area.
"""
from __future__ import annotations

import time
from datetime import date, timedelta

import pandas as pd

from .. import registry
from ..runlog import log

URL = "https://agsi.gie.eu/api"
START = date(2011, 1, 1)

# area code: (query params, label)
AREAS = {
    "EU": ({"type": "eu"}, "EU"),
    "DE": ({"country": "de"}, "Germany"),
    "NL": ({"country": "nl"}, "Netherlands"),
    "GB": ({"country": "gb"}, "GB (AGSI+ reporting sites, excl. Rough)"),
}
# GB is fetched in two segments joined into one series: (query params, first day, last day)
GB_SEGMENTS = [({"country": "gb"}, START, date(2020, 12, 30)),
               ({"country": "GB*"}, date(2020, 12, 31), None)]
FIELDS = {"full": ("FULL", "gas storage fullness", "%"),
          "gasInStorage": ("STOCK", "gas in storage", "TWh"),
          "netWithdrawal": ("NETWD", "gas storage net withdrawal", "GWh/d")}


def code(area: str, field: str) -> str:
    return f"EU.GAS.STORAGE.{FIELDS[field][0]}.{area}"


def define_all():
    for area, (_, label) in AREAS.items():
        for f, (_, name, unit) in FIELDS.items():
            registry.define_series(code(area, f), f"{label} {name}", "gas_storage", unit, "GIE_AGSI",
                                   region_code="GBR" if area == "GB" else None, fill_method="ffill_limited")


def parse(js, area: str) -> pd.DataFrame:
    rows = []
    for item in (js or {}).get("data") or []:
        day = item.get("gasDayStart")
        try:                                # 0% full with 0 TWh in store = not reported that day (seen for GB)
            if float(item.get("full") or 0) == 0 and float(item.get("gasInStorage") or 0) == 0:
                continue
        except (TypeError, ValueError):
            pass
        for f in FIELDS:
            v = item.get(f)
            if v in (None, "", "-"):
                continue
            rows.append((code(area, f), day, v))
    if not rows:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    df = pd.DataFrame(rows, columns=["series_code", "obs_date", "value"])
    df["obs_date"] = pd.to_datetime(df["obs_date"], format="%Y-%m-%d", errors="coerce")
    df["value"] = pd.to_numeric(df["value"], errors="coerce").astype(float)
    return df.dropna()


def _pages(http, key, params, d0: date, d1: date):
    page = 1
    while True:
        js = http.get(URL, params=dict(params, **{"from": d0.isoformat(), "to": d1.isoformat(), "size": 300,
                                                  "page": page}), headers={"x-key": key}, timeout=120)
        yield js
        last = int((js or {}).get("last_page") or 1)
        if page >= last:
            return
        page += 1
        time.sleep(1.1)                     # stay well under 60 calls a minute


def clean_gaps(lake) -> int:
    """Remove days stored as 0% full and 0 TWh (reporting gaps) from the lake; returns the days removed."""
    removed = 0
    for area in AREAS:
        codes = [code(area, f) for f in FIELDS]
        d = lake.read_daily(codes=codes)
        if d.empty:
            continue
        w = d.pivot_table(index="obs_date", columns="series_code", values="value")
        full, stock = code(area, "full"), code(area, "gasInStorage")
        if full not in w or stock not in w:
            continue
        gap = set(w.index[(w[full] == 0) & (w[stock] == 0)])
        if not gap:
            continue
        keep = d[~d["obs_date"].isin(gap)]
        lake.write_daily(keep[["series_code", "obs_date", "value"]], replace_series=True)
        removed += len(gap)
    if removed:
        log.info("GIE AGSI+: %d days reported as 0%% full and 0 TWh removed as reporting gaps", removed)
    return removed


def fetch(http, lake, key: str, start: date, end: date) -> int:
    if not key:
        log.info("GIE AGSI+: no api key in config.toml [api_keys] gie — skipping European gas storage")
        return 0
    define_all()
    clean_gaps(lake)
    total = 0
    for area, (params, label) in AREAS.items():
        last = lake.last_date(code(area, "full"))
        d0 = max(start, START, last - timedelta(days=10)) if last else max(start, START)
        frames = []
        segments = GB_SEGMENTS if area == "GB" else [(params, START, None)]
        for seg_params, s0, s1 in segments:
            a, b = max(d0, s0), min(end, s1) if s1 else end
            if a > b:
                continue
            try:
                for js in _pages(http, key, seg_params, a, b):
                    frames.append(parse(js, area))
            except Exception as e:
                log.warning("GIE AGSI+ %s %s: %s", area, seg_params, str(e)[:200])
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if area == "GB" and end > GB_SEGMENTS[1][1] and not (len(df) and (df["obs_date"] > pd.Timestamp(GB_SEGMENTS[0][2])).any()):
            log.warning("GIE AGSI+ GB: no post-Brexit (GB*) rows returned; GB storage stays at its last date")
        n = lake.write_daily(df) if len(df) else 0
        log.info("GIE AGSI+ %-3s %6d rows", area, n)
        total += n
    return total


def probe(http, key: str):
    if not key:
        return "skip", "no key in config.toml [api_keys] gie (free: register at agsi.gie.eu)"
    js = next(_pages(http, key, AREAS["EU"][0], date.today() - timedelta(days=7), date.today()))
    df = parse(js, "EU")
    full = df[df["series_code"] == code("EU", "full")].sort_values("obs_date")
    if full.empty:
        return "empty", "no EU storage rows for the last week"
    msg = f"EU storage {full['value'].iloc[-1]:.1f}% full on {full['obs_date'].iloc[-1].date()}"
    try:
        g = parse(next(_pages(http, key, GB_SEGMENTS[1][0], date.today() - timedelta(days=7), date.today())), "GB")
        g = g[g["series_code"] == code("GB", "full")].sort_values("obs_date")
        msg += (f"; GB (GB*) {g['value'].iloc[-1]:.1f}% on {g['obs_date'].iloc[-1].date()}" if len(g)
                else "; GB (GB*) returned nothing")
    except Exception as e:
        msg += f"; GB (GB*) failed: {str(e)[:80]}"
    return "ok", msg
