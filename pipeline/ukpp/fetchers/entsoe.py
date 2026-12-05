"""ENTSO-E Transparency Platform — day-ahead prices in the markets GB trades with (free security token).

Get a token: register at https://transparency.entsoe.eu, then email transparency@entsoe.eu with the subject
"Restful API access" and your account email; the token appears under My Account Settings. Put it in
config.toml [api_keys] entsoe = "...". Without a token this job is skipped.

    GET https://web-api.tp.entsoe.eu/api?securityToken=…&documentType=A44
        &in_Domain=<EIC>&out_Domain=<EIC>&periodStart=YYYYMMDDHHMM&periodEnd=YYYYMMDDHHMM   (UTC, ≤ 1 year)

Daily value = mean of the day's hourly or 15-minute prices in the zone's local delivery day (EUR/MWh).
Day-ahead prices for day D are published around 13:00 CET on D-1, so they are known before the day starts. The job
therefore fetches up to tomorrow: the short-term model uses tomorrow's French and Dutch prices for its 1- and 2-day
forecasts (forecast/short.py, EU_NEXT).

Without a token the same day-ahead prices come from Energy-Charts (Fraunhofer ISE; data from ENTSO-E / SMARD,
CC BY 4.0), which needs no registration but allows only two requests a minute. That source loads one zone-year per
request within a time budget per run (default 10 minutes) and carries on from where it stopped next run, so the
first full load (7 zones from 2015) takes about four Update all runs; after that each run needs 7 requests.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
import time
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from .. import registry
from ..runlog import log

URL = "https://web-api.tp.entsoe.eu/api"

# code: (name, [(EIC, valid from, valid to)], local time zone)
ZONES = {
    "EU.POWER.DA.FR": ("France day-ahead power price", [("10YFR-RTE------C", None, None)], "Europe/Paris"),
    "EU.POWER.DA.NL": ("Netherlands day-ahead power price", [("10YNL----------L", None, None)], "Europe/Amsterdam"),
    "EU.POWER.DA.BE": ("Belgium day-ahead power price", [("10YBE----------2", None, None)], "Europe/Brussels"),
    "EU.POWER.DA.DE": ("Germany day-ahead power price", [("10Y1001A1001A63L", None, date(2018, 9, 30)),
                                                          ("10Y1001A1001A82H", date(2018, 10, 1), None)], "Europe/Berlin"),
    "EU.POWER.DA.NO2": ("Norway (NO2) day-ahead power price", [("10YNO-2--------T", None, None)], "Europe/Oslo"),
    "EU.POWER.DA.DK1": ("Denmark (DK1) day-ahead power price", [("10YDK-1--------W", None, None)], "Europe/Copenhagen"),
    "EU.POWER.DA.IE": ("Ireland (SEM) day-ahead power price", [("10Y1001A1001A59C", date(2018, 10, 1), None)], "Europe/Dublin"),
}
START = date(2015, 1, 5)          # the platform's price history starts in January 2015

# Energy-Charts bidding-zone names; the German zone was Germany-Austria-Luxembourg until 30 Sep 2018
EC_URL = "https://api.energy-charts.info/price"
EC_ZONES = {
    "EU.POWER.DA.FR": [("FR", None, None)],
    "EU.POWER.DA.NL": [("NL", None, None)],
    "EU.POWER.DA.NO2": [("NO2", None, None)],          # the three the short-term model uses come first
    "EU.POWER.DA.BE": [("BE", None, None)],
    "EU.POWER.DA.DE": [("DE-AT-LU", None, date(2018, 9, 30)), ("DE-LU", date(2018, 10, 1), None)],
    "EU.POWER.DA.DK1": [("DK1", None, None)],
    "EU.POWER.DA.IE": [("IE(SEM)", date(2018, 10, 1), None)],
}
EC_PAUSE = 31.0                    # two requests a minute
EC_MINUTES = 10.0


def define_all(source: str = "ENTSOE"):
    for code, (name, _, _) in ZONES.items():
        registry.define_series(code, name, "power_price_eu", "EUR/MWh", source, fill_method="ffill_limited")


def parse_ec(js) -> pd.Series:
    """Energy-Charts /price JSON -> Series of prices indexed by UTC start time (null prices dropped)."""
    if not js or not js.get("unix_seconds"):
        return pd.Series(dtype=float)
    s = pd.Series(js.get("price") or [], index=pd.to_datetime(js["unix_seconds"], unit="s", utc=True), dtype=float)
    return s.dropna().sort_index()


def _ec_get(http, bzn: str, d0: date, d1: date, sleep=time.sleep):
    get = getattr(http, "get_once", None) or http.get
    params = {"bzn": bzn, "start": d0.isoformat(), "end": d1.isoformat()}
    for i in range(2):
        try:
            return get(EC_URL, params=params, timeout=90)
        except Exception as e:
            msg = str(e)
            if "404" in msg:                      # no prices for that zone and period
                return {}
            if ("429" in msg or "Too Many" in msg) and i == 0:
                log.info("Energy-Charts: rate limit, waiting 61 s")
                sleep(61)
                continue
            raise


def fetch_energy_charts(http, lake, start: date, end: date, minutes: float = EC_MINUTES, sleep=time.sleep,
                        clock=time.monotonic) -> int:
    """Day-ahead prices from Energy-Charts, one zone-year per request, within `minutes`; resumes next run."""
    define_all("ENERGY_CHARTS")
    t0, total, requests_made, stopped = clock(), 0, 0, False
    for code, bzns in EC_ZONES.items():
        tz = ZONES[code][2]
        last = lake.last_date(code)
        since = max(start, START, last - timedelta(days=3)) if last else max(start, START)
        parts = []
        for bzn, valid_from, valid_to in bzns:
            a, b = max(since, valid_from or since), min(end, valid_to or end)
            d0 = a
            while d0 <= b:
                if requests_made and clock() - t0 > minutes * 60:
                    stopped = True
                    break
                d1 = min(b, date(d0.year, 12, 31))
                if requests_made:
                    sleep(EC_PAUSE)
                requests_made += 1
                try:
                    parts.append(daily_mean(parse_ec(_ec_get(http, bzn, d0, d1, sleep)), tz).loc[str(d0):str(d1)])
                except Exception as e:
                    log.warning("Energy-Charts %s %s..%s: %s", code, d0, d1, str(e)[:160])
                    break                         # keep the zone contiguous: retry from here next run
                d0 = d1 + timedelta(days=1)
            if stopped:
                break
        s = pd.concat(parts) if parts else pd.Series(dtype=float)
        s = s[~s.index.duplicated(keep="last")]
        if len(s):
            n = lake.write_daily(pd.DataFrame({"series_code": code, "obs_date": s.index, "value": s.round(2).values}))
            log.info("Energy-Charts %-18s %6d days (%s -> %s)", code, n, s.index.min().date(), s.index.max().date())
            total += n
        if stopped:
            log.info("Energy-Charts: %d-minute budget used after %d requests; the rest loads on the next run",
                     int(minutes), requests_made)
            break
    return total


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    return next((c for c in el if _local(c.tag) == name), None)


def _minutes(res: str) -> int:
    return {"PT15M": 15, "PT30M": 30, "PT60M": 60, "P1D": 1440}.get(res, 60)


def parse_xml(raw: bytes) -> pd.Series:
    """Publication_MarketDocument -> Series of prices indexed by UTC start time.

    Points can be omitted when the price repeats (curve type A03), so each period is expanded to its full
    length and gaps are filled with the previous point's price.
    """
    root = ET.fromstring(raw)
    if _local(root.tag) == "Acknowledgement_MarketDocument":
        reason = " ".join((e.text or "") for e in root.iter() if _local(e.tag) == "text")
        if "no matching data" in reason.lower():
            return pd.Series(dtype=float)
        raise ValueError(f"ENTSO-E: {reason.strip()[:200]}")
    vals = {}
    for ts in (e for e in root.iter() if _local(e.tag) == "TimeSeries"):
        for period in (e for e in ts if _local(e.tag) == "Period"):
            ti = _child(period, "timeInterval")
            start = pd.Timestamp(_child(ti, "start").text)
            end = pd.Timestamp(_child(ti, "end").text)
            step = timedelta(minutes=_minutes(_child(period, "resolution").text.strip()))
            n = int((end - start) / step)
            pts = {}
            for pt in (e for e in period if _local(e.tag) == "Point"):
                pos = int(_child(pt, "position").text)
                price = _child(pt, "price.amount")
                if price is not None:
                    pts[pos] = float(price.text)
            last = None
            for pos in range(1, n + 1):
                last = pts.get(pos, last)
                if last is not None:
                    vals[start + (pos - 1) * step] = last
    s = pd.Series(vals, dtype=float).sort_index()
    if len(s):
        s.index = pd.DatetimeIndex(s.index).tz_convert("UTC")
    return s


def daily_mean(s: pd.Series, tz: str) -> pd.Series:
    """Time-weighted mean per local delivery day (15-minute and hourly products weighted equally per minute)."""
    if s.empty:
        return s
    # expand to 15-minute steps so mixed resolutions are time-weighted
    idx = pd.date_range(s.index.min(), s.index.max() + timedelta(minutes=45), freq="15min", tz="UTC")
    q = s.reindex(idx).ffill(limit=3)
    local = q.tz_convert(tz)
    d = local.groupby(local.index.date).agg(["mean", "count"])
    d = d[d["count"] >= 80]                                # at least 20 of 23-25 hours
    out = d["mean"]
    out.index = pd.to_datetime(out.index)
    return out


def _get(http, token, eic, d0: date, d1: date) -> bytes:
    p = {"securityToken": token, "documentType": "A44", "in_Domain": eic, "out_Domain": eic,
         "periodStart": (datetime(d0.year, d0.month, d0.day) - timedelta(hours=2)).strftime("%Y%m%d%H%M"),
         "periodEnd": (datetime(d1.year, d1.month, d1.day) + timedelta(days=1)).strftime("%Y%m%d%H%M")}
    return http.get(URL, params=p, as_json=False, timeout=180)


def fetch(http, lake, token: str, start: date, end: date, minutes: float = EC_MINUTES) -> int:
    if not token:
        log.info("ENTSO-E: no security token in config.toml [api_keys] entsoe - using Energy-Charts instead")
        return fetch_energy_charts(http, lake, start, end, minutes)
    define_all()
    total = 0
    for code, (_, eics, tz) in ZONES.items():
        last = lake.last_date(code)
        since = max(start, START, last - timedelta(days=3)) if last else max(start, START)
        parts = []
        for eic, valid_from, valid_to in eics:
            a = max(since, valid_from or since)
            b = min(end, valid_to or end)
            d0 = a
            while d0 <= b:
                d1 = min(b, date(d0.year, 12, 31))
                try:
                    parts.append(daily_mean(parse_xml(_get(http, token, eic, d0, d1)), tz).loc[str(d0):str(d1)])
                except Exception as e:
                    log.warning("ENTSO-E %s %s..%s: %s", code, d0, d1, str(e)[:160])
                d0 = d1 + timedelta(days=1)
        s = pd.concat(parts) if parts else pd.Series(dtype=float)
        s = s[~s.index.duplicated(keep="last")]
        n = lake.write_daily(pd.DataFrame({"series_code": code, "obs_date": s.index, "value": s.round(2).values}))
        log.info("ENTSO-E %-18s %6d days (%s -> %s)", code, n, s.index.min().date() if n else "-",
                 s.index.max().date() if n else "-")
        total += n
    return total


def probe(http, token: str):
    if not token:
        d1 = date.today()
        s = daily_mean(parse_ec(_ec_get(http, "FR", d1 - timedelta(days=7), d1)), "Europe/Paris")
        if s.empty:
            return "empty", "Energy-Charts (no ENTSO-E token): no French day-ahead prices for the last week"
        return "ok", f"Energy-Charts (no ENTSO-E token): France day-ahead {s.index.max().date()} = {s.iloc[-1]:.2f} EUR/MWh"
    d1 = date.today()
    s = daily_mean(parse_xml(_get(http, token, ZONES["EU.POWER.DA.FR"][1][0][0], d1 - timedelta(days=7), d1)),
                   "Europe/Paris")
    if s.empty:
        return "empty", "no French day-ahead prices for the last week"
    return "ok", f"France day-ahead {s.index.max().date()} = {s.iloc[-1]:.2f} EUR/MWh"
