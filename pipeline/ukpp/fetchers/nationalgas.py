"""National Gas Transmission Data Portal REST API (free, no key).

    POST https://api.nationalgas.com/operationaldata/v1/publications/gasday
         {"fromDate": "2024-03-01", "toDate": "2024-03-30", "publicationIds": ["PUBOB…"], "latestValue": "Y"}
    GET  https://api.nationalgas.com/operationaldata/v1/publications/catalogue

Publication ids are looked up by name in the catalogue (cached for a week), so a renumbered id does not
break the fetch. Each wanted series lists the name patterns it accepts; `python -m ukpp probe` shows which
catalogue entry each one matched. Values are per gas day (05:00/06:00 to the next morning).

Series:
    UK.GAS.SAP            System Average Price, actual day (p/kWh in the API, stored as p/therm like the ONS file)
    UK.GAS.SMP.BUY/SELL   System Marginal Buy / Sell prices (p/therm)
    UK.GAS.DEMAND.NTS     NTS demand, actual (GWh/d)
    UK.GAS.BURN.POWER     gas delivered to NTS-connected power stations (GWh/d)
    UK.GAS.SUPPLY.LNG     LNG importation into the NTS (GWh/d)
    UK.GAS.STORAGE.OUT    gas entering the NTS from storage (GWh/d)
    UK.GAS.STORAGE.IN     gas leaving the NTS into storage (GWh/d)
    UK.GAS.IC.IN / IC.OUT interconnector entry (imports) / exit (exports) (GWh/d)
    UK.GAS.SUPPLY.LANGELED  Norwegian gas through Langeled into Easington (GWh/d)
    UK.GAS.SUPPLY.BEACH   North Sea beach supply including Norway (GWh/d, from mcm at a typical calorific value)
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .. import registry
from ..runlog import log

BASE = "https://api.nationalgas.com/operationaldata/v1"
KWH_PER_THERM = 29.3071
CHUNK_DAYS = 366

# code: (name, unit, category, [name regexes, best first], note); units are converted from the catalogue's unit
WANTED = {
    "UK.GAS.SAP": ("GB gas price (System Average Price, SAP)", "p/therm", "gas_price",
                   [r"^SAP,\s*Actual Day$", r"System Average Price.*Actual Day", r"^SAP\b(?!.*(7|seven|forecast))"],
                   "p_per_kwh_to_p_per_therm"),
    "UK.GAS.SMP.BUY": ("GB gas System Marginal Buy Price", "p/therm", "gas_price",
                       [r"^SMP Buy,\s*Actual Day$", r"System Marginal Buy Price"], "p_per_kwh_to_p_per_therm"),
    "UK.GAS.SMP.SELL": ("GB gas System Marginal Sell Price", "p/therm", "gas_price",
                        [r"^SMP Sell,\s*Actual Day$", r"System Marginal Sell Price"], "p_per_kwh_to_p_per_therm"),
    "UK.GAS.DEMAND.NTS": ("GB gas demand, NTS actual", "GWh/d", "gas_flow",
                          [r"^Demand Actual,\s*NTS,\s*D\+1$", r"^Demand Actual,\s*NTS"], "kwh_to_gwh"),
    "UK.GAS.BURN.POWER": ("GB gas to NTS power stations", "GWh/d", "gas_flow",
                          [r"^Allocations,\s*Energy,\s*NTS Powerstations Total,?\s*D\+2$"], "kwh_to_gwh"),
    "UK.GAS.SUPPLY.LNG": ("GB LNG importation into the NTS", "GWh/d", "gas_flow",
                          [r"^Allocations,\s*Energy,\s*LNG Importation Total,?\s*D\+2$"], "kwh_to_gwh"),
    "UK.GAS.STORAGE.OUT": ("GB gas from storage into the NTS", "GWh/d", "gas_flow",
                           [r"^Allocations,\s*Energy,\s*Storage Entry Total,?\s*D\+2$"], "kwh_to_gwh"),
    "UK.GAS.STORAGE.IN": ("GB gas from the NTS into storage", "GWh/d", "gas_flow",
                          [r"^Allocations,\s*Energy,\s*Storage Exit Total,?\s*D\+2$"], "kwh_to_gwh"),
    "UK.GAS.IC.IN": ("GB gas interconnector imports", "GWh/d", "gas_flow",
                     [r"^Allocations,\s*Energy,\s*Interconnector Entry Total,?\s*D\+2$"], "kwh_to_gwh"),
    "UK.GAS.IC.OUT": ("GB gas interconnector exports", "GWh/d", "gas_flow",
                      [r"^Allocations,\s*Energy,\s*Interconnector Exit Total,?\s*D\+2$"], "kwh_to_gwh"),
    # Norwegian supply: Langeled (Nyhamna -> Easington) carries only Norwegian gas; "beach including Norway" is all
    # North Sea pipeline supply. Outages at Norwegian fields and processing plants show in both the next day.
    "UK.GAS.SUPPLY.LANGELED": ("GB gas entry from Norway via Langeled (Easington)", "GWh/d", "gas_flow",
                               [r"^System Entry Energy,\s*Easington-Langeled,\s*D\+1$"], "kwh_to_gwh"),
    "UK.GAS.SUPPLY.BEACH": ("GB gas beach supply including Norway", "GWh/d", "gas_flow",
                            [r"^Beach Including Norway\s*-\s*Daily Flow$"], "mcm_to_gwh"),
}
# The REST API keeps about five years (data from early 2021 in Dec 2026); older SAP comes from the ONS file.
HISTORY_START = date(2019, 1, 1)
# words to search for when a series is not matched, so the probe can show the nearest catalogue names
HINTS = {"UK.GAS.SAP": r"\bSAP\b|system average", "UK.GAS.SMP.BUY": r"SMP|marginal buy",
         "UK.GAS.SMP.SELL": r"SMP|marginal sell", "UK.GAS.DEMAND.NTS": r"demand.*NTS|NTS.*demand",
         "UK.GAS.BURN.POWER": r"power ?station", "UK.GAS.SUPPLY.LNG": r"LNG Importation",
         "UK.GAS.STORAGE.OUT": r"storage (entry|withdrawal)", "UK.GAS.STORAGE.IN": r"storage (exit|injection)",
         "UK.GAS.IC.IN": r"interconnector entry", "UK.GAS.IC.OUT": r"interconnector exit"}          # the API holds long histories; earlier requests return nothing


def _source(code: str) -> str:
    return "NGT_SAP" if code == "UK.GAS.SAP" else "NGT"


def define_all():
    for code, (name, unit, cat, _, _) in WANTED.items():
        registry.define_series(code, name, cat, unit, _source(code), region_code="GBR", fill_method="ffill_limited",
                               agg_method="mean" if cat == "gas_price" else "sum")


# ---------------------------------------------------------------- catalogue
def catalogue(http, cache_dir: Path | None) -> list[dict]:
    path = Path(cache_dir) / "nationalgas_catalogue.json" if cache_dir else None
    if path and path.exists() and time.time() - path.stat().st_mtime < 7 * 86400:
        return json.loads(path.read_text(encoding="utf-8"))
    js = http.get(f"{BASE}/publications/catalogue", timeout=180)
    rows = entries(js)
    if path and rows:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def entries(js) -> list[dict]:
    """Every publication in the catalogue, however deeply nested.

    The live catalogue is {catalogueVersion, meta, data: [{name, subCategory: [{name, catalogueEntries: [...]}]}]};
    walking the whole tree keeps this working if National Gas regroups it.
    """
    out, stack = [], [js]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            if node.get("publicationId"):
                out.append({"id": node["publicationId"], "name": (node.get("name") or node.get("publicationName") or "").strip(),
                            "unit": node.get("unitOfMeasure"), "status": node.get("status")})
            stack.extend(v for v in node.values() if isinstance(v, (list, dict)))
    return out


def match(cat: list[dict]) -> dict[str, dict]:
    """code -> catalogue row, taking the first pattern (in order of preference) that matches a live entry."""
    live = [r for r in cat if r["id"] and r["name"] and str(r.get("status") or "").lower() not in ("retired", "inactive")]
    out = {}
    for code, (_, _, _, patterns, _) in WANTED.items():
        for pat in patterns:
            rx = re.compile(pat, re.I)
            hits = [r for r in live if rx.search(r["name"])]
            if hits:
                out[code] = sorted(hits, key=lambda r: len(r["name"]))[0]
                break
    return out


# ---------------------------------------------------------------- data
def factor(code: str, unit: str | None) -> float:
    """Multiplier from the catalogue's unit to the series unit (p/therm for prices, GWh/d for flows)."""
    u = (unit or "").lower().replace(" ", "")
    if WANTED[code][2] == "gas_price":
        if "therm" in u:
            return 1.0
        return KWH_PER_THERM                       # p/kWh, the unit SAP/SMP have used since 2019 (and the default)
    if "gwh" in u:
        return 1.0
    if "mwh" in u:
        return 1e-3
    if "mcm" in u or "scm" in u or "m3" in u:      # mcm, mscm (million standard cubic metres)
        return 10.97                               # GWh per mcm at a typical GB calorific value (39.5 MJ/m3; varies ~2%)
    return 1e-6                                    # kWh, the unit of the allocation publications


def parse(js, id_to_code: dict[str, str], factors: dict[str, float] | None = None) -> pd.DataFrame:
    """Response: [{publicationId, publicationName, publications: [{applicableFor, value, …}]}]."""
    rows = []
    for item in js if isinstance(js, list) else []:
        code = id_to_code.get(item.get("publicationId"))
        if not code:
            continue
        for p in item.get("publications") or []:
            day = p.get("applicableFor") or p.get("applicableAt")
            rows.append((code, str(day)[:10], p.get("value"), p.get("generatedTimeStamp") or p.get("applicableAt") or ""))
    if not rows:
        return pd.DataFrame(columns=["series_code", "obs_date", "value"])
    df = pd.DataFrame(rows, columns=["series_code", "obs_date", "value", "stamp"])
    df["obs_date"] = pd.to_datetime(df["obs_date"], format="%Y-%m-%d", errors="coerce")
    df["value"] = pd.to_numeric(df["value"], errors="coerce").astype(float)   # whole-number kWh would parse as int
    df = df.dropna(subset=["obs_date", "value"]).sort_values("stamp")
    df = df.drop_duplicates(["series_code", "obs_date"], keep="last")        # latest revision wins
    for code in df["series_code"].unique():
        f = (factors or {}).get(code, factor(code, None))
        df.loc[df["series_code"] == code, "value"] *= f
    return df[["series_code", "obs_date", "value"]]


def _request(http, ids: list[str], d0: date, d1: date):
    return http.post_json(f"{BASE}/publications/gasday",
                          {"fromDate": d0.isoformat(), "toDate": d1.isoformat(), "publicationIds": ids, "latestValue": "Y"})


def fetch(http, lake, cfg, start: date, end: date) -> int:
    define_all()
    found = match(catalogue(http, cfg.cache_dir))
    for code in WANTED:
        if code not in found:
            log.warning("National Gas: no catalogue entry matched %s — run `python -m ukpp probe` and report", code)
    total = 0
    for code, entry in found.items():
        last = lake.last_date(code)
        since = max(start, HISTORY_START)
        if last:
            since = max(since, last - timedelta(days=7))                # allocations are revised for a few days
        n_code, d0 = 0, since
        while d0 <= end:
            d1 = min(end, d0 + timedelta(days=CHUNK_DAYS - 1))
            try:
                df = parse(_request(http, [entry["id"]], d0, d1), {entry["id"]: code},
                           {code: factor(code, entry.get("unit"))})
            except Exception as e:                                       # one bad year must not stop the rest
                log.warning("National Gas %s %s..%s: %s", code, d0, d1, str(e)[:160])
                df = None
            if df is not None and len(df):
                n_code += lake.write_daily(df)
            d0 = d1 + timedelta(days=1)
        log.info("National Gas %-20s %-12s %6d rows  [%s, %s]", code, entry["id"], n_code, entry["name"][:70],
                 entry.get("unit"))
        total += n_code
    return total


def probe(http, cfg):
    cat = catalogue(http, None)
    found = match(cat)
    lines = [f"catalogue {len(cat)} entries; matched {len(found)}/{len(WANTED)}"]
    for code in WANTED:
        e = found.get(code)
        lines.append(f"    {code:<20} " + (f"{e['id']:<12} {e['name'][:70]} [{e.get('unit')}]" if e else "NOT FOUND"))
        if not e:
            rx = re.compile(HINTS[code], re.I)
            near = sorted({r["name"] for r in cat if rx.search(r["name"])}, key=len)[:4]
            lines += [f"        nearest: {n[:90]}" for n in near] or ["        nearest: none"]
    if "UK.GAS.SAP" in found:
        e = found["UK.GAS.SAP"]
        df = parse(_request(http, [e["id"]], date.today() - timedelta(days=10), date.today()), {e["id"]: "UK.GAS.SAP"},
                   {"UK.GAS.SAP": factor("UK.GAS.SAP", e.get("unit"))})
        lines.append(f"    SAP last {df['obs_date'].max().date()} = {df['value'].iloc[-1]:.1f} p/therm" if len(df)
                     else "    SAP: no rows for the last 10 days")
    status = "ok" if len(found) == len(WANTED) else ("partial" if found else "error")
    return status, "\n".join(lines)
