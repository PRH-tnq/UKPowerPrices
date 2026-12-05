"""IEA World Energy Outlook, Annex A free dataset (World): global context for the long-term view.

Save the CSV ("WEO<year>_AnnexA_Free_Dataset_World.csv", from the WEO page: "Download the free dataset") in
data/inbox/manual and click Update all data. A new edition is published each October/November.

What is kept: world energy demand by fuel, gas burned for power, electricity generation by source, installed
capacity (solar, wind, batteries, nuclear, gas), the CO2 intensity of electricity, CO2 and GDP, for history (2010,
2024, 2025) and three scenarios to 2050: Current Policies (CPS), Stated Policies (STEPS) and Net Zero by 2050 (NZE).
Each scenario row set carries the history too, so a scenario reads 2010 -> 2050.

Stored as a table (data/lake/iea/weo.parquet), not as daily series: projections must never enter the correlation
panel as if they were observations (same rule as NESO FES). It is shown in the report as world context and is not
an input to the price model: the free dataset is world-only and has no prices.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path

import pandas as pd

from ..runlog import log

SCENARIOS = {"Current Policies Scenario": "CPS", "Stated Policies Scenario": "STEPS",
             "Net Zero Emissions by 2050 Scenario": "NZE"}
# (category, product, flow) -> (item key, name); the unit comes from the file
ITEMS = {
    ("Energy", "Total", "Total energy supply"): ("TES.TOTAL", "World energy demand (total energy supply)"),
    ("Energy", "Natural gas", "Total energy supply"): ("TES.GAS", "World natural gas demand"),
    ("Energy", "Oil", "Total energy supply"): ("TES.OIL", "World oil demand"),
    ("Energy", "Coal", "Total energy supply"): ("TES.COAL", "World coal demand"),
    ("Energy", "Renewables", "Total energy supply"): ("TES.RENEW", "World renewable energy supply"),
    ("Energy", "Natural gas: unabated", "Power sector inputs"): ("POWER.GAS", "World gas burned for power"),
    ("Energy", "Total", "Electricity generation"): ("GEN.TOTAL", "World electricity generation"),
    ("Energy", "Renewables", "Electricity generation"): ("GEN.RENEW", "World renewable generation"),
    ("Energy", "Solar PV", "Electricity generation"): ("GEN.SOLAR", "World solar PV generation"),
    ("Energy", "Wind", "Electricity generation"): ("GEN.WIND", "World wind generation"),
    ("Energy", "Nuclear", "Electricity generation"): ("GEN.NUCLEAR", "World nuclear generation"),
    ("Energy", "Natural gas: unabated", "Electricity generation"): ("GEN.GAS", "World gas-fired generation"),
    ("Energy", "Coal: unabated", "Electricity generation"): ("GEN.COAL", "World coal-fired generation"),
    ("Energy", "Hydro", "Electricity generation"): ("GEN.HYDRO", "World hydro generation"),
    ("Capacity: installed", "Total", "Electrical capacity"): ("CAP.TOTAL", "World power capacity"),
    ("Capacity: installed", "Solar PV", "Electrical capacity"): ("CAP.SOLAR", "World solar PV capacity"),
    ("Capacity: installed", "Wind", "Electrical capacity"): ("CAP.WIND", "World wind capacity"),
    ("Capacity: installed", "Battery storage", "Electrical capacity"): ("CAP.BATTERY", "World battery storage capacity"),
    ("Capacity: installed", "Nuclear", "Electrical capacity"): ("CAP.NUCLEAR", "World nuclear capacity"),
    ("Capacity: installed", "Natural gas: unabated", "Electrical capacity"): ("CAP.GAS", "World gas power capacity"),
    ("CO2 total intensity", "Electricity", "Electricity generation"): ("CO2.POWER_INTENSITY", "CO2 intensity of world electricity"),
    ("CO2 total", "Total", "Total energy supply"): ("CO2.TOTAL", "World energy CO2 emissions"),
    ("Economic indicators", "Total", "Gross domestic product"): ("GDP", "World GDP"),
}
COLUMNS = ["edition", "scenario", "item", "name", "unit", "year", "value"]
PUBLISHED = (11, 15)            # a new edition is expected by mid-November


def table_path(lake) -> Path:
    return Path(lake.root) / "iea" / "weo.parquet"


def parse(path: Path) -> pd.DataFrame:
    d = pd.read_csv(path)
    d.columns = [c.strip().upper() for c in d.columns]
    need = {"SCENARIO", "CATEGORY", "PRODUCT", "FLOW", "UNIT", "REGION", "YEAR", "VALUE"}
    if not need <= set(d.columns):
        raise ValueError(f"{path.name}: not a WEO Annex A dataset (columns {sorted(d.columns)})")
    d = d[d["REGION"].astype(str).str.strip().str.lower() == "world"]
    pub = str(d["PUBLICATION"].iloc[0]) if "PUBLICATION" in d and len(d) else path.name
    m = re.search(r"(20\d\d)", pub) or re.search(r"(20\d\d)", path.name)
    edition = int(m.group(1)) if m else date.today().year
    key = list(zip(d["CATEGORY"], d["PRODUCT"], d["FLOW"]))
    d = d.assign(_k=key)
    d = d[d["_k"].isin(ITEMS)]
    d["item"] = d["_k"].map(lambda k: ITEMS[k][0])
    d["name"] = d["_k"].map(lambda k: ITEMS[k][1])
    d["value"] = pd.to_numeric(d["VALUE"], errors="coerce")
    d["year"] = pd.to_numeric(d["YEAR"], errors="coerce").astype("Int64")
    d = d.dropna(subset=["value", "year"])
    hist = d[d["SCENARIO"] == "Historical"]
    out = []
    for long, code in SCENARIOS.items():
        sc = d[d["SCENARIO"] == long]
        if sc.empty:
            continue
        both = pd.concat([hist, sc]).drop_duplicates(["item", "year"], keep="last")
        out.append(both.assign(scenario=code))
    if not out:
        raise ValueError(f"{path.name}: none of the expected WEO items found")
    t = pd.concat(out, ignore_index=True).assign(edition=edition, unit=lambda x: x["UNIT"].astype(str))
    t["year"] = t["year"].astype(int)
    return t[COLUMNS].sort_values(["scenario", "item", "year"]).reset_index(drop=True)


def import_inbox(lake, cfg) -> int:
    """Read the newest WEO Annex A file in inbox/manual (once per file version); it replaces the stored edition."""
    folder = Path(cfg.inbox_dir) / "manual"
    if not folder.exists():
        return 0
    files = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith("~$")
             and re.search(r"weo.*annex.*\.csv$", p.name, re.I)]
    if not files:
        return 0
    st = lake.state()
    seen = st.get("iea_weo_files", {})
    tables = []
    for p in files:
        h = hashlib.sha1(p.read_bytes()).hexdigest()
        tables.append((parse(p), p, h))
    tables.sort(key=lambda x: (int(x[0]["edition"].iloc[0]), x[1].stat().st_mtime))
    t, p, h = tables[-1]
    if seen.get(p.name) == h and table_path(lake).exists():
        return 0
    table_path(lake).parent.mkdir(parents=True, exist_ok=True)
    t.to_parquet(table_path(lake), index=False)
    seen[p.name] = h
    st = lake.state()
    st["iea_weo_files"] = seen
    st["iea_weo_edition"] = int(t["edition"].iloc[0])
    st["iea_weo_pending"] = True
    lake.save_state(st)
    g = t[(t["item"] == "TES.GAS")].pivot_table(index="year", columns="scenario", values="value")
    msg = ", ".join(f"{s} {g.loc[2035, s]:.0f}" for s in ("CPS", "STEPS", "NZE") if 2035 in g.index and s in g)
    log.info("IEA WEO %d: %d values, %d items, 3 scenarios from %s (world gas demand 2035, EJ: %s)",
             t["edition"].iloc[0], len(t), t["item"].nunique(), p.name, msg)
    return len(t)


def read(lake) -> pd.DataFrame:
    p = table_path(lake)
    return pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=COLUMNS)


def reminder(lake, today: date | None = None) -> dict | None:
    """A new edition is due each year by mid-November; only once a WEO file has been loaded at least once."""
    today = today or date.today()
    have = lake.state().get("iea_weo_edition")
    if not have:
        return None
    due = today.year if (today.month, today.day) >= PUBLISHED else today.year - 1
    if int(have) >= due:
        return None
    return {"key": "iea_weo", "due": f"{due}-11-15", "have": str(have),
            "title": f"IEA World Energy Outlook {due} dataset",
            "message": f"The IEA publishes the World Energy Outlook each autumn. From its page, download the free "
                       f"Annex A dataset (World, CSV), save it in data\\inbox\\manual and click Update all data. "
                       f"The report's world context uses the {have} edition until then."}
