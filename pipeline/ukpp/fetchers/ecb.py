"""Exchange rates from the European Central Bank data API (free, no key).

ECB reference rates are quoted per euro, daily from 4 Jan 1999:
    USD per EUR  -> FX.USDEUR
    GBP per EUR  -> FX.GBPEUR
    USD per GBP  -> FX.GBPUSD = USD/EUR / GBP/EUR
"""
from __future__ import annotations

import io
from datetime import date, timedelta

import pandas as pd

from ..runlog import log

URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.{cur}.EUR.SP00.A"
ECB_START = date(1999, 1, 4)


def parse_csv(raw: bytes) -> pd.Series:
    """ECB 'csvdata' format: columns include TIME_PERIOD and OBS_VALUE."""
    df = pd.read_csv(io.BytesIO(raw))
    cols = {c.upper(): c for c in df.columns}
    if "TIME_PERIOD" not in cols or "OBS_VALUE" not in cols:
        raise ValueError(f"unexpected ECB columns: {list(df.columns)[:12]}")
    s = pd.Series(pd.to_numeric(df[cols["OBS_VALUE"]], errors="coerce").values,
                  index=pd.to_datetime(df[cols["TIME_PERIOD"]], errors="coerce"))
    return s[s.index.notna()].dropna().sort_index()


def _get(http, cur: str, since: date) -> pd.Series:
    raw = http.get(URL.format(cur=cur), params={"startPeriod": since.isoformat(), "format": "csvdata"},
                   as_json=False, timeout=120)
    return parse_csv(raw)


def fetch(http, lake, start: date) -> int:
    last = lake.last_date("FX.GBPUSD")
    since = max(start, ECB_START)
    if last:
        since = max(since, last - timedelta(days=10))
    usd = _get(http, "USD", since)
    gbp = _get(http, "GBP", since)
    both = pd.concat([usd.rename("usd"), gbp.rename("gbp")], axis=1).dropna()
    gbpusd = both["usd"] / both["gbp"]
    frames = [pd.DataFrame({"series_code": "FX.USDEUR", "obs_date": usd.index, "value": usd.values}),
              pd.DataFrame({"series_code": "FX.GBPEUR", "obs_date": gbp.index, "value": gbp.values}),
              pd.DataFrame({"series_code": "FX.GBPUSD", "obs_date": gbpusd.index, "value": gbpusd.round(6).values})]
    n = lake.write_daily(pd.concat(frames, ignore_index=True))
    log.info("ECB FX: %d rows (%s -> %s)", n, since, both.index.max().date() if len(both) else "-")
    return n


def probe(http):
    s = _get(http, "GBP", date.today() - timedelta(days=14))
    if s.empty:
        return "empty", "no GBP rates in the last 14 days"
    return "ok", f"GBP per EUR on {s.index.max().date()} = {s.iloc[-1]}"
