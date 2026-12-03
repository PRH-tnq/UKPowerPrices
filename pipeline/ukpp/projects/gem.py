"""Global Energy Monitor trackers (CC BY 4.0): the global project backbone.

Download each tracker's workbook from its "Download Data" page and put the .xlsx files in
data/inbox/gem/. Files are recognised by NAME before they are opened; anything that is not a
power or oil & gas project tracker (steel, cement, chemicals, coal mines, LNG carriers, finance,
ownership, methane...) is skipped with a log line, so a folder of mixed downloads is fine.

Recognised trackers (GEM's own filenames work as they are):
  solar, wind, hydropower, bioenergy, geothermal, nuclear, coal plant, oil & gas plant (GOGPT),
  oil & gas extraction (GOGET, with field reserves), gas infrastructure (LNG terminals, gas
  pipelines), oil infrastructure (oil/NGL pipelines), integrated power (GIPT; only used when the
  individual power trackers are absent, because it repeats them).

Every column the loader does not map is kept as a project attribute.
"""
from __future__ import annotations

import glob
import re
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from .. import registry
from ..runlog import log
from .normalise import (Collector, clean_str, continent_of, country_iso3, find_col, map_status, norm_col, num,
                        subregion_code)

# key -> (source code, filename patterns after normalisation: lower case, -/_ -> space)
TRACKERS = {
    "solar": ("GEM_SOLAR", ("solar power tracker",)),
    "wind": ("GEM_WIND", ("wind power tracker",)),
    "hydro": ("GEM_HYDRO", ("hydropower tracker",)),
    "bio": ("GEM_BIO", ("bioenergy power tracker",)),
    "geo": ("GEM_GEO", ("geothermal power tracker",)),
    "nuclear": ("GEM_NUCLEAR", ("nuclear power tracker",)),
    "coal": ("GEM_COAL", ("coal plant tracker",)),
    "ogpt": ("GEM_GOGPT", ("oil and gas plant tracker", "gogpt")),
    "goget": ("GEM_GOGET", ("oil and gas extraction tracker", "goget")),
    "lng": ("GEM_GGIT", ("ggit lng terminal", "lng terminals")),
    "gas_pipeline": ("GEM_GGIT", ("ggit gas pipeline", "gas pipelines")),
    "oil_pipeline": ("GEM_GGIT", ("goit oil", "oil ngl pipeline", "oil pipelines")),
    "gipt": ("GEM_GIPT", ("integrated power",)),
}
POWER_KEYS = {"solar", "wind", "hydro", "bio", "geo", "nuclear", "coal", "ogpt"}

# sheets that are never project data
SKIP_SHEET = re.compile(r"about|dictionary|column key|acronym|copyright|region|irp|distributed|"
                        r"reserves|production|project.level|readme|notes", re.I)

ID_SYN = ("GEM phase ID", "GEM unit/phase ID", "GEM unit ID", "Unit ID", "UnitID", "ProjectID", "TerminalID",
          "ComboID", "GEM location ID", "Tracker ID")
NAME_SYN = ("Project Name", "Plant name", "Unit Name", "TerminalName", "PipelineName", "Project name", "Field name")
PHASE_SYN = ("Phase Name", "Unit name", "UnitName", "SegmentName", "Train")
COUNTRY_SYN = ("Country/Area", "Country/area", "Country", "CountriesOrAreas", "Countries")
CAP_SYN = ("Capacity (MW)", "Unit Capacity (MW)", "Capacity MW")
START_SYN = ("Start year", "ActualStartYear", "StartYear1", "Production start year", "Commissioning Year",
             "Start date")
PLANNED_START_SYN = ("LatestPlannedStartYear",)
RETIRE_SYN = ("Retired year", "Retirement Year", "Retirement year", "StopYear", "Shutdown date")
FID_SYN = ("FID Year", "ActualFIDYear", "FIDYear", "FID year", "FID date")
CONSTR_SYN = ("Construction Start Date", "ConstructionYear", "Construction start year", "ConstructionStartYear")
ANNOUNCE_SYN = ("ProposalYear", "Announced year", "Announcement year", "Proposal year")
CANCEL_SYN = ("CancelledYear", "Cancelled year", "Cancellation Year")
DISCOVERY_SYN = ("Discovery year",)
COD_SYN = ("Commercial Operation Date",)
GRID_SYN = ("First Grid Connection",)
STATUS_SYN = ("Status",)
LAT_SYN, LON_SYN = ("Latitude",), ("Longitude",)
OPER_SYN = ("Operator", "Operator(s)")
OWNER_SYN = ("Owner", "Owner(s)", "Owners", "Parent", "Parent(s)")
REGION_SYN, SUBREG_SYN = ("Region", "Region 1", "StartRegion"), ("Subregion", "SubRegion", "Subregion 1", "StartSubRegion")
STATE_SYN = ("State/Province", "Subnational unit (province, state)", "Subnational unit", "State/Province 1",
             "StartState/Province")
CITY_SYN = ("City", "Local area (taluk, county)", "City 1")
WIKI_SYN = ("Wiki URL", "GEM.Wiki URL", "Wiki URL (field)", "Wiki")
TECH_SYN = ("Technology Type", "Technology", "Turbine/Engine Technology", "Reactor Type", "Combustion technology")
INSTALL_SYN = ("Installation Type",)
FUEL_SYN = ("Fuel", "Fuel type", "Fuel (combustion only)")
TYPE_SYN = ("Type",)
FACILITY_SYN = ("FacilityType",)
ONOFF_SYN = ("Onshore/Offshore",)

# per-tracker capacity column and unit when it is not "Capacity (MW)"
SPECIAL_CAPACITY = {"lng": ("CapacityinMtpa", "mtpa"), "gas_pipeline": ("CapacityBcm/y", "bcm/y"),
                    "oil_pipeline": ("CapacityBOEd", "boe/d")}

ALL_SYNS = (ID_SYN + NAME_SYN + PHASE_SYN + COUNTRY_SYN + CAP_SYN + START_SYN + PLANNED_START_SYN + RETIRE_SYN +
            FID_SYN + CONSTR_SYN + ANNOUNCE_SYN + CANCEL_SYN + DISCOVERY_SYN + COD_SYN + GRID_SYN + STATUS_SYN +
            LAT_SYN + LON_SYN + OPER_SYN + OWNER_SYN + REGION_SYN + SUBREG_SYN + STATE_SYN + CITY_SYN + WIKI_SYN)


def identify(path: Path) -> str | None:
    fn = re.sub(r"[-_]+", " ", path.name.lower())
    for key, (_, pats) in TRACKERS.items():
        if any(p in fn for p in pats):
            return key
    return None


def _country(raw) -> str | None:
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return None
    for part in re.split(r"[,;/]", str(raw)):
        iso = country_iso3(part.strip())
        if iso:
            return iso
    return None


def _tech_for(key: str, r: dict, c: dict, path: Path) -> tuple[str, str]:
    """(technology, onshore_offshore)."""
    t = str(r.get(c["tech"]) or "").lower() if c["tech"] else ""
    if key == "solar":
        return ("solar_thermal" if "thermal" in t or "csp" in t else "solar_pv"), "onshore"
    if key == "wind":
        inst = str(r.get(c["install"]) or "").lower() if c["install"] else ""
        return ("wind_offshore", "offshore") if "offshore" in inst else ("wind_onshore", "onshore" if inst else "unknown")
    if key == "hydro":
        return ("pumped_hydro" if "pump" in t else "hydro"), "onshore"
    if key in ("bio", "geo", "nuclear", "coal"):
        return {"bio": "bioenergy", "geo": "geothermal", "nuclear": "nuclear", "coal": "coal_power"}[key], "onshore"
    if key == "ogpt":
        f = str(r.get(c["fuel"]) or "").lower() if c["fuel"] else ""
        return ("oil_power" if ("oil" in f or "diesel" in f) and "gas" not in f else "gas_power"), "onshore"
    if key == "gipt":
        ty = str(r.get(c["type"]) or "").lower() if c["type"] else ""
        for k, v in (("solar", "solar_pv"), ("wind", "wind_onshore"), ("hydro", "hydro"), ("bio", "bioenergy"),
                     ("geotherm", "geothermal"), ("nuclear", "nuclear"), ("coal", "coal_power"),
                     ("oil", "gas_power"), ("gas", "gas_power")):
            if k in ty:
                if v == "wind_onshore" and "offshore" in t:
                    return "wind_offshore", "offshore"
                if v == "hydro" and "pump" in t:
                    return "pumped_hydro", "onshore"
                return v, "unknown"
        return "other", "unknown"
    if key == "goget":
        f = str(r.get(c["fuel"]) or "").lower() if c["fuel"] else ""
        tech = "oil_gas_field" if ("oil" in f and "gas" in f) else "gas_field" if "gas" in f else "oil_field"
        lv = str(r.get(c["onoff"]) or "").lower() if c["onoff"] else ""
        return tech, ("offshore" if "offshore" in lv else "onshore" if "onshore" in lv else "unknown")
    if key == "lng":
        v = str(r.get(c["facility"]) or "").lower() if c["facility"] else ""
        return ("lng_export" if "export" in v else "lng_import"), "unknown"
    if key == "gas_pipeline":
        return "gas_pipeline", "unknown"
    if key == "oil_pipeline":
        return "oil_pipeline", "unknown"
    return "other", "unknown"


# ---------------------------------------------------------------- reserves (GOGET field level)
OIL_TO_MMBBL = {"million bbl": 1.0, "mmbbl": 1.0, "million barrels": 1.0, "thousand bbl": 1e-3,
                "bbl": 1e-6, "barrels": 1e-6, "billion bbl": 1e3}
GAS_TO_BCM = {"million m³": 1e-3, "million m3": 1e-3, "mmcm": 1e-3, "billion m³": 1.0, "billion m3": 1.0,
              "bcm": 1.0, "bcf": 0.0283168, "billion cubic feet": 0.0283168, "tcf": 28.3168,
              "trillion cubic feet": 28.3168, "m³": 1e-9, "m3": 1e-9, "mmcf": 2.83168e-5, "million cubic feet": 2.83168e-5,
              "million m³/y": None}


# Reserve classes in order of preference. Anything not listed (volume/oil in place, EUR, ultimate
# recovery, contingent/prospective resources, geological reserves...) is not comparable with
# reported proved/2P reserves and is ignored.
RESERVE_CLASSES = [
    r"^remaining (recoverable )?reserves$", r"^2p reserves$", r"^prove[nd] reserves$", r"^1p reserves$",
    r"^(recoverable )?reserves$", r"^a \+ b1 \+ c1$", r"^proven extractable resources$",
    r"^estimated( reserves)?$",
]
OIL_FUELS = {"oil", "condensate", "crude oil and condensate", "oil and condensate", "ngl", "liquids", "crude oil"}
GAS_FUELS = {"gas", "associated gas", "sales gas", "coal seam gas", "natural gas", "non-associated gas"}


def _class_rank(c: str) -> int | None:
    c = str(c).strip().lower()
    for i, pat in enumerate(RESERVE_CLASSES):
        if re.match(pat, c):
            return i
    return None


def reserves_from_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """GOGET field-level reserves -> oil (mmbbl) and gas (bcm) per unit.

    For each field: latest data year, then the most preferred comparable reserve class available
    (see RESERVE_CLASSES); oil-like (oil, condensate, NGL) and gas-like quantities are summed within
    that class. In-place volumes, EUR and resource estimates are excluded."""
    cols = df.columns
    uid = find_col(cols, "Unit ID")
    qty = find_col(cols, "Quantity (converted)", "Quantity")
    unit = find_col(cols, "Units (converted)", "Units")
    year = find_col(cols, "Data Year", "Data year", "Year")
    klass = find_col(cols, "Reserves classification")
    fuel = find_col(cols, "Fuel description")
    if not all([uid, qty, unit, klass, fuel]):
        return pd.DataFrame()
    d = pd.DataFrame({"uid": df[uid].astype(str).str.strip(), "qty": pd.to_numeric(df[qty], errors="coerce"),
                      "u": df[unit].astype(str).str.lower().str.strip(),
                      "fuel": df[fuel].astype(str).str.lower().str.strip(),
                      "rank": df[klass].map(_class_rank)})
    d["year"] = pd.to_numeric(df[year], errors="coerce").fillna(0) if year else 0
    d = d.dropna(subset=["qty", "rank"])
    d["oil"] = np.where(d["fuel"].isin(OIL_FUELS), d["qty"] * d["u"].map(OIL_TO_MMBBL), np.nan)
    gas_conv = d["u"].map({k: v for k, v in GAS_TO_BCM.items() if v is not None})
    d["gas"] = np.where(d["fuel"].isin(GAS_FUELS), d["qty"] * gas_conv, np.nan)
    d = d[d["oil"].notna() | d["gas"].notna()]
    d = d[d["year"] == d.groupby("uid")["year"].transform("max")]
    d = d[d["rank"] == d.groupby("uid")["rank"].transform("min")]
    out = d.groupby("uid").agg(reserves_oil_mmbbl=("oil", lambda s: s.sum(min_count=1)),
                               reserves_gas_bcm=("gas", lambda s: s.sum(min_count=1)))
    return out


# ---------------------------------------------------------------- main loader
def _columns(cols) -> dict:
    c = {k: find_col(cols, *syn) for k, syn in dict(
        id=ID_SYN, name=NAME_SYN, phase=PHASE_SYN, country=COUNTRY_SYN, cap=CAP_SYN, start=START_SYN,
        planned_start=PLANNED_START_SYN, retire=RETIRE_SYN, fid=FID_SYN, constr=CONSTR_SYN,
        announce=ANNOUNCE_SYN, cancel=CANCEL_SYN, discovery=DISCOVERY_SYN, cod=COD_SYN, grid=GRID_SYN,
        status=STATUS_SYN, lat=LAT_SYN, lon=LON_SYN, oper=OPER_SYN, owner=OWNER_SYN, region=REGION_SYN,
        subregion=SUBREG_SYN, state=STATE_SYN, city=CITY_SYN, wiki=WIKI_SYN, tech=TECH_SYN,
        install=INSTALL_SYN, fuel=FUEL_SYN, type=TYPE_SYN, facility=FACILITY_SYN, onoff=ONOFF_SYN).items()}
    if c["phase"] == c["name"]:
        c["phase"] = None
    # "contains" matching can be too generous for these: require exact names
    exact = {norm_col(x): x for x in cols}
    for k, syn in (("type", TYPE_SYN), ("fuel", FUEL_SYN), ("status", STATUS_SYN)):
        c[k] = next((exact[norm_col(s)] for s in syn if norm_col(s) in exact), None)
    return c


def _load_sheet(col: Collector, key: str, df: pd.DataFrame, reserves: pd.DataFrame | None, path: Path) -> int:
    cols = df.columns
    c = _columns(cols)
    if c["name"] is None:
        return 0
    cap_col, cap_unit = c["cap"], "MW"
    if key in SPECIAL_CAPACITY:
        want, cap_unit = SPECIAL_CAPACITY[key]
        cap_col = find_col(cols, want) or find_col(cols, "Capacity")
    used = {norm_col(x) for x in ALL_SYNS} | {norm_col(cap_col or "")}
    extra_cols = [x for x in cols if norm_col(x) not in used and x not in c.values()]
    n = 0
    for i, r in enumerate(df.to_dict("records")):
        name = clean_str(r.get(c["name"]))
        if not name:
            continue
        rid = clean_str(r.get(c["id"]), 60) if c["id"] else None
        phase = clean_str(r.get(c["phase"])) if c["phase"] else None
        if not rid:
            rid = f"{name}|{phase or ''}|{i}"
        tech, onoff = _tech_for(key, r, c, path)
        iso3 = _country(r.get(c["country"])) if c["country"] else None
        cont = continent_of(iso3)
        status_raw = clean_str(r.get(c["status"]), 120) if c["status"] else None
        status = map_status(status_raw)
        cap = num(r.get(cap_col)) if cap_col else None
        res_oil = res_gas = None
        if reserves is not None and not reserves.empty and rid in reserves.index:
            res_oil, res_gas = reserves.at[rid, "reserves_oil_mmbbl"], reserves.at[rid, "reserves_gas_bcm"]
        disc = num(r.get(c["discovery"])) if c["discovery"] else None
        pid = col.add(
            f"{col.src_code}:{rid}", name=name, phase_name=phase, technology=tech,
            sub_technology=clean_str(r.get(c["tech"]), 120) if c["tech"] else None,
            status=status, status_raw=status_raw, country_iso3=iso3, region_code=cont,
            subregion_code=subregion_code(cont, r.get(c["subregion"]) if c["subregion"] else None),
            admin_area=clean_str(r.get(c["state"]), 160) if c["state"] else None,
            location_text=clean_str(r.get(c["city"])) if c["city"] else None,
            latitude=num(r.get(c["lat"])) if c["lat"] else None, longitude=num(r.get(c["lon"])) if c["lon"] else None,
            onshore_offshore=onoff, capacity_value=cap, capacity_unit=cap_unit if cap is not None else None,
            capacity_mw=cap if cap_unit == "MW" else None,
            fuel=clean_str(r.get(c["fuel"]), 40) if c["fuel"] else None,
            discovery_year=int(disc) if disc and 1800 < disc < 2100 else None,
            reserves_oil_mmbbl=None if res_oil is None or pd.isna(res_oil) else float(res_oil),
            reserves_gas_bcm=None if res_gas is None or pd.isna(res_gas) else float(res_gas),
            operator=clean_str(r.get(c["oper"])) if c["oper"] else None,
            owners=clean_str(r.get(c["owner"]), 2000) if c["owner"] else None,
            source_record_id=rid, source_url=clean_str(r.get(c["wiki"]), 500) if c["wiki"] else None,
            confidence=2)
        # A start year is an ACTUAL commissioning date only for assets that were built. For
        # cancelled, shelved or pipeline projects it is a planned date (estimate), so it never
        # adds them to operating capacity.
        built = status in ("operating", "mothballed", "retired")
        online = "production_start" if key == "goget" else "commissioned"
        if c["cod"] and clean_str(r.get(c["cod"])) and built:
            col.milestone(pid, "commissioned", r.get(c["cod"]))          # exact date (nuclear)
        elif c["start"]:
            col.milestone(pid, online, r.get(c["start"]), estimate=not built,
                          note=None if built else "planned start")
        if not built and c["planned_start"]:
            col.milestone(pid, online, r.get(c["planned_start"]), estimate=True, note="latest planned start")
        if c["grid"]:
            col.milestone(pid, "first_power", r.get(c["grid"]))
        if c["discovery"]:
            col.milestone(pid, "discovery", r.get(c["discovery"]))
        if c["fid"]:
            col.milestone(pid, "fid", r.get(c["fid"]))
        if c["constr"]:
            col.milestone(pid, "construction_start", r.get(c["constr"]))
        if c["announce"]:
            col.milestone(pid, "announced", r.get(c["announce"]))
        if c["retire"] and status == "retired":
            col.milestone(pid, "decommissioned", r.get(c["retire"]))
        elif c["retire"] and built:
            col.milestone(pid, "decommissioned", r.get(c["retire"]), estimate=True, note="planned retirement")
        if c["cancel"]:
            col.milestone(pid, "cancelled", r.get(c["cancel"]))
        for x in extra_cols:
            col.attr(pid, re.sub(r"[^a-z0-9]+", "_", str(x).lower()).strip("_")[:80], r.get(x))
        n += 1
    return n


def load(lake, cfg) -> int:
    files = sorted(glob.glob(str(cfg.inbox_dir / "gem" / "*.xlsx")) + glob.glob(str(cfg.inbox_dir / "gem" / "*.csv")))
    if not files:
        log.info("GEM: no files in inbox/gem — skipping")
        return 0
    chosen, skipped = [], []
    for f in files:
        key = identify(Path(f))
        (chosen if key else skipped).append((Path(f), key))
    for p, _ in skipped:
        log.info("GEM: skipped %s (not a power or oil & gas project tracker)", p.name)
    if any(k in POWER_KEYS for _, k in chosen):
        gipt = [(p, k) for p, k in chosen if k == "gipt"]
        for p, _ in gipt:
            log.info("GEM: skipped %s (Integrated Power repeats the individual power trackers loaded)", p.name)
        chosen = [(p, k) for p, k in chosen if k != "gipt"]

    by_source: dict[str, Collector] = {}
    total = 0
    for path, key in chosen:
        try:
            with warnings.catch_warnings():          # openpyxl: "Unknown extension is not supported"
                warnings.simplefilter("ignore", UserWarning)
                sheets = (pd.read_excel(path, sheet_name=None) if path.suffix.lower() == ".xlsx"
                          else {"data": pd.read_csv(path, low_memory=False)})
        except Exception as e:
            log.warning("GEM: could not read %s (%s)", path.name, e)
            continue
        reserves = None
        if key == "goget":
            rs = next((s for n, s in sheets.items() if "field" in n.lower() and "reserve" in n.lower()), None)
            if rs is None:
                rs = next((s for n, s in sheets.items() if "reserve" in n.lower()), None)
            reserves = reserves_from_sheet(rs) if rs is not None else None
            if reserves is not None:
                log.info("GEM goget: reserves for %d fields", len(reserves))
        src_code = TRACKERS[key][0]
        if src_code not in by_source:
            by_source[src_code] = Collector(registry.SOURCE_ID[src_code], source_release=path.stem[-24:])
            by_source[src_code].src_code = src_code
        for sname, sdf in sheets.items():
            if SKIP_SHEET.search(sname) and not (key == "goget" and "field" in sname.lower() and "main" in sname.lower()):
                continue
            if key == "goget" and not ("main" in sname.lower() and "project" not in sname.lower()):
                continue
            n = _load_sheet(by_source[src_code], key, sdf, reserves, path)
            if n:
                log.info("GEM %-12s %-52s %7d rows", key, f"{path.name} [{sname}]"[:52], n)
                total += n
    for src_code, col in by_source.items():
        p, m, a = col.frames()
        lake.write_projects(p, m, a, src_code)
        log.info("GEM %-12s -> %d projects, %d milestones, %d attributes", src_code, len(p), len(m), len(a))
    return total
