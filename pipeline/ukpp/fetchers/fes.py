"""NESO Future Energy Scenarios: annual GB electricity demand by pathway (table ED1), free, NESO Open Data Licence.

FES sets out how demand could grow with heat pumps, electric vehicles, hydrogen and data centres. The forecast uses
it in place of a flat demand growth rate: demand in a future year = today's demand profile x (FES demand that year
/ FES demand this year). The newest ED1 table is found with the NESO data portal's CKAN API:

    https://api.neso.energy/api/3/action/package_search?q=ED1 electricity demand summary

Stored in data/lake/fes/ed1.parquet: pathway, year, twh (annual system demand), table (the file used). Not a daily
series: these are projections, and they must never enter the correlation panel as if they were observations.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import pandas as pd

from ..runlog import log

SEARCH = "https://api.neso.energy/api/3/action/package_search"


def latest_url(http) -> str:
    js = http.get(SEARCH, params={"q": "electricity demand summary ED1", "rows": 20}, timeout=60)
    cands = []
    for pkg in js.get("result", {}).get("results", []):
        for r in pkg.get("resources", []):
            u = str(r.get("url", ""))
            name = (str(r.get("name", "")) + " " + u).lower()
            if u.lower().endswith(".csv") and "ed1" in name:
                yr = max([int(y) for y in re.findall(r"20\d\d", name)] or [0])
                cands.append((yr, str(r.get("last_modified") or r.get("created") or ""), u))
    if not cands:
        raise ValueError("FES: no ED1 table found on the NESO data portal")
    return sorted(cands)[-1][2]


def parse(content: bytes) -> pd.DataFrame:
    """Rows of annual total system demand per pathway -> long table (pathway, year, twh)."""
    df = pd.read_csv(io.BytesIO(content))
    cols = {c.lower().strip(): c for c in df.columns}
    item = next((cols[c] for c in cols if "data item" in c or c == "item"), None)
    path = next((cols[c] for c in cols if "pathway" in c or "scenario" in c), None)
    unit = next((cols[c] for c in cols if c == "unit" or c == "units"), None)
    kind = next((cols[c] for c in cols if "annual" in c or "peak" in c), None)
    years = [c for c in df.columns if re.fullmatch(r"\s*(20\d\d)\s*", str(c))]
    if not (item and path and years):
        raise ValueError(f"FES: unexpected columns {list(df.columns)[:12]}")
    d = df.copy()
    txt = d[item].fillna("").astype(str).str.lower()
    ok = txt.str.contains("demand") & txt.str.contains("total")
    if kind:
        ok &= d[kind].fillna("").astype(str).str.lower().str.contains("annual")
    if unit:
        ok &= d[unit].fillna("").astype(str).str.lower().str.contains("wh")
    d = d[ok]
    if d.empty:
        raise ValueError("FES: no annual total demand rows")
    # prefer the GB system demand total; else the first total per pathway
    d = d.assign(_pref=d[item].fillna("").astype(str).str.lower().str.contains("system demand").astype(int))
    d = d.sort_values("_pref", ascending=False).drop_duplicates(path)
    out = d.melt(id_vars=[path] + ([unit] if unit else []), value_vars=years, var_name="year", value_name="v")
    out["year"] = out["year"].fillna("").astype(str).str.strip().astype(int)
    out["v"] = pd.to_numeric(out["v"].fillna("").astype(str).str.replace(",", ""), errors="coerce")
    u = out[unit].fillna("").astype(str).str.lower() if unit else pd.Series("twh", index=out.index)
    out["twh"] = out["v"] / u.map(lambda x: 1e3 if x.strip().startswith("gwh") else 1e6 if x.strip().startswith("mwh") else 1.0)
    out = out.rename(columns={path: "pathway"})[["pathway", "year", "twh"]].dropna()
    if not out["twh"].between(100, 1500).all():
        raise ValueError("FES: demand values outside 100-1,500 TWh; check the units")
    return out.sort_values(["pathway", "year"]).reset_index(drop=True)


def fetch(http, lake) -> int:
    url = latest_url(http)
    t = parse(http.get(url, as_json=False, timeout=120)).assign(table=url.rsplit("/", 1)[-1])
    d = Path(lake.root) / "fes"
    d.mkdir(parents=True, exist_ok=True)
    t.to_parquet(d / "ed1.parquet", index=False)
    log.info("FES: %d pathways (%s) %d-%d from %s", t["pathway"].nunique(), ", ".join(sorted(t["pathway"].unique())),
             t["year"].min(), t["year"].max(), t["table"].iloc[0])
    return len(t)


def read(lake) -> pd.DataFrame | None:
    p = Path(lake.root) / "fes" / "ed1.parquet"
    return pd.read_parquet(p) if p.exists() else None


def demand_index(lake, months: pd.DatetimeIndex, pathway: str = "median") -> tuple[pd.Series | None, str]:
    """Demand multiplier per month relative to the first month's year (1.0 then), interpolated between years.
    `pathway` = a FES pathway name, or "median" (the median of the pathways each year)."""
    t = read(lake)
    if t is None or t.empty:
        return None, "no FES table: flat demand growth used"
    if pathway.lower() == "median":
        s = t.groupby("year")["twh"].median()
        label = f"median of FES pathways ({t['table'].iloc[0]})"
    else:
        m = t[t["pathway"].str.lower() == pathway.lower()]
        if m.empty:
            return None, f"FES pathway {pathway!r} not found ({', '.join(sorted(t['pathway'].unique()))})"
        s = m.set_index("year")["twh"]
        label = f"FES {m['pathway'].iloc[0]} ({t['table'].iloc[0]})"
    y0 = months[0].year
    if y0 not in s.index and not (s.index.min() <= y0 <= s.index.max()):
        return None, "FES table does not cover the forecast start year"
    mid = pd.to_datetime([f"{y}-07-01" for y in s.index])
    ser = pd.Series(s.values, index=mid)
    full = ser.reindex(ser.index.union(months)).interpolate(method="time").ffill().bfill().reindex(months)
    base = float(pd.Series(s.values, index=s.index).reindex([y0]).interpolate().iloc[0]) if y0 in s.index else float(full.iloc[0])
    return full / base, label
