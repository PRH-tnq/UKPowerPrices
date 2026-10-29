"""Global Energy Monitor trackers (CC BY 4.0) — the global project backbone.

Download each tracker's workbook from its "Download Data" page (a short form,
reCAPTCHA-protected, so it can't be automated) and drop the .xlsx files into
data/inbox/gem/. The loader recognises each tracker from its filename and
columns, maps it into the common model, and keeps every unrecognised column as
a project attribute so nothing published is lost.

Covers: solar, wind, hydro (incl. pumped storage), bioenergy, geothermal,
nuclear, coal, oil & gas plants, the Integrated Power Tracker, oil & gas
extraction (FID year, discovery, production start, reserves), and gas
infrastructure (LNG terminals, pipelines).
"""
from __future__ import annotations

import glob
import re
from pathlib import Path

import numpy as np
import pandas as pd

from .. import registry
from ..runlog import log
from .normalise import (Collector, clean_str, continent_of, country_iso3, find_col, map_status, norm_col, num,
                        subregion_code)

# tracker key -> (source code, filename patterns)
TRACKERS = {
    "solar": ("GEM_SOLAR", ("solar",)),
    "wind": ("GEM_WIND", ("wind",)),
    "hydro": ("GEM_HYDRO", ("hydro",)),
    "bio": ("GEM_BIO", ("bioenergy", "bio-energy", "bio_")),
    "geo": ("GEM_GEO", ("geothermal",)),
    "nuclear": ("GEM_NUCLEAR", ("nuclear",)),
    "coal": ("GEM_COAL", ("coal-plant", "coal plant", "coal_plant", "gcpt")),
    "ogpt": ("GEM_GOGPT", ("oil-and-gas-plant", "oil and gas plant", "gogpt", "gas-plant", "gas plant")),
    "gipt": ("GEM_GIPT", ("integrated-power", "integrated power", "gipt")),
    "goget": ("GEM_GOGET", ("extraction", "goget")),
    "lng": ("GEM_GGIT", ("lng",)),
    "pipeline": ("GEM_GGIT", ("pipeline",)),
}

ID_SYN = ("GEM phase ID", "GEM unit/phase ID", "GEM unit ID", "Unit ID", "ProjectID", "TerminalID",
          "ComboID", "GEM location ID", "Tracker ID")
NAME_SYN = ("Project Name", "Plant name", "Plant Name", "Unit Name", "Unit name", "TerminalName",
            "PipelineName", "Project name", "Field name")
PHASE_SYN = ("Phase Name", "Phase name", "Unit name", "Unit Name", "Train")
COUNTRY_SYN = ("Country/Area", "Country/area", "Country", "Countries")
CAP_SYN = ("Capacity (MW)", "Capacity (mtpa)", "Capacity", "Capacity MW")
CAPUNIT_SYN = ("CapacityUnits", "Capacity Units", "Capacity unit", "Capacity units")
START_SYN = ("Start year", "Start Year", "StartYear1", "Commissioning Year", "Commissioning year",
             "Start date", "Commercial Operation Date")
RETIRE_SYN = ("Retired year", "Retired Year", "Retirement year", "Shutdown date", "Decommission year")
FID_SYN = ("FID Year", "FIDYear", "FID year", "FID date")
CONSTR_SYN = ("Construction start year", "Construction Start Date", "Construction start date", "ConstructionStartYear")
ANNOUNCE_SYN = ("Announced year", "Announcement year", "Year announced", "ProposalYear", "Proposal year")
CANCEL_SYN = ("Cancelled year", "CancelledYear")
STATUS_SYN = ("Status",)
LAT_SYN, LON_SYN = ("Latitude", "Lat"), ("Longitude", "Lon", "Long")
OPER_SYN = ("Operator", "Operator(s)", "Operator name")
OWNER_SYN = ("Owner", "Owner(s)", "Owners", "Parent", "Parent(s)")
REGION_SYN, SUBREG_SYN = ("Region",), ("Subregion", "Sub-region")
STATE_SYN = ("State/Province", "Subnational unit (province, state)", "Subnational unit", "State", "Province")
CITY_SYN = ("City", "Local area (taluk, county)", "Local area")
WIKI_SYN = ("Wiki URL", "GEM Wiki URL", "Wiki", "WikiURL")
TECH_SYN = ("Technology Type", "Technology", "Turbine/Engine Technology")
INSTALL_SYN = ("Installation Type", "Installation type")
FUEL_SYN = ("Fuel", "Fuel type", "Primary fuel", "Fuel Type")
TYPE_SYN = ("Type",)

USED = set(map(norm_col, ID_SYN + NAME_SYN + PHASE_SYN + COUNTRY_SYN + CAP_SYN + CAPUNIT_SYN + START_SYN +
               RETIRE_SYN + FID_SYN + CONSTR_SYN + ANNOUNCE_SYN + CANCEL_SYN + STATUS_SYN + LAT_SYN + LON_SYN +
               OPER_SYN + OWNER_SYN + REGION_SYN + SUBREG_SYN + STATE_SYN + CITY_SYN + WIKI_SYN))


def identify(path: Path, columns) -> str | None:
    fn = path.name.lower().replace("_", " ").replace("-", " ")
    for key, (_, pats) in TRACKERS.items():
        if any(p.replace("_", " ").replace("-", " ") in fn for p in pats):
            # "integrated power" also contains solar/wind words etc.; check specific first
            if key in ("solar", "wind", "hydro") and ("integrated" in fn):
                continue
            if key == "ogpt" and "extraction" in fn:
                continue
            return key
    cols = {norm_col(c) for c in columns}
    if "fid year" in cols and "discovery year" in cols:
        return "goget"
    if "installation type" in cols:
        return "wind"
    return None


def _tech_for(key: str, r: dict, cols) -> tuple[str, str]:
    """Return (technology, onshore_offshore)."""
    tcol, icol, fcol, ycol = (find_col(cols, *TECH_SYN), find_col(cols, *INSTALL_SYN),
                              find_col(cols, *FUEL_SYN), find_col(cols, *TYPE_SYN))
    traw = str(r.get(tcol) or "").lower() if tcol else ""
    if key == "solar":
        return ("solar_thermal" if "thermal" in traw or "csp" in traw else "solar_pv"), "onshore"
    if key == "wind":
        inst = str(r.get(icol) or "").lower() if icol else ""
        return ("wind_offshore", "offshore") if "offshore" in inst else ("wind_onshore", "onshore" if inst else "unknown")
    if key == "hydro":
        return ("pumped_hydro" if "pump" in traw else "hydro"), "onshore"
    if key == "bio":
        return "bioenergy", "onshore"
    if key == "geo":
        return "geothermal", "onshore"
    if key == "nuclear":
        return "nuclear", "onshore"
    if key == "coal":
        return "coal_power", "onshore"
    if key == "ogpt":
        f = str(r.get(fcol) or "").lower() if fcol else ""
        return ("oil_power" if ("oil" in f or "diesel" in f) and "gas" not in f else "gas_power"), "onshore"
    if key == "gipt":
        t = str(r.get(ycol) or "").lower() if ycol else ""
        for k, v in (("solar", "solar_pv"), ("wind", "wind_onshore"), ("hydro", "hydro"), ("bio", "bioenergy"),
                     ("geotherm", "geothermal"), ("nuclear", "nuclear"), ("coal", "coal_power"),
                     ("oil", "gas_power"), ("gas", "gas_power")):
            if k in t:
                if v == "wind_onshore" and "offshore" in str(r.get(icol) or "").lower():
                    return "wind_offshore", "offshore"
                return v, "unknown"
        return "other", "unknown"
    if key == "goget":
        f = str(r.get(fcol) or "").lower() if fcol else ""
        tech = "oil_gas_field" if ("oil" in f and "gas" in f) else "gas_field" if "gas" in f else "oil_field"
        loc = find_col(cols, "Onshore/Offshore", "Location")
        lv = str(r.get(loc) or "").lower() if loc else ""
        return tech, ("offshore" if "offshore" in lv else "onshore" if "onshore" in lv else "unknown")
    if key == "lng":
        ft = find_col(cols, "FacilityType", "Facility Type", "Facility type")
        v = str(r.get(ft) or "").lower() if ft else ""
        return ("lng_export" if "export" in v else "lng_import"), "unknown"
    if key == "pipeline":
        f = str(r.get(fcol) or "gas").lower() if fcol else "gas"
        return ("oil_pipeline" if "oil" in f else "gas_pipeline"), "unknown"
    return "other", "unknown"


def _cap_unit(key: str, r: dict, cols) -> str | None:
    cu = find_col(cols, *CAPUNIT_SYN)
    if cu and clean_str(r.get(cu)):
        return clean_str(r.get(cu), 24)
    return {"lng": "mtpa", "pipeline": None, "goget": None}.get(key, "MW")


# ---------------------------------------------------------------- reserves (GOGET)
OIL_TO_MMBBL = {"million bbl": 1.0, "mmbbl": 1.0, "million barrels": 1.0, "thousand bbl": 1e-3,
                "bbl": 1e-6, "barrels": 1e-6, "billion bbl": 1e3}
GAS_TO_BCM = {"million m³": 1e-3, "million m3": 1e-3, "mmcm": 1e-3, "billion m³": 1.0, "billion m3": 1.0,
              "bcm": 1.0, "bcf": 0.0283168, "billion cubic feet": 0.0283168, "tcf": 28.3168,
              "trillion cubic feet": 28.3168, "m³": 1e-9, "m3": 1e-9, "mmcf": 2.83168e-5, "million cubic feet": 2.83168e-5}


def _reserves_from_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """Long 'production & reserves' sheet -> latest reserves per unit."""
    cols = df.columns
    uid = find_col(cols, "Unit ID")
    kind = find_col(cols, "Production/reserves", "Production/Reserves", "Data type")
    fuel = find_col(cols, "Fuel description", "Fuel")
    qty = find_col(cols, "Quantity (converted)", "Quantity")
    unit = find_col(cols, "Units (converted)", "Units")
    year = find_col(cols, "Data year", "Year")
    if not all([uid, kind, qty, unit]):
        return pd.DataFrame()
    d = pd.DataFrame({"uid": df[uid].astype(str).str.strip(), "kind": df[kind], "qty": df[qty], "unit": df[unit]})
    if year:
        d["year"] = pd.to_numeric(df[year], errors="coerce")
    d = d[d["kind"].astype(str).str.lower().str.contains("reserve")]
    d["qty"] = pd.to_numeric(d["qty"], errors="coerce")
    d["u"] = d["unit"].astype(str).str.lower().str.strip()
    d["oil"] = d.apply(lambda r: r["qty"] * OIL_TO_MMBBL[r["u"]] if r["u"] in OIL_TO_MMBBL else np.nan, axis=1)
    d["gas"] = d.apply(lambda r: r["qty"] * GAS_TO_BCM[r["u"]] if r["u"] in GAS_TO_BCM else np.nan, axis=1)
    if "year" in d:
        d = d.sort_values("year")
    return d.groupby("uid").agg(reserves_oil_mmbbl=("oil", "last"), reserves_gas_bcm=("gas", "last"))


# ---------------------------------------------------------------- main loader
def _load_sheet(col: Collector, key: str, df: pd.DataFrame, reserves: pd.DataFrame | None):
    cols = df.columns
    c = {k: find_col(cols, *syn) for k, syn in dict(
        id=ID_SYN, name=NAME_SYN, phase=PHASE_SYN, country=COUNTRY_SYN, cap=CAP_SYN, start=START_SYN,
        retire=RETIRE_SYN, fid=FID_SYN, constr=CONSTR_SYN, announce=ANNOUNCE_SYN, cancel=CANCEL_SYN,
        status=STATUS_SYN, lat=LAT_SYN, lon=LON_SYN, oper=OPER_SYN, owner=OWNER_SYN, region=REGION_SYN,
        subregion=SUBREG_SYN, state=STATE_SYN, city=CITY_SYN, wiki=WIKI_SYN, fuel=FUEL_SYN).items()}
    if c["phase"] == c["name"]:
        c["phase"] = None
    discovery = find_col(cols, "Discovery year")
    prod_start = find_col(cols, "Production start year")
    extra_cols = [x for x in cols if norm_col(x) not in USED and x not in (discovery, prod_start)]
    n = 0
    for i, r in enumerate(df.to_dict("records")):
        name = clean_str(r.get(c["name"])) if c["name"] else None
        if not name:
            continue
        rid = clean_str(r.get(c["id"]), 60) if c["id"] else None
        if not rid:
            rid = f"{name}|{r.get(c['phase']) if c['phase'] else ''}|{i}"
        tech, onoff = _tech_for(key, r, cols)
        country_raw = r.get(c["country"]) if c["country"] else None
        iso3 = country_iso3(country_raw)
        cont = continent_of(iso3)
        status_raw = clean_str(r.get(c["status"]), 120) if c["status"] else None
        cap = num(r.get(c["cap"])) if c["cap"] else None
        cunit = _cap_unit(key, r, cols)
        is_power = cunit and cunit.upper() == "MW"
        uid = f"{col.src_code}:{rid}"
        res_oil = res_gas = None
        if reserves is not None and not reserves.empty and rid in reserves.index:
            res_oil = reserves.at[rid, "reserves_oil_mmbbl"]
            res_gas = reserves.at[rid, "reserves_gas_bcm"]
        pid = col.add(
            uid, name=name, phase_name=clean_str(r.get(c["phase"])) if c["phase"] else None,
            technology=tech, sub_technology=clean_str(r.get(find_col(cols, *TECH_SYN)), 120) if find_col(cols, *TECH_SYN) else None,
            status=map_status(status_raw), status_raw=status_raw, country_iso3=iso3,
            region_code=cont, subregion_code=subregion_code(cont, r.get(c["subregion"]) if c["subregion"] else None),
            admin_area=clean_str(r.get(c["state"]), 160) if c["state"] else None,
            location_text=clean_str(r.get(c["city"])) if c["city"] else None,
            latitude=num(r.get(c["lat"])) if c["lat"] else None, longitude=num(r.get(c["lon"])) if c["lon"] else None,
            onshore_offshore=onoff, capacity_value=cap, capacity_unit=cunit if cap is not None else None,
            capacity_mw=cap if is_power else None,
            storage_mwh=None, fuel=clean_str(r.get(c["fuel"]), 40) if c["fuel"] else None,
            discovery_year=int(num(r.get(discovery))) if discovery and num(r.get(discovery)) and 1800 < num(r.get(discovery)) < 2100 else None,
            reserves_oil_mmbbl=None if res_oil is None or pd.isna(res_oil) else float(res_oil),
            reserves_gas_bcm=None if res_gas is None or pd.isna(res_gas) else float(res_gas),
            operator=clean_str(r.get(c["oper"])) if c["oper"] else None,
            owners=clean_str(r.get(c["owner"]), 2000) if c["owner"] else None,
            source_record_id=rid, source_url=clean_str(r.get(c["wiki"]), 500) if c["wiki"] else None,
            confidence=2)
        planned = map_status(status_raw) in ("announced", "pre_permit", "permitted", "construction", "fid")
        if c["start"]:
            # a future/planned start year is an estimate, not an actual
            col.milestone(pid, "production_start" if key == "goget" else "commissioned", r.get(c["start"]),
                          estimate=planned)
        if prod_start:
            col.milestone(pid, "production_start", r.get(prod_start), estimate=planned)
        if discovery:
            col.milestone(pid, "discovery", r.get(discovery))
        if c["fid"]:
            col.milestone(pid, "fid", r.get(c["fid"]))
        if c["constr"]:
            col.milestone(pid, "construction_start", r.get(c["constr"]))
        if c["announce"]:
            col.milestone(pid, "announced", r.get(c["announce"]))
        if c["retire"]:
            col.milestone(pid, "decommissioned", r.get(c["retire"]), estimate=False)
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
    by_source: dict[str, Collector] = {}
    total = 0
    for f in files:
        path = Path(f)
        sheets = (pd.read_excel(path, sheet_name=None) if path.suffix.lower() == ".xlsx"
                  else {"data": pd.read_csv(path, low_memory=False)})
        # skip 'About'/'Notes' sheets; find data sheets by presence of a name column
        data_sheets = {k: v for k, v in sheets.items() if find_col(v.columns, *NAME_SYN) is not None}
        if not data_sheets:
            log.warning("GEM: no data sheet recognised in %s", path.name)
            continue
        reserves = None
        for sname, sdf in sheets.items():
            if "reserve" in sname.lower() or "production" in sname.lower():
                reserves = _reserves_from_sheet(sdf)
        for sname, sdf in data_sheets.items():
            key = identify(path, sdf.columns)
            if key is None:
                log.warning("GEM: cannot identify tracker for %s [%s] — rename file to include e.g. 'solar'",
                            path.name, sname)
                continue
            src_code = TRACKERS[key][0]
            if src_code not in by_source:
                by_source[src_code] = Collector(registry.SOURCE_ID[src_code], source_release=path.stem[-20:])
                by_source[src_code].src_code = src_code
            n = _load_sheet(by_source[src_code], key, sdf, reserves)
            log.info("GEM %-8s %-40s %6d rows", key, f"{path.name}[{sname}]"[:40], n)
            total += n
    for src_code, col in by_source.items():
        p, m, a = col.frames()
        lake.write_projects(p, m, a, src_code)
    return total
