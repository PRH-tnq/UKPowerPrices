"""DESNZ solar photovoltaics deployment (Energy Trends 6.3): all GB solar capacity by month, rooftops included.

REPD lists only schemes of about 150 kW and over, so it misses around 8 GW of rooftop and small solar. This monthly
official series (MW, cumulative, UK, from 2010) gives the whole fleet. The workbook's link changes every month;
it is found through the data.gov.uk catalogue (CKAN API, free, no key):

    https://ckan.publishing.service.gov.uk/api/3/action/package_show?id=solar-photovoltaics-deployment

Stored as UK.DESNZ.SOLAR.CAP (MW, first of each month). Used by the forecast: the low-carbon output per MW of solar
is measured against this total, and rooftop growth continues at its recent pace beside the REPD pipeline.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import numpy as np
import pandas as pd

from ..runlog import log

PACKAGE = "https://ckan.publishing.service.gov.uk/api/3/action/package_show"
DATASET = "solar-photovoltaics-deployment"
CODE = "UK.DESNZ.SOLAR.CAP"


def latest_url(http) -> str:
    js = http.get(PACKAGE, params={"id": DATASET}, timeout=60)
    res = [r for r in js.get("result", {}).get("resources", [])
           if str(r.get("url", "")).lower().endswith((".xlsx", ".xls", ".ods"))]
    if not res:
        raise ValueError("DESNZ solar: no workbook in the catalogue entry")
    res.sort(key=lambda r: str(r.get("last_modified") or r.get("created") or ""), reverse=True)
    return res[0]["url"]


def _to_month(v):
    if isinstance(v, (pd.Timestamp, np.datetime64)) or hasattr(v, "year"):
        try:
            return pd.Timestamp(v).to_period("M").to_timestamp()
        except Exception:
            return None
    s = re.sub(r"\s+", " ", str(v or "")).strip()          # headers like "Jan \n2010"
    if not s or not re.search(r"(19|20)\d\d", s):
        return None
    s = re.sub(r"[*\[\]]|\(.*?\)|note.*$", "", s, flags=re.I).strip()
    for fmt in ("%B %Y", "%b %Y", "%Y %B", "%Y %b", "%b-%y", "%B-%y", "%Y-%m", "%m/%Y"):
        try:
            return pd.to_datetime(s, format=fmt).to_period("M").to_timestamp()
        except Exception:
            continue
    return None


def _candidates(df: pd.DataFrame):
    """(header text, monthly series) for every numeric column that sits beside a column of months."""
    months = df.apply(lambda col: col.map(_to_month))
    for dc in months.columns:
        m = months[dc]
        if m.notna().sum() < 24:
            continue
        first = m.first_valid_index()
        hdr = df.loc[:first].map(lambda v: "" if pd.isna(v) else str(v))
        for vc in df.columns:
            if vc == dc:
                continue
            v = pd.to_numeric(df[vc].map(lambda x: str(x).replace(",", "") if isinstance(x, str) else x), errors="coerce")
            s = pd.Series(v.values, index=m.values).dropna()
            s = s[s.index.notna()]
            s = s[~s.index.duplicated(keep="last")].sort_index()
            if len(s) >= 24:
                yield " ".join(hdr[vc].tolist()).lower(), s


def parse_energy_trends(sheets: dict, region: str = "GB") -> pd.Series | None:
    """The published layout (Energy Trends 6.3, 2026): sheet 'Table_1_by_Capacity', months across one header row,
    a block 'CUMULATIVE CAPACITY (MW)' with GB / NI / UK sections by size band, each ending in a 'TOTAL' row, then a
    block 'CUMULATIVE COUNT' (numbers of installations, never used). Returns the `region` TOTAL capacity row."""
    for name, df in sheets.items():
        if not str(name).lower().startswith("table_1"):
            continue
        lab = df.iloc[:, 0].map(lambda v: re.sub(r"\s+", " ", str(v)).strip().upper() if pd.notna(v) else "")
        head = [i for i, t in enumerate(lab) if t.startswith("CUMULATIVE CAPACITY")]
        if not head:
            continue
        h = head[0]
        stop = next((i for i, t in enumerate(lab) if i > h and t.startswith("CUMULATIVE") and "CAPACITY" not in t), len(df))
        sec = next((i for i in range(h, stop) if lab.iloc[i] == region.upper()), None)
        if sec is None:
            continue
        tot = next((i for i in range(sec, stop) if lab.iloc[i] == "TOTAL"), None)
        if tot is None:
            continue
        months = df.iloc[h, 1:].map(_to_month)
        v = pd.to_numeric(df.iloc[tot, 1:], errors="coerce")
        s = pd.Series(v.values, index=months.values).dropna()
        s = s[s.index.notna()]
        s = s[~s.index.duplicated(keep="last")].sort_index()
        if len(s) >= 24 and 1_000 <= s.iloc[-1] <= 200_000:
            log.info("DESNZ solar: sheet %r, %s total capacity row", name, region)
            return s
    return None


def parse(content: bytes) -> pd.Series:
    """Monthly cumulative total capacity (MW) for GB. First the published layout (parse_energy_trends); failing
    that, any layout: months down a column or across a row, in any
    sheet. Columns about numbers of installations or shares are skipped; of the rest, a plausible cumulative series
    (rising, latest 1-200 GW) is kept, preferring a header that says total, then the largest (the total of the
    size bands is the largest of them)."""
    sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, header=None)
    known = parse_energy_trends(sheets)
    if known is not None:
        return known.astype(float)
    found = []
    for name, raw in sheets.items():
        raw = raw.dropna(how="all").dropna(axis=1, how="all")
        if raw.shape[0] < 2 or raw.shape[1] < 2:
            continue
        for df in (raw, raw.T.reset_index(drop=True)):
            df.columns = range(df.shape[1])
            if df.shape[0] < 24:
                continue
            for head, s in _candidates(df):
                if any(w in head for w in ("number", "count", "installation", "share", "%", "per cent", "percent")):
                    continue
                if "gw" in head and "mw" not in head:
                    s = s * 1000
                if not (1_000 <= s.iloc[-1] <= 200_000) or s.diff().lt(-0.05 * s.abs()).mean() > 0.1:
                    continue
                score = (2 if "total" in head else 0) + (1 if any(w in head for w in ("capacity", "mw", "cumulative")) else 0)
                found.append((score, float(s.iloc[-1]), len(s), name, head[:80], s))
    if not found:
        raise ValueError("DESNZ solar: no monthly total-capacity column found in the workbook")
    found.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    best = found[0]
    log.info("DESNZ solar: using sheet %r, column %r", best[3], best[4])
    return best[5].astype(float)


def fetch(http, lake) -> int:
    url = latest_url(http)
    raw = http.get(url, as_json=False, timeout=120)
    # keep the workbook beside the data: if its layout changes, the file is there to look at
    keep = Path(lake.root).parent / "cache" / "desnz_solar_latest.xlsx"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_bytes(raw)
    s = parse(raw)
    n = lake.write_daily(pd.DataFrame({"series_code": CODE, "obs_date": s.index, "value": s.values}))
    log.info("DESNZ solar: %d months to %s (latest %.0f MW) from %s", n, s.index.max().date(), s.iloc[-1], url.rsplit("/", 1)[-1])
    return n
