"""DUKES Table 5.11: the official list of UK power stations (DESNZ, annual, end of July, OGL v3).

Save the workbook ("DUKES_5.11.xlsx" from the DUKES chapter 5 page) in data/inbox/manual/ and press Update all
data. Files are recognised by "5.11" or "DUKES" in the name; each version is read once.

What is used: the fossil-fuel stations (natural gas and oil: CCGT, open-cycle gas turbines, engines, steam), hydro
and pumped storage stations of the major power producers, with their installed capacity, owner, location and year commissioned, plus the gas,
oil and coal stations the workbook lists as closed or mothballed since 2015 (located from the earlier editions it
includes). Global Energy Monitor lists the same stations unit by unit and is slow to record closures (Corby,
mothballed in 2025, was still 'operating' there), so at sync each GEM gas or oil unit on a DUKES site merges into
the DUKES station (projects/dedup.py, rule F). GEM sites that are not in DUKES stay: they are the industrial
CHP plants and small engines DUKES counts only as totals ('other generators').

Wind, solar, bioenergy, nuclear and batteries are not taken from DUKES: REPD and the GEM nuclear tracker cover them
station by station (and DUKES lists only the major producers' renewables). The workbook's summary totals are kept as a
check (`summary()`), shown in the report beside the database's own totals.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .. import registry
from ..runlog import log
from .normalise import Collector, clean_str, num

SOURCE = "DUKES"
LOADER_VERSION = 2                      # raise when the reader changes, so the file is read again
CLOSURE_FROM = 2015
PUBLISHED = (7, 31)                     # an edition appears at the end of July


def _bng(x, y):
    """British National Grid metres -> (lat, lon) WGS84: pyproj when installed, else the Ordnance Survey
    formulae (inverse transverse Mercator on Airy 1830, then a Helmert shift; within about 5 m)."""
    if x is None or y is None or not (0 < x < 800000 and 0 < y < 1300000):
        return None, None
    from .repd import _bng_to_wgs84
    lat, lon = _bng_to_wgs84(x, y)
    if lat is not None:
        return lat, lon
    return osgb_to_wgs84(x, y)


def osgb_to_wgs84(E: float, N: float) -> tuple[float, float]:
    from math import atan2, cos, radians, degrees, sin, sqrt, tan
    a, b = 6377563.396, 6356256.909
    F0, lat0, lon0, N0, E0 = 0.9996012717, radians(49), radians(-2), -100000, 400000
    e2 = 1 - b * b / (a * a)
    n = (a - b) / (a + b)
    lat, M = lat0, 0.0
    while True:
        lat = (N - N0 - M) / (a * F0) + lat
        M = b * F0 * ((1 + n + 5 / 4 * n ** 2 + 5 / 4 * n ** 3) * (lat - lat0)
                      - (3 * n + 3 * n ** 2 + 21 / 8 * n ** 3) * sin(lat - lat0) * cos(lat + lat0)
                      + (15 / 8 * n ** 2 + 15 / 8 * n ** 3) * sin(2 * (lat - lat0)) * cos(2 * (lat + lat0))
                      - 35 / 24 * n ** 3 * sin(3 * (lat - lat0)) * cos(3 * (lat + lat0)))
        if abs(N - N0 - M) < 1e-5:
            break
    nu = a * F0 / sqrt(1 - e2 * sin(lat) ** 2)
    rho = a * F0 * (1 - e2) / (1 - e2 * sin(lat) ** 2) ** 1.5
    eta2 = nu / rho - 1
    t = tan(lat)
    VII, VIII = t / (2 * rho * nu), t / (24 * rho * nu ** 3) * (5 + 3 * t ** 2 + eta2 - 9 * t ** 2 * eta2)
    IX = t / (720 * rho * nu ** 5) * (61 + 90 * t ** 2 + 45 * t ** 4)
    X, XI = 1 / (cos(lat) * nu), 1 / (cos(lat) * 6 * nu ** 3) * (nu / rho + 2 * t ** 2)
    XII = 1 / (cos(lat) * 120 * nu ** 5) * (5 + 28 * t ** 2 + 24 * t ** 4)
    XIIA = 1 / (cos(lat) * 5040 * nu ** 7) * (61 + 662 * t ** 2 + 1320 * t ** 4 + 720 * t ** 6)
    dE = E - E0
    phi = lat - VII * dE ** 2 + VIII * dE ** 4 - IX * dE ** 6
    lam = lon0 + X * dE - XI * dE ** 3 + XII * dE ** 5 - XIIA * dE ** 7
    # OSGB36 -> WGS84 (Helmert)
    H = 0.0
    nu = a / sqrt(1 - e2 * sin(phi) ** 2)
    x1, y1, z1 = (nu + H) * cos(phi) * cos(lam), (nu + H) * cos(phi) * sin(lam), ((1 - e2) * nu + H) * sin(phi)
    tx, ty, tz, s = 446.448, -125.157, 542.060, -20.4894e-6
    rx, ry, rz = (radians(v / 3600) for v in (0.1502, 0.2470, 0.8421))
    x2 = tx + (1 + s) * x1 - rz * y1 + ry * z1
    y2 = ty + rz * x1 + (1 + s) * y1 - rx * z1
    z2 = tz - ry * x1 + rx * y1 + (1 + s) * z1
    a2, b2 = 6378137.0, 6356752.3142
    e22 = 1 - b2 * b2 / (a2 * a2)
    p = sqrt(x2 ** 2 + y2 ** 2)
    phi2 = atan2(z2, p * (1 - e22))
    for _ in range(10):
        nu2 = a2 / sqrt(1 - e22 * sin(phi2) ** 2)
        phi2 = atan2(z2 + e22 * nu2 * sin(phi2), p)
    return round(degrees(phi2), 6), round(degrees(atan2(y2, x2)), 6)


def _table(xl: pd.ExcelFile, sheet: str) -> pd.DataFrame:
    """A DUKES table sheet: the header is the row that holds 'Site Name' (or 'Site')."""
    raw = pd.read_excel(xl, sheet_name=sheet, header=None)
    for i in range(min(len(raw), 20)):
        vals = [str(v).strip() for v in raw.iloc[i].values]
        if "Site Name" in vals or "Site" in vals:
            df = raw.iloc[i + 1:].copy()
            df.columns = [re.sub(r"\s*\[note \d+\]", "", str(v)).strip() for v in raw.iloc[i].values]
            return df.dropna(how="all")
    raise ValueError(f"{sheet}: no header row with 'Site Name'")


def _col(df, *names):
    for n in names:
        for c in df.columns:
            if re.sub(r"\W", "", c).lower() == re.sub(r"\W", "", n).lower():
                return c
    return None


def _tech(fuel: str, kind: str) -> tuple[str, str]:
    """(technology, sub_technology) for a fossil station."""
    f, k = str(fuel or "").lower(), str(kind or "").lower()
    if "pumped" in f or "pumped" in k:
        return "pumped_hydro", "pumped storage"
    if "hydro" in f:
        return "hydro", kind or "hydro"
    if "coal" in f:
        return "coal_power", kind or "coal"
    if "oil" in f or "diesel" in f:
        return "oil_power", kind or "oil"
    return "gas_power", {"ccgt": "combined cycle", "single cycle": "single cycle"}.get(k, kind or "gas")


def edition(xl: pd.ExcelFile, path: Path) -> tuple[date, str]:
    """(publication date, 'DUKES 2026') from the cover sheet, else the file date."""
    try:
        cover = " ".join(str(v) for v in pd.read_excel(xl, sheet_name=0, header=None)[0].values)
        m = re.search(r"published on \w+ (\d{1,2})(?:st|nd|rd|th)? (\w+) (20\d\d)", cover)
        if m:
            d = pd.Timestamp(f"{m.group(1)} {m.group(2)} {m.group(3)}").date()
            return d, f"DUKES {d.year}"
    except Exception:  # noqa: BLE001 - a cover we cannot read is not fatal
        pass
    d = date.fromtimestamp(path.stat().st_mtime)
    return d, f"DUKES {d.year}"


def read(path: Path):
    """(stations, closures, summary, published, release) from one workbook."""
    xl = pd.ExcelFile(path)
    published, release = edition(xl, path)
    full = next((s for s in xl.sheet_names if "full list" in s.lower()), None)
    if full is None:
        raise ValueError(f"{path.name}: no '5.11 Full list' sheet")
    st = _table(xl, full)
    # earlier editions, newest first, to locate closed stations
    older = sorted((s for s in xl.sheet_names if re.fullmatch(r"DUKES \d{4}", s.strip())), reverse=True)
    chg = next((s for s in xl.sheet_names if "changed" in s.lower()), None)
    closures = _table(xl, chg) if chg else pd.DataFrame()
    summ = next((s for s in xl.sheet_names if "summary" in s.lower()), None)
    summary = pd.read_excel(xl, sheet_name=summ, header=None) if summ else pd.DataFrame()
    return st, closures, older, xl, summary, published, release


def summary(path: Path) -> pd.DataFrame:
    """Table 5.11.A: installed capacity (MW) by generator type and fuel, UK."""
    *_, summ, _, release = read(path)
    rows = []
    gen = None
    for v in summ.values:
        a, b, c = (v[0], v[1], v[2]) if len(v) >= 3 else (None, None, None)
        if isinstance(a, str) and ("producer" in a.lower() or "generator" in a.lower()):
            gen = re.sub(r"\s*\[note \d+\]", "", a).strip()
        mw = num(c)
        if gen and isinstance(b, str) and mw is not None:
            rows.append({"generator": gen, "fuel": b.strip(), "mw": mw, "release": release})
    return pd.DataFrame(rows)


def load(lake, path: Path) -> int:
    st, closures, older, xl, _, published, release = read(path)
    c = {k: _col(st, *v) for k, v in {
        "company": ("Company Name",), "site": ("Site Name",), "tech": ("Technology",), "type": ("Type",),
        "chp": ("CHP",), "fuel": ("Primary Fuel",), "fuel2": ("Secondary Fuel",), "mw": ("InstalledCapacity (MW)", "Installed Capacity (MW)"),
        "grid": ("Grid Connection Type",), "country": ("Country",), "region": ("Region",), "postcode": ("Postcode",),
        "x": ("X-Coordinate",), "y": ("Y-Coordinate",), "year": ("Year Commissioned",), "code": ("DESNZ site code",)}.items()}
    if not c["site"] or not c["mw"]:
        raise ValueError(f"{path.name}: the full list has no Site Name / Installed Capacity columns")
    # fossil-fuel, hydro and pumped storage stations (other renewables and nuclear come from REPD and GEM)
    fossil = st[st[c["tech"]].astype(str).str.contains("fossil|hydro", case=False, regex=True)] if c["tech"] else st
    col = Collector(registry.SOURCE_ID[SOURCE], source_release=release)
    seen = set()
    for r in fossil.to_dict("records"):
        site = clean_str(r.get(c["site"]))
        mw = num(r.get(c["mw"]))
        if not site or mw is None:
            continue
        tech, sub = _tech(r.get(c["fuel"]), r.get(c["type"]))
        lat, lon = _bng(num(r.get(c["x"])), num(r.get(c["y"])))
        key = clean_str(r.get(c["code"])) if c["code"] else None
        uid = f"DUKES:{key or site}"
        country = clean_str(r.get(c["country"]))
        pid = col.add(uid, name=site, technology=tech, sub_technology=sub, status="operating", status_raw="in DUKES 5.11",
                      country_iso3="GBR", region_code="EUROPE", subregion_code="EUROPE:NORTHERN_EUROPE",
                      admin_area=clean_str(r.get(c["region"])) if c["region"] else None,
                      location_text=", ".join(filter(None, [clean_str(r.get(c["region"])) if c["region"] else None, country])) or None,
                      latitude=lat, longitude=lon, onshore_offshore="onshore",
                      capacity_value=mw, capacity_unit="MW", capacity_mw=mw,
                      fuel=clean_str(r.get(c["fuel"])), operator=clean_str(r.get(c["company"])),
                      source_record_id=key or site, confidence=3,
                      source_url="https://www.gov.uk/government/statistics/electricity-chapter-5-digest-of-united-kingdom-energy-statistics-dukes")
        col.milestone(pid, "commissioned", num(r.get(c["year"])) and str(int(num(r.get(c["year"])))))
        for k, key_ in (("chp", "chp"), ("grid", "grid_connection"), ("fuel2", "secondary_fuel"), ("postcode", "postcode")):
            if c[k]:
                col.attr(pid, key_, r.get(c[k]))
        seen.add(re.sub(r"\W", "", site.lower()))
    n_closed = _closures(col, closures, older, xl, seen)
    p, m, a = col.frames()
    lake.write_projects(p, m, a, SOURCE)
    log.info("DUKES 5.11 (%s): %d fossil-fuel, hydro and pumped storage stations, %d closed or mothballed since %d, %.0f MW operating",
             release, len(p) - n_closed, n_closed, CLOSURE_FROM, p.loc[p["status"] == "operating", "capacity_mw"].astype(float).sum())
    return len(p)


def _closures(col: Collector, ch: pd.DataFrame, older: list[str], xl: pd.ExcelFile, seen: set) -> int:
    """Gas, oil and coal stations closed or mothballed since CLOSURE_FROM, placed from the edition that last
    listed them."""
    if ch.empty:
        return 0
    cy, cs, cf, cst, cprev = (_col(ch, "Year of opening/closure, capacity change or conversion"), _col(ch, "Site"),
                              _col(ch, "Fuel"), _col(ch, "Status"), _col(ch, "Previous Capacity (MW)"))
    if not all((cy, cs, cf, cst, cprev)):
        return 0
    ch = ch.assign(_y=pd.to_numeric(ch[cy], errors="coerce"))
    ch = ch[(ch["_y"] >= CLOSURE_FROM) & ch[cst].astype(str).str.contains(r"^(?:closed|mothballed)", case=False, regex=True)
            & ch[cf].astype(str).str.contains("ccgt|ocgt|oil|coal|gas", case=False, regex=True)]
    # a station closed after a later reopening entry is still closed; one reopened after closing is not
    reopened = {re.sub(r"\W", "", str(s).lower()) for s in
                ch[cs][ch[cst].astype(str).str.contains("re-opened", case=False)]}
    tables = {}
    n = 0
    for r in ch.sort_values("_y").to_dict("records"):
        site = clean_str(r[cs])
        k = re.sub(r"\W", "", str(site).lower())
        if not site or k in seen or k in reopened:
            continue
        prev = None
        for sh in older:
            if sh not in tables:
                try:
                    tables[sh] = _table(xl, sh)
                except Exception:  # noqa: BLE001
                    tables[sh] = pd.DataFrame()
            t = tables[sh]
            sc = _col(t, "Site Name") if len(t) else None
            if not sc:
                continue
            names = t[sc].astype(str).map(lambda s: re.sub(r"\W", "", s.lower()))
            hit = t[names.str.startswith(k) | (names == k)]
            if len(hit):
                prev = hit.iloc[0]
                break
        if prev is None:
            log.info("DUKES: %s (closed %d) not found in earlier editions; left out", site, int(r["_y"]))
            continue
        x, y = num(prev.get(_col(t, "X-Coordinate"))), num(prev.get(_col(t, "Y-Coordinate")))
        lat, lon = _bng(x, y)
        tech, sub = _tech(r[cf], prev.get(_col(t, "Type")))
        status = "mothballed" if "mothball" in str(r[cst]).lower() else "retired"
        mw = num(r[cprev])
        pid = col.add(f"DUKES:closed:{site}", name=site, technology=tech, sub_technology=sub, status=status,
                      status_raw=f"{r[cst]} {int(r['_y'])} (DUKES 5.11)", country_iso3="GBR", region_code="EUROPE",
                      subregion_code="EUROPE:NORTHERN_EUROPE",
                      location_text=clean_str(prev.get(_col(t, "Country"))), latitude=lat, longitude=lon,
                      onshore_offshore="onshore", capacity_value=mw, capacity_unit="MW", capacity_mw=mw,
                      operator=clean_str(prev.get(_col(t, "Company Name"))), source_record_id=f"closed:{site}", confidence=3)
        col.milestone(pid, "decommissioned", str(int(r["_y"])), note=str(r.get(_col(ch, "Notes")) or "")[:200] or None)
        seen.add(k)
        n += 1
    return n


# ------------------------------------------------------------------ official totals (5.11.A, 5.15, 5.16)
FUEL_SLUG = {"natural gas": "GAS", "diesel/gas oil": "OIL", "oil": "OIL", "coal": "COAL", "sour gas": "SOUR_GAS",
             "nuclear": "NUCLEAR", "biomass": "BIOMASS", "waste": "WASTE", "biomass and waste": "BIOMASS_WASTE",
             "hydro": "HYDRO", "pumped storage": "PUMPED", "onshore wind": "WIND_ON", "wind (onshore)": "WIND_ON",
             "offshore wind": "WIND_OFF", "wind (offshore)": "WIND_OFF", "solar": "SOLAR", "wave and tidal": "MARINE",
             "geothermal": "GEO", "other fuels": "OTHER", "total": "TOTAL"}
GEN_SLUG = {"major power producer": "MPP", "major power producers": "MPP", "other generators": "OTHER",
            "all generators": "ALL"}
CHP_SLUG = {"'good quality' chp": "CHP_GQ", "other chp": "CHP_OTHER", "non-chp thermal": "NONCHP_THERMAL",
            "total mpp thermal": "THERMAL", "total autogenerator thermal": "THERMAL", "total thermal": "THERMAL",
            "non thermal capacity": "NONTHERMAL_DERATED", "total": "TOTAL"}
TECH512 = {"coal": "COAL", "oil": "OIL", "ocgt and conventional thermal gas": "GAS_OCGT", "ccgt gas": "GAS_CCGT",
           "nuclear - magnox": "NUCLEAR_MAGNOX", "nuclear - pwr": "NUCLEAR_PWR", "nuclear - agr": "NUCLEAR_AGR",
           "hydro (natural flow)": "HYDRO", "wind (onshore)": "WIND_ON", "wind (offshore)": "WIND_OFF", "solar": "SOLAR",
           "bioenergy": "BIO", "other fuels": "OTHER", "pumped storage": "PUMPED", "wave and tidal": "MARINE", "total": "TOTAL"}
NET512 = {"transmission": "TRANS", "distribution": "DIST", "all": "ALL"}
STORE_SLUG = {"pumped storage": "PUMPED", "battery storage": "BATTERY", "other energy storage": "OTHER", "total": "TOTAL"}


def _clean(v) -> str:
    return re.sub(r"\s*\[note \d+\]", "", str(v)).strip()


def _blocks(raw: pd.DataFrame):
    """Yield (title, header row, data rows) for each 'Table ...' block of a DUKES sheet."""
    title, header, rows = None, None, []
    for v in raw.values:
        a = _clean(v[0]) if pd.notna(v[0]) else ""
        if a.lower().startswith("table "):
            if title and header is not None:
                yield title, header, rows
            title, header, rows = a, None, []
            continue
        if title and header is None and a.lower().endswith("type"):
            header = v
            continue
        if title and header is not None and (a or (len(v) > 1 and pd.notna(v[1]))):
            rows.append(v)
    if title and header is not None:
        yield title, header, rows


def _define(code, name, unit, desc):
    registry.define_series(code, name, "capacity_official", unit, SOURCE, native_freq="A", region_code="GBR",
                           agg_method="last", fill_method="ffill", description=desc)


def official_series(path: Path, data_date: date | None) -> pd.DataFrame:
    """Series from the DUKES summary tables in one workbook: 5.11.A (capacity by fuel, as at the data date),
    5.12 (installed capacity by technology for GB, Northern Ireland and the UK, by year),
    5.15.B (CHP and thermal capacity by year), 5.16 (storage capacity, input and output by year)."""
    xl = pd.ExcelFile(path)
    out = []
    for sheet in xl.sheet_names:
        if not re.search(r"5\.1[1256]", sheet):
            continue
        raw = pd.read_excel(xl, sheet_name=sheet, header=None)
        for title, header, rows in _blocks(raw):
            t = title.lower()
            years = {j: int(float(h)) for j, h in enumerate(header) if isinstance(h, (int, float)) and pd.notna(h) and 1990 < float(h) < 2100}
            if t.startswith("table 5.11.a") and data_date:
                for v in rows:
                    gen, fuel, mw = GEN_SLUG.get(_clean(v[0]).lower()), FUEL_SLUG.get(_clean(v[1]).lower()), num(v[2])
                    if gen and fuel and mw is not None:
                        code = f"UK.DUKES.CAP.{gen}.{fuel}"
                        _define(code, f"UK installed capacity, {_clean(v[0]).lower()}: {_clean(v[1])} (DUKES 5.11)", "MW",
                                "DUKES Table 5.11.A; 'other generators' fossil capacities are declared net capacity")
                        out.append((code, data_date, mw))
            elif t.startswith("table 5.12"):
                # 5.12.A Great Britain, .B Northern Ireland, .C UK: installed capacity by connection and type, year end
                area = {"a": "GB", "b": "NI", "c": "UK"}.get(t[len("table 5.12."):][:1])
                if not area:
                    continue
                net = None
                for v in rows:
                    net = NET512.get(_clean(v[0]).lower(), net) if pd.notna(v[0]) else net
                    tech = TECH512.get(_clean(v[1]).lower())
                    if not net or not tech:
                        continue
                    code = f"UK.DUKES.CAP512.{area}.{net}.{tech}"
                    _define(code, f"{ {'GB': 'Great Britain', 'NI': 'Northern Ireland', 'UK': 'UK'}[area]} installed capacity, "
                                  f"{_clean(v[1])}, {_clean(v[0]) if pd.notna(v[0]) else 'all'} (DUKES 5.12)", "MW",
                            "DUKES Table 5.12, all generators, end of December; installed capacity where available")
                    out += [(code, date(y, 12, 31), num(v[j])) for j, y in years.items() if num(v[j]) is not None]
            elif t.startswith("table 5.15.b"):
                for v in rows:
                    gen = GEN_SLUG.get(_clean(v[0]).lower())
                    meas = next((k2 for k, k2 in CHP_SLUG.items() if _clean(v[1]).lower().startswith(k)), None)
                    if not gen or not meas:
                        continue
                    code = f"UK.DUKES.CHP.{gen}.{meas}"
                    _define(code, f"UK {_clean(v[1])}, {_clean(v[0]).lower()} (DUKES 5.15)", "MW", "DUKES Table 5.15.B, year end")
                    out += [(code, date(y, 12, 31), num(v[j])) for j, y in years.items() if num(v[j]) is not None]
            elif t.startswith("table 5.16"):
                what = "CAP" if "capacity" in t else "OUT" if "output" in t else "IN" if "input" in t else None
                unit = "MW" if what == "CAP" else "GWh"
                for v in rows:
                    kind = next((k2 for k, k2 in STORE_SLUG.items() if _clean(v[0]).lower().startswith(k)), None)
                    if not what or not kind:
                        continue
                    code = f"UK.DUKES.STORAGE.{kind}.{what}"
                    _define(code, f"UK {_clean(v[0]).lower()}: {'power capacity' if what == 'CAP' else 'electricity ' + ('output' if what == 'OUT' else 'input')} (DUKES 5.16)",
                            unit, "DUKES Table 5.16; grid-scale batteries only (no behind-the-meter); year end / annual")
                    out += [(code, date(y, 12, 31), num(v[j])) for j, y in years.items() if num(v[j]) is not None]
    return pd.DataFrame(out, columns=["series_code", "obs_date", "value"])


def _data_date(xl: pd.ExcelFile) -> date | None:
    """'annual data including new data as at May 2026' -> 31 May 2026."""
    try:
        cover = " ".join(str(v) for v in pd.read_excel(xl, sheet_name=0, header=None)[0].values)
        m = re.search(r"as at (\w+) (20\d\d)", cover)
        if m:
            return (pd.Timestamp(f"1 {m.group(1)} {m.group(2)}") + pd.offsets.MonthEnd(0)).date()
    except Exception:  # noqa: BLE001
        pass
    return None


def import_inbox(lake, cfg) -> int:
    """Read new DUKES workbooks from inbox/manual (once per file version): 5.11 (power stations and the capacity
    summary), 5.12 (capacity by technology, GB / NI / UK), 5.15 (CHP), 5.16 (storage). Any file with 'DUKES' or '5.1x' in its name; the tables are found by
    their sheet names."""
    folder = Path(cfg.inbox_dir) / "manual"
    if not folder.exists():
        return 0
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in (".xlsx", ".xlsm")
                   and re.search(r"5\.1\d|dukes", p.name, re.I) and not p.name.startswith("~$"))
    st = lake.state()
    seen = st.get("dukes_files", {})
    n = 0
    for path in files:
        h = f"{hashlib.sha1(path.read_bytes()).hexdigest()}:{LOADER_VERSION}"
        if seen.get(path.name) == h:
            continue
        xl = pd.ExcelFile(path)
        published, release = edition(xl, path)
        if any("full list" in s.lower() for s in xl.sheet_names):
            n += load(lake, path)
            st = lake.state()
            st["dukes_edition"] = published.isoformat()
            lake.save_state(st)
        ser = official_series(path, _data_date(xl))
        if len(ser):
            n += lake.write_daily(ser)
            log.info("DUKES %s: %d official figures in %d series from %s", release, len(ser), ser["series_code"].nunique(), path.name)
        seen[path.name] = h
    st = lake.state()
    st["dukes_files"] = seen
    lake.save_state(st)
    return n


def reminder(lake, today: date | None = None) -> dict | None:
    """A new edition is due each year from 1 August."""
    today = today or date.today()
    due_year = today.year if (today.month, today.day) > PUBLISHED else today.year - 1
    have = lake.state().get("dukes_edition")
    if have and pd.Timestamp(have).year >= due_year:
        return None
    return {"key": "dukes_5_11", "due": f"{due_year}-07-31", "have": have,
            "title": f"DUKES {due_year} tables 5.11, 5.12, 5.15 and 5.16",
            "message": f"DESNZ publishes the Digest of UK Energy Statistics each July. From the DUKES chapter 5 page, "
                       f"download 'Power stations in the United Kingdom' (5.11), 'Plant installed capacity' (5.12), 'CHP' (5.15) and "
                       f"'Energy storage' (5.16) "
                       "as Excel, save them in data\\inbox\\manual and click Update all data. They set every gas and oil "
                       "power station and the official totals the database is checked against.",
            "link": "https://www.gov.uk/government/statistics/electricity-chapter-5-digest-of-united-kingdom-energy-statistics-dukes"}
