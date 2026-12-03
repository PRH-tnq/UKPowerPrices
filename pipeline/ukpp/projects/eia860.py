"""US EIA-860 generator inventory, read across every annual edition 2000 -> latest.

Put the annual files (or the zips) for as many years as you like in data/inbox/eia860/.
Six layouts exist and are all handled:

  2000        ExistingGenerators2000.xls / ProposedGenerators2000.xls / Plant2000.xls
  2001-2003   GENY01.dbf, PRGENY01.dbf, PLANTY01.DBF            (dBase)
  2004-2008   GenY04.xls, PRGenY04.xls, PlantY04.xls             (abbreviated columns)
  2009-2010   GeneratorY09.xls, GeneratorsY2010.xls (sheets Exist / Prop / Ret_IP)
  2011-2012   GeneratorY2011.xlsx (operable / proposed / retired & canceled)
  2013-       3_1_Generator_Y2013.xlsx, 2___Plant_Y2013.xlsx, 3_4_Energy_Storage_Y2016.xlsx

The LATEST edition is the authority for each generator's current status, capacity and dates.
Earlier editions add what a single edition cannot know:

  first_mention       first edition listing the unit as proposed (year precision)
  construction_start  first edition with status U/V/TS (under construction / complete)
  cancelled           unit dropped from the proposed list without ever operating (inferred),
                      or listed as CN (cancelled) / IP (indefinitely postponed)
  planned-date slip   attributes: first and latest planned online date, years in the pipeline

Status codes (all eras): P planned, L awaiting regulatory approval, T approved, U under
construction <=50%, V >50%, TS construction complete, OT other; OP operating, SB standby,
OS out of service, OA out of service (planned return), BU backup, SD shut down;
RE retired, CN cancelled, IP indefinitely postponed.

Parsed editions are cached in data/cache/eia860/ (keyed by file size and time), so re-runs
only read new or changed files.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .. import registry
from ..runlog import log
from .normalise import Collector, clean_str, num

# ---------------------------------------------------------------- column synonyms (normalised)
SYN = {
    "plant": ["PLANT_CODE", "PLNTCODE"],
    "gen": ["GENERATOR_ID", "GENCODE"],
    "plant_name": ["PLANT_NAME", "PLNTNAME"],
    "state": ["STATE"],
    "county": ["COUNTY"],
    "utility": ["UTILITY_NAME", "UTILNAME"],
    "status": ["STATUS", "PROPOSED_STATUS", "EXISTING_STATUS"],
    "mw": ["NAMEPLATE_CAPACITY_MW", "NAMEPLATE", "PROPOSED_NAMEPLATE", "EXISTING_NAMEPLATE"],
    "tech": ["TECHNOLOGY"],
    "pm": ["PRIME_MOVER", "PRIMEMOVER"],
    "fuel": ["ENERGY_SOURCE_1", "ENSOURCE1", "PROPOSED_ENERGY_SOURCE_1", "EXISTING_ENERGY_SOURCE_1"],
    "op_y": ["OPERATING_YEAR", "INSVYEAR"],
    "op_m": ["OPERATING_MONTH", "INSVMONTH"],
    "cur_y": ["CURRENT_YEAR", "CURYEAR"],
    "cur_m": ["CURRENT_MONTH", "CURMONTH"],
    "ret_y": ["RETIREMENT_YEAR", "RETIREYEAR"],
    "ret_m": ["RETIREMENT_MONTH", "RETIREMONTH", "RETIREMNTH"],
    "pret_y": ["PLANNED_RETIREMENT_YEAR"],
    "pret_m": ["PLANNED_RETIREMENT_MONTH"],
    "sector": ["SECTOR_NAME"],
}
PLANT_SYN = {
    "plant": ["PLANT_CODE", "PLNTCODE"],
    "plant_name": ["PLANT_NAME", "PLNTNAME"],
    "state": ["STATE", "PLNTSTATE", "PLANT_STATE"],
    "county": ["COUNTY", "CNTYNAME", "COUNTY_NAME"],
    "lat": ["LATITUDE"],
    "lon": ["LONGITUDE"],
}
CANON = list(SYN)

OPERATING = {"OP", "SB", "OA", "BU"}
CONSTRUCTION = {"U", "V", "TS"}
PROPOSED_STATUS = {"P": "announced", "L": "pre_permit", "T": "permitted", "U": "construction",
                   "V": "construction", "TS": "construction", "OT": "unknown"}

# fuel / prime mover -> technology, for editions without a "Technology" column
FUEL_TECH = [
    ({"NUC", "UR"}, "nuclear"), ({"SUN"}, "solar_pv"), ({"WND"}, "wind_onshore"), ({"WAT"}, "hydro"),
    ({"GEO"}, "geothermal"), ({"MWH"}, "battery"),
    ({"BIT", "SUB", "LIG", "RC", "WC", "ANT", "SGC", "COL", "SC"}, "coal_power"),
    ({"NG", "BFG", "OG", "PG", "SG", "SGP", "LFG_GAS"}, "gas_power"),
    ({"DFO", "RFO", "JF", "KER", "PC", "WO", "FO1", "FO2", "FO4", "FO5", "FO6", "RG", "PET"}, "oil_power"),
    ({"WDS", "WDL", "BLQ", "LFG", "MSW", "MSB", "MSN", "OBS", "AB", "OBG", "OBL", "SLW", "WOC", "TDF"}, "bioenergy"),
]
TECH_TEXT = [
    ("offshore wind", "wind_offshore"), ("wind", "wind_onshore"), ("solar thermal", "solar_thermal"),
    ("solar", "solar_pv"), ("batter", "battery"), ("pumped storage", "pumped_hydro"), ("flywheel", "storage_other"),
    ("hydro", "hydro"), ("nuclear", "nuclear"), ("natural gas", "gas_power"), ("other gases", "gas_power"),
    ("coal", "coal_power"), ("petroleum", "oil_power"), ("geothermal", "geothermal"), ("biomass", "bioenergy"),
    ("wood", "bioenergy"), ("landfill", "bioenergy"), ("municipal", "bioenergy"), ("hydrokinetic", "marine"),
    ("compressed air", "storage_other"),
]


def _norm(c) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", str(c).strip().upper()).strip("_")


def _year_of(name: str) -> int | None:
    """GenY04.xls -> 2004, GeneratorsY2010.xls -> 2010, 3_1_Generator_Y2013.xlsx -> 2013,
    GENY01.dbf -> 2001, ExistingGenerators2000.xls -> 2000. None if no year."""
    m = re.search(r"(\d{4}|\d{2})\.(xlsx?|dbf)$", name, re.I)
    if not m:
        return None
    y = int(m.group(1))
    if y < 100:
        y += 2000 if y < 70 else 1900
    return y if 1990 <= y <= 2100 else None


def _kind_of(name: str) -> str | None:
    low = name.lower()
    if "energy_storage" in low:
        return "storage"
    if low.startswith(("prgen", "proposedgenerators")):
        return "proposed"
    if low.startswith(("geny", "existinggenerators", "generator")) or "_generator_" in low:
        return "generators"           # existing-only (pre-2009) or multi-sheet (2009+)
    if low.startswith(("plant", "2___plant")) or "___plant" in low:
        return "plant"
    return None


def _sheet_list(sheet: str, file_kind: str) -> str | None:
    s = sheet.lower()
    if "change" in s:                 # 'Proposed Changes to Existing' (2000)
        return None
    if "cancel" in s or "ret" in s or "postpon" in s:
        return "retired"
    if "prop" in s:
        return "proposed"
    if "exist" in s or "operable" in s or file_kind == "generators":
        return "existing" if file_kind != "proposed" else "proposed"
    if file_kind == "proposed":
        return "proposed"
    return None


def _header_row(raw: pd.DataFrame) -> int | None:
    for i in range(min(6, len(raw))):
        vals = {_norm(v) for v in raw.iloc[i].tolist()}
        if vals & {"PLANT_CODE", "PLNTCODE"}:
            return i
    return None


def _canon(df: pd.DataFrame, syn: dict) -> pd.DataFrame:
    cols = {_norm(c): c for c in df.columns}
    out = pd.DataFrame(index=df.index)
    for k, names in syn.items():
        src = next((cols[n] for n in names if n in cols), None)
        if src is None:
            out[k] = np.nan
            continue
        v = df[src]
        out[k] = v.iloc[:, 0] if isinstance(v, pd.DataFrame) else v     # duplicated header names
    return out


def _clean_id(v) -> str | None:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    s = str(v).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s.upper() or None


def _gen_norm(g: str) -> str:
    """Generator IDs are written differently across editions ('100' in 2011, '0100' in 2012;
    'GT-1' vs 'GT1'). Upper-case, drop separators, strip leading zeros."""
    s = re.sub(r"[\s\-_.]", "", str(g).upper())
    return re.sub(r"^0+(?=[0-9A-Z])", "", s) or s


def _read_tables(path: Path, data: bytes | None = None) -> list[tuple[str, pd.DataFrame]]:
    """[(sheet name, raw frame with header applied)] for xls/xlsx/dbf."""
    name = path.name
    if name.lower().endswith(".dbf"):
        from dbfread import DBF
        if data is not None:
            tmp = path.parent / ("_tmp_" + name)
            tmp.write_bytes(data)
            path = tmp
        table = DBF(str(path), load=True, ignore_missing_memofile=True, char_decode_errors="replace")
        df = pd.DataFrame(iter(table))
        return [(name, df)]
    src = io.BytesIO(data) if data is not None else path
    out = []
    for sheet, raw in pd.read_excel(src, sheet_name=None, header=None, dtype=object).items():
        h = _header_row(raw)
        if h is None:
            continue
        df = raw.iloc[h + 1:].reset_index(drop=True)
        df.columns = [str(c).strip() for c in raw.iloc[h].tolist()]
        out.append((sheet, df))
    return out


def _parse_edition(path: Path, year: int, kind: str, data: bytes | None = None) -> pd.DataFrame:
    """One file -> canonical generator rows with columns CANON + year, list."""
    frames = []
    for sheet, df in _read_tables(path, data):
        lst = _sheet_list(sheet, kind)
        if lst is None:
            continue
        c = _canon(df, SYN)
        c["list"] = lst
        frames.append(c)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out["plant"] = out["plant"].map(_clean_id)
    out["gen"] = out["gen"].map(_clean_id)
    out = out.dropna(subset=["plant", "gen"])
    out["status"] = out["status"].astype(str).str.strip().str.upper().replace({"NAN": None, "NONE": None})
    out["year"] = year
    for c in ("mw", "op_y", "op_m", "cur_y", "cur_m", "ret_y", "ret_m", "pret_y", "pret_m"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    for c in ("plant_name", "state", "county", "utility", "tech", "pm", "fuel", "sector"):
        out[c] = out[c].map(lambda v: clean_str(v, 160))
    return out


def _parse_plants(path: Path, data: bytes | None = None) -> pd.DataFrame:
    frames = []
    for _, df in _read_tables(path, data):
        c = _canon(df, PLANT_SYN)
        frames.append(c)
    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames, ignore_index=True)
    out["plant"] = out["plant"].map(_clean_id)
    out["lat"] = pd.to_numeric(out["lat"], errors="coerce")
    out["lon"] = pd.to_numeric(out["lon"], errors="coerce")
    for c in ("plant_name", "state", "county"):
        out[c] = out[c].map(lambda v: clean_str(v, 160))
    return out.dropna(subset=["plant"]).drop_duplicates("plant", keep="last")


def _parse_storage(path: Path, data: bytes | None = None) -> pd.DataFrame:
    rows = []
    for _, df in _read_tables(path, data):
        cols = {_norm(c): c for c in df.columns}
        p, g = cols.get("PLANT_CODE"), cols.get("GENERATOR_ID")
        e = next((cols[k] for k in cols if k.startswith("NAMEPLATE_ENERGY_CAPACITY")), None)
        if p and g and e:
            rows.append(pd.DataFrame({"plant": df[p].map(_clean_id), "gen": df[g].map(_clean_id),
                                      "mwh": pd.to_numeric(df[e], errors="coerce")}))
    return pd.concat(rows, ignore_index=True).dropna() if rows else pd.DataFrame()


# ---------------------------------------------------------------- file discovery + cache
def _inputs(folder: Path):
    """Yield (name, path, data-or-None) for loose files and members of zips."""
    for f in sorted(folder.iterdir()):
        if f.is_dir() or f.name.startswith("_tmp_"):
            continue
        if f.suffix.lower() == ".zip":
            with zipfile.ZipFile(f) as z:
                for n in z.namelist():
                    base = Path(n).name
                    if base and _kind_of(base) and _year_of(base):
                        yield base, f.parent / base, z.read(n), f.stat()
        elif f.suffix.lower() in (".xls", ".xlsx", ".dbf"):
            yield f.name, f, None, f.stat()


def _cached(cache: Path, name: str, st, parse):
    key = f"{name}-{st.st_size}-{int(st.st_mtime)}.parquet"
    p = cache / key
    if p.exists():
        return pd.read_parquet(p)
    df = parse()
    if not df.empty:
        for c in df.columns:                      # parquet needs consistent object columns
            if df[c].dtype == object:
                df[c] = df[c].where(df[c].isna(), df[c].astype(str))
        df.to_parquet(p, index=False)
    return df


# ---------------------------------------------------------------- technology
def _tech(row) -> str:
    t = str(row.get("tech") or "").lower()
    pm = str(row.get("pm") or "").upper()
    fuel = str(row.get("fuel") or "").upper()
    if t:
        for k, v in TECH_TEXT:
            if k in t:
                return v
    if pm == "WS":
        return "wind_offshore"
    if pm == "PS":
        return "pumped_hydro"
    if pm == "BA":
        return "battery"
    if pm in ("FW", "CE"):
        return "storage_other"
    if pm == "PV":
        return "solar_pv"
    if pm == "WT":
        return "wind_onshore"
    if pm in ("HY", "HB"):
        return "hydro"
    if fuel == "SUN":
        return "solar_thermal" if pm in ("ST", "CP") else "solar_pv"
    for codes, tech in FUEL_TECH:
        if fuel in codes:
            return tech
    return "other"


def _ym(y, m):
    yy, mm = num(y), num(m)
    if not yy or not (1900 < yy < 2100):
        return None, None
    if mm and 1 <= mm <= 12:
        return date(int(yy), int(mm), 15), "month"
    return date(int(yy), 7, 1), "year"


def _current_status(r) -> str:
    code = (r["status"] or "").upper()
    if r["list"] == "existing":
        if code in OPERATING or not code:
            return "operating"
        if code in ("OS", "SD"):
            return "mothballed"
        if code == "RE":
            return "retired"
        return "operating"
    if r["list"] == "proposed":
        if code == "IP":
            return "shelved"
        if code == "CN":
            return "cancelled"
        return PROPOSED_STATUS.get(code, "announced")
    # retired & canceled / indefinitely postponed lists
    if code == "CN":
        return "cancelled"
    if code == "IP":
        return "shelved"
    return "retired"


# ---------------------------------------------------------------- main
def load(lake, cfg) -> int:
    folder = cfg.inbox_dir / "eia860"
    if not folder.exists() or not any(folder.iterdir()):
        log.info("EIA-860: no files in inbox/eia860 — skipping")
        return 0
    cache = cfg.cache_dir / "eia860"
    cache.mkdir(parents=True, exist_ok=True)

    gens, plants, storage, skipped = [], {}, {}, []
    for name, path, data, st in _inputs(folder):
        kind, year = _kind_of(name), _year_of(name)
        if kind is None or year is None:
            skipped.append(name)
            continue
        try:
            if kind in ("generators", "proposed"):
                df = _cached(cache, name, st, lambda: _parse_edition(path, year, kind, data))
                if not df.empty:
                    gens.append(df)
                    log.info("EIA-860 %d %-34s %7d generator rows", year, name, len(df))
            elif kind == "plant":
                plants[year] = _cached(cache, name, st, lambda: _parse_plants(path, data))
            elif kind == "storage":
                storage[year] = _cached(cache, name, st, lambda: _parse_storage(path, data))
        except Exception as e:  # one bad edition shouldn't stop the rest
            log.warning("EIA-860: could not read %s (%s: %s)", name, type(e).__name__, str(e)[:200])
    if skipped:
        log.info("EIA-860: %d files ignored (owner, utility, environmental, layout, pre-2000 and similar)", len(skipped))
    if not gens:
        log.info("EIA-860: no generator files recognised")
        return 0

    allg = pd.concat(gens, ignore_index=True)
    # normalised IDs link units across editions, except at the rare plants where normalising
    # would merge two units listed separately in the same edition
    allg["gnorm"] = allg["gen"].map(_gen_norm)
    clash = allg.groupby(["year", "list", "plant", "gnorm"])["gen"].nunique()
    clash_plants = set(clash[clash > 1].reset_index()["plant"])
    raw = allg["plant"].isin(clash_plants)
    allg["key"] = allg["plant"] + "-" + allg["gnorm"].where(~raw, allg["gen"])
    if clash_plants:
        log.info("EIA-860: %d plants keep raw generator IDs (normalising would merge units)", len(clash_plants))
    for c in ("mw", "op_y", "op_m", "cur_y", "cur_m", "ret_y", "ret_m", "pret_y", "pret_m", "year"):
        allg[c] = pd.to_numeric(allg[c], errors="coerce")
    # the 2000 edition reports nameplate capacity in kW; detect any kW edition by its median
    # unit size (every MW edition has a median of a few MW to a few hundred MW)
    for y, med in allg.groupby("year")["mw"].median().items():
        if pd.notna(med) and med > 1000:
            allg.loc[allg["year"] == y, "mw"] = allg.loc[allg["year"] == y, "mw"] / 1000.0
            log.info("EIA-860: %d edition capacities are in kW (median %.0f) - converted to MW", int(y), med)
    years = sorted(allg["year"].unique().astype(int))
    first_year, latest = years[0], years[-1]
    log.info("EIA-860: editions %s (latest %d), %d generator-year rows, %d distinct generators",
             ", ".join(map(str, years)), latest, len(allg), allg["key"].nunique())

    # within an edition a unit can appear on two lists (e.g. 2000 cancelled + proposed): keep the
    # most "advanced" list
    rank = {"retired": 0, "proposed": 1, "existing": 2}
    allg["_r"] = allg["list"].map(rank)
    allg = allg.sort_values(["key", "year", "_r"]).drop_duplicates(["key", "year"], keep="last")

    # plant reference: names/states from every edition, coordinates from the newest that has them
    plant_ref = pd.concat([p.assign(_y=y) for y, p in sorted(plants.items())], ignore_index=True) \
        if plants else pd.DataFrame(columns=["plant", "plant_name", "state", "county", "lat", "lon", "_y"])
    names = plant_ref.dropna(subset=["plant_name"]).drop_duplicates("plant", keep="last").set_index("plant")
    coords = plant_ref.dropna(subset=["lat", "lon"]).drop_duplicates("plant", keep="last").set_index("plant")
    mwh = {}
    if storage:
        s = storage[max(storage)]
        mwh = {f"{p}-{g}": v for p, g, v in zip(s["plant"], s["gen"], s["mwh"])}

    col = Collector(registry.SOURCE_ID["EIA860"], source_release=str(latest))
    n_hist = 0
    for key, h in allg.groupby("key", sort=False):
        h = h.sort_values("year")
        cur = h.iloc[-1]
        last_year = int(cur["year"])
        plant, gen = cur["plant"], cur["gen"]      # gen: ID as written in the latest edition
        status = _current_status(cur)
        inferred = None
        if last_year < latest:
            # unit disappeared from later editions
            if cur["list"] == "proposed":
                status, inferred = "cancelled", f"dropped from EIA proposed list after {last_year}"
            elif cur["list"] == "existing":
                status, inferred = "retired", f"dropped from EIA operable list after {last_year}"
        named = h.dropna(subset=["plant_name"])
        pname = (named.iloc[-1]["plant_name"] if len(named) else None) or \
            (names.at[plant, "plant_name"] if plant in names.index else None) or f"Plant {plant}"
        state = cur["state"] or (names.at[plant, "state"] if plant in names.index else None)
        county = cur["county"] or (names.at[plant, "county"] if plant in names.index else None)
        lat = coords.at[plant, "lat"] if plant in coords.index else None
        lon = coords.at[plant, "lon"] if plant in coords.index else None
        tech = _tech(cur)
        if tech == "other":                       # older editions may say more
            for _, r in h.iloc[::-1].iterrows():
                t = _tech(r)
                if t != "other":
                    tech = t
                    break
        mw = cur["mw"] if pd.notna(cur["mw"]) else None
        e = mwh.get(key)
        pid = col.add(
            f"EIA860:{key}", parent_uid=f"EIA860:{plant}", name=pname, phase_name=f"Generator {gen}",
            technology=tech, sub_technology=clean_str(cur["tech"] or cur["pm"], 120),
            status=status, status_raw=f"{cur['status'] or ''} ({cur['list']}, {last_year} edition)",
            country_iso3="USA", region_code="NORTH_AMERICA", subregion_code="NORTH_AMERICA:NORTHERN_AMERICA",
            admin_area=state, location_text=county, latitude=lat, longitude=lon,
            onshore_offshore="offshore" if tech == "wind_offshore" else "onshore",
            capacity_value=mw, capacity_unit="MW" if mw is not None else None, capacity_mw=mw,
            storage_mwh=e, duration_h=(e / mw) if (e and mw) else None,
            fuel=clean_str(cur["fuel"], 40), operator=clean_str(cur["utility"]),
            source_record_id=key, confidence=3, source_url="https://www.eia.gov/electricity/data/eia860/")

        def ms(kind, d_prec, estimate=False, note=None):
            d, prec = d_prec
            if d:
                col.milestones.append(dict(project_id=pid, milestone=kind, source_id=col.source_id, event_date=d,
                                           date_precision=prec, is_estimate=int(estimate), note=note))

        # --- dates from the latest record
        ever_op = h[h["list"].isin(["existing", "retired"]) & h["op_y"].notna()]
        if len(ever_op):
            r = ever_op.iloc[-1]
            ms("commissioned", _ym(r["op_y"], r["op_m"]))
        elif cur["list"] == "proposed" and status not in ("cancelled", "shelved"):
            ms("commissioned", _ym(cur["cur_y"], cur["cur_m"]), estimate=True, note="planned online date")
        if status == "retired":
            rr = h[h["ret_y"].notna()]
            if len(rr):
                ms("decommissioned", _ym(rr.iloc[-1]["ret_y"], rr.iloc[-1]["ret_m"]))
            elif inferred:
                ms("decommissioned", (date(last_year + 1, 7, 1), "year"), note=inferred)
        elif pd.notna(cur["pret_y"]):
            ms("decommissioned", _ym(cur["pret_y"], cur["pret_m"]), estimate=True, note="planned retirement")
        if status == "cancelled":
            cn = h[h["status"] == "CN"]
            y = int(cn.iloc[0]["year"]) if len(cn) else last_year + 1
            ms("cancelled", (date(y, 7, 1), "year"), note=inferred or "EIA status CN")

        # --- history across editions
        prop = h[h["list"] == "proposed"]
        if len(prop):
            y0 = int(prop.iloc[0]["year"])
            ms("first_mention", (date(y0, 7, 1), "year"),
               note=("first listed as proposed in EIA-860 " + str(y0)) +
                    (" (earliest edition loaded: announced on or before)" if y0 == first_year else ""))
            cons = h[h["status"].isin(CONSTRUCTION)]
            if len(cons):
                y1 = int(cons.iloc[0]["year"])
                ms("construction_start", (date(y1, 7, 1), "year"),
                   note=f"first EIA status {cons.iloc[0]['status']} in {y1} edition"
                        + (" (on or before)" if y1 == first_year else ""))
            planned = prop.dropna(subset=["cur_y"])
            if len(planned):
                f0, f1 = planned.iloc[0], planned.iloc[-1]
                col.attr(pid, "first_planned_online", f"{int(f0['cur_y'])}-{int(f0['cur_m']) if pd.notna(f0['cur_m']) else 7:02d}")
                col.attr(pid, "latest_planned_online", f"{int(f1['cur_y'])}-{int(f1['cur_m']) if pd.notna(f1['cur_m']) else 7:02d}")
                slip = (int(f1["cur_y"]) - int(f0["cur_y"])) * 12 + \
                       (int(f1["cur_m"]) if pd.notna(f1["cur_m"]) else 7) - (int(f0["cur_m"]) if pd.notna(f0["cur_m"]) else 7)
                col.attr(pid, "planned_online_slip_months", slip, "months")
            col.attr(pid, "years_in_eia_pipeline", len(prop), "editions")
            n_hist += 1
        col.attr(pid, "eia_status_history",
                 " ".join(f"{int(y)}:{s or '?'}" for y, s in zip(h["year"], h["status"]))[:1000])
        col.attr(pid, "prime_mover", cur["pm"])
        col.attr(pid, "sector", cur["sector"])
        col.attr(pid, "editions_listed", f"{int(h['year'].min())}-{last_year}")

    p, m, a = col.frames()
    lake.write_projects(p, m, a, "EIA860")
    log.info("EIA-860: %d generators (%d with pipeline history), %d milestones, %d attributes",
             len(p), n_hist, len(m), len(a))
    by = p["status"].value_counts().to_dict()
    log.info("EIA-860: status counts %s", by)
    return len(p)
