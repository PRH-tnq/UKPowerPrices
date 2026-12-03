"""NESO Data Portal — Historic Demand Data (free, no key, NESO Open Data Licence).

One CSV per year from 2001 (half-hourly, MW): national demand, embedded (distribution-connected) wind and
solar output and capacity, pumped-storage pumping, the Scotland–England transfer and the NET flow on every
interconnector (positive = import into GB). Elexon's generation data only has imports, and only from
2016 in your lake, so this fills both gaps.

Resources are listed with the CKAN API:
    https://api.neso.energy/api/3/action/package_show?id=8f2fe0af-871c-488d-8bad-960426f24601
Past years are cached on disk; the current year's file is re-downloaded on each run.

Daily values are means of the half-hours (MW). The file for a day is published the following day, so the
analysis treats these values as known one day later (timing.py).
"""
from __future__ import annotations

import io
import re
from datetime import date

import pandas as pd

from .. import registry
from ..runlog import log
from .files import parse_dates

DATASET = "8f2fe0af-871c-488d-8bad-960426f24601"
PACKAGE_URL = "https://api.neso.energy/api/3/action/package_show"

# column -> (code, name, category)
COLUMNS = {
    "ND": ("UK.NESO.DEMAND.ND", "GB national demand (NESO)", "demand"),
    "TSD": ("UK.NESO.DEMAND.TSD", "GB transmission system demand (NESO)", "demand"),
    "EMBEDDED_WIND_GENERATION": ("UK.NESO.EMBEDDED.WIND", "GB embedded wind output (estimate)", "generation"),
    "EMBEDDED_WIND_CAPACITY": ("UK.NESO.EMBEDDED.WIND_CAP", "GB embedded wind capacity (estimate)", "capacity_gb"),
    "EMBEDDED_SOLAR_GENERATION": ("UK.NESO.EMBEDDED.SOLAR", "GB embedded solar output (estimate)", "generation"),
    "EMBEDDED_SOLAR_CAPACITY": ("UK.NESO.EMBEDDED.SOLAR_CAP", "GB embedded solar capacity (estimate)", "capacity_gb"),
    "PUMP_STORAGE_PUMPING": ("UK.NESO.PUMPING", "GB pumped-storage pumping demand", "demand"),
    "NON_BM_STOR": ("UK.NESO.NONBM_STOR", "GB non-BM short-term operating reserve", "generation"),
    "SCOTTISH_TRANSFER": ("UK.NESO.SCOTTISH_TRANSFER", "Scotland to England & Wales transfer", "generation"),
}
INTERCONNECTORS = {
    "IFA": "IFA (France)", "IFA2": "IFA2 (France)", "ELECLINK": "ElecLink (France)", "BRITNED": "BritNed (Netherlands)",
    "NEMO": "Nemo Link (Belgium)", "NSL": "North Sea Link (Norway)", "VIKING": "Viking Link (Denmark)",
    "MOYLE": "Moyle (Northern Ireland)", "EAST_WEST": "East–West (Ireland)", "GREENLINK": "Greenlink (Ireland)",
}


def _define(col: str) -> str | None:
    col = col.upper().strip()
    if col in COLUMNS:
        code, name, cat = COLUMNS[col]
    elif col.endswith("_FLOW"):
        key = col[:-5]
        code = f"UK.NESO.IC.{key}"
        name = f"GB net interconnector import, {INTERCONNECTORS.get(key, key.title())}"
        cat = "interconnector"
    else:
        return None
    registry.define_series(code, name, cat, "MW", "NESO", region_code="GBR", agg_method="mean",
                           fill_method="ffill" if cat == "capacity_gb" else "none")
    return code


def parse_csv(raw: bytes) -> pd.DataFrame:
    """Half-hourly CSV -> long daily means. Handles every year's date style (01-JAN-2001, 2025-01-01, 01/01/2026)."""
    df = pd.read_csv(io.BytesIO(raw), low_memory=False)
    df.columns = [str(c).strip().upper() for c in df.columns]
    if "SETTLEMENT_DATE" not in df.columns:
        raise ValueError(f"unexpected NESO columns: {list(df.columns)[:10]}")
    dates = parse_dates(df["SETTLEMENT_DATE"].astype(str).str.strip().str.title())
    df = df.assign(obs_date=dates.dt.normalize()).dropna(subset=["obs_date"])
    out = []
    for col in df.columns:
        if col in ("SETTLEMENT_DATE", "SETTLEMENT_PERIOD", "OBS_DATE"):
            continue
        code = _define(col)
        if code is None:
            continue
        v = pd.to_numeric(df[col], errors="coerce")
        daily = v.groupby(df["obs_date"]).mean().dropna()
        out.append(pd.DataFrame({"series_code": code, "obs_date": daily.index, "value": daily.round(1).values}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["series_code", "obs_date", "value"])


def resources(http) -> list[tuple[int, str]]:
    js = http.get(PACKAGE_URL, params={"id": DATASET}, timeout=60)
    res = (js.get("result") or {}).get("resources") or []
    out = []
    for r in res:
        url = r.get("url") or ""
        if not url.lower().endswith(".csv"):
            continue
        m = re.search(r"(20\d\d)", (r.get("name") or "") + " " + url)
        if m:
            out.append((int(m.group(1)), url))
    return sorted(set(out))


def fetch(http, lake, start: date) -> int:
    total = 0
    this_year = date.today().year
    for year, url in resources(http):
        if year < start.year:
            continue
        # past years rarely change: cache them; always refresh the current and previous year
        raw = http.get(url, as_json=False, cache=year < this_year - 1, timeout=180)
        df = parse_csv(raw)
        n = lake.write_daily(df)
        log.info("NESO demand %d: %d rows, %d series", year, n, df["series_code"].nunique() if n else 0)
        total += n
    return total


def probe(http):
    res = resources(http)
    if not res:
        return "error", "no CSV resources listed for the historic demand dataset"
    year, url = res[-1]
    df = parse_csv(http.get(url, as_json=False, timeout=120))
    if df.empty:
        return "empty", f"{year} file has no rows"
    last = df["obs_date"].max()
    nd = df[(df["series_code"] == "UK.NESO.DEMAND.ND") & (df["obs_date"] == last)]["value"]
    return "ok", (f"{len(res)} yearly files ({res[0][0]}–{year}); latest day {last.date()}, "
                  f"{df['series_code'].nunique()} series" + (f", national demand {nd.iloc[0]:.0f} MW" if len(nd) else ""))
