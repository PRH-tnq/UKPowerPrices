"""French nuclear output from Energy-Charts (Fraunhofer ISE), daily mean MW since 2015.

French nuclear output sets much of the continental price that reaches GB through the interconnectors: the 2022
price surge was partly a French nuclear crisis (corrosion checks took output to its lowest in decades). Energy-Charts'
public power endpoint gives France's generation by type, hourly, free and without a key (ENTSO-E data underneath).
Output is used rather than declared availability, which needs an ENTSO-E key; the two move together because French
reactors run whenever they are available, apart from some summer and weekend modulation.

    EU.GEN.NUCLEAR.FR   daily mean MW (Europe/Paris days), complete at the end of each day

One request per year, two a minute (Energy-Charts' rate limit), resumable within a time budget; the first load
(2015 to now) takes about 12 requests.
"""
from __future__ import annotations

import time
from datetime import date, timedelta

import pandas as pd

from .. import registry
from ..runlog import log

URL = "https://api.energy-charts.info/public_power"
START = date(2015, 1, 1)
PAUSE = 31.0
MINUTES = 10.0
SERIES = {"EU.GEN.NUCLEAR.FR": ("fr", "Nuclear", "France nuclear output (daily mean)", "Europe/Paris")}


def define_all():
    for code, (_, _, name, _) in SERIES.items():
        registry.define_series(code, name, "generation_eu", "MW", "ENERGY_CHARTS", fill_method="ffill_limited")


def parse(js, kind: str) -> pd.Series:
    """public_power JSON -> hourly (or 15-minute) MW of one production type, indexed by UTC time."""
    if not js or not js.get("unix_seconds"):
        return pd.Series(dtype=float)
    for p in js.get("production_types") or []:
        if str(p.get("name", "")).strip().lower() == kind.lower():
            return pd.Series(p.get("data") or [], index=pd.to_datetime(js["unix_seconds"], unit="s", utc=True),
                             dtype=float).dropna().sort_index()
    return pd.Series(dtype=float)


def daily(s: pd.Series, tz: str) -> pd.Series:
    """Mean MW per local day; days with less than 20 hours of data are left out."""
    if s.empty:
        return s
    local = s.tz_convert(tz).tz_localize(None)
    step_h = max(float(pd.Series(local.index).diff().dt.total_seconds().median() or 3600) / 3600, 0.25)
    g = local.groupby(local.index.normalize())
    out = g.mean()[g.count() * step_h >= 20]
    out.index.name = None
    return out


def _get(http, country: str, d0: date, d1: date, sleep=time.sleep):
    get = getattr(http, "get_once", None) or http.get
    params = {"country": country, "start": d0.isoformat(), "end": d1.isoformat()}
    for i in range(2):
        try:
            return get(URL, params=params, timeout=120)
        except Exception as e:
            msg = str(e)
            if "404" in msg:
                return {}
            if ("429" in msg or "Too Many" in msg) and i == 0:
                log.info("Energy-Charts: rate limit, waiting 61 s")
                sleep(61)
                continue
            raise


def fetch(http, lake, end: date | None = None, minutes: float = MINUTES, sleep=time.sleep, clock=time.monotonic) -> int:
    define_all()
    end = end or date.today() - timedelta(days=1)
    t0, total, n_req = clock(), 0, 0
    for code, (country, kind, _, tz) in SERIES.items():
        last = lake.last_date(code)
        d0 = max(START, last - timedelta(days=3)) if last else START
        parts, stopped = [], False
        while d0 <= end:
            if n_req and clock() - t0 > minutes * 60:
                stopped = True
                break
            d1 = min(end, date(d0.year, 12, 31))
            if n_req:
                sleep(PAUSE)
            n_req += 1
            try:
                parts.append(daily(parse(_get(http, country, d0, d1, sleep), kind), tz).loc[str(d0):str(d1)])
            except Exception as e:
                log.warning("Energy-Charts %s %s..%s: %s", code, d0, d1, str(e)[:160])
                break
            d0 = d1 + timedelta(days=1)
        s = pd.concat(parts) if parts else pd.Series(dtype=float)
        s = s[~s.index.duplicated(keep="last")]
        if len(s):
            n = lake.write_daily(pd.DataFrame({"series_code": code, "obs_date": s.index, "value": s.round(1).values}))
            log.info("Energy-Charts %-18s %6d days (%s -> %s)", code, n, s.index.min().date(), s.index.max().date())
            total += n
        if stopped:
            log.info("Energy-Charts generation: time budget used; the rest loads on the next run")
            break
    return total


def probe(http):
    d = date.today() - timedelta(days=2)
    s = daily(parse(_get(http, "fr", d, d), "Nuclear"), "Europe/Paris")
    return ("ok" if len(s) else "empty"), (f"France nuclear {s.iloc[-1]:,.0f} MW on {d}" if len(s) else "no data")
