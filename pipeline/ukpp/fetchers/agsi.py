"""GIE AGSI+ — European gas storage (free API key).

Register at https://agsi.gie.eu (top right, "Register"), then copy the key from your account page into
config.toml [api_keys] gie = "...". Without a key this job is skipped.

    GET https://agsi.gie.eu/api?type=eu&from=YYYY-MM-DD&to=YYYY-MM-DD&size=300&page=N   header x-key: <key>
    GET https://agsi.gie.eu/api?country=de&from=…                                       (one country)

Series (per gas day): EU storage fullness (%) and stock (TWh), net withdrawal (GWh/d); the same for
Germany and the Netherlands; GB fullness (GB before Brexit, GB* after, joined into one series).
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
    "GB": ({"country": "gb"}, "GB"),
}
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


def fetch(http, lake, key: str, start: date, end: date) -> int:
    if not key:
        log.info("GIE AGSI+: no api key in config.toml [api_keys] gie — skipping European gas storage")
        return 0
    define_all()
    total = 0
    for area, (params, label) in AREAS.items():
        last = lake.last_date(code(area, "full"))
        d0 = max(start, START, last - timedelta(days=10)) if last else max(start, START)
        frames = []
        try:
            for js in _pages(http, key, params, d0, end):
                frames.append(parse(js, area))
        except Exception as e:
            log.warning("GIE AGSI+ %s: %s", area, str(e)[:200])
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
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
    return "ok", f"EU storage {full['value'].iloc[-1]:.1f}% full on {full['obs_date'].iloc[-1].date()}"
