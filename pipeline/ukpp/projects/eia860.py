"""US EIA-860 generator inventory (annual, public domain).

Unit-level operating, proposed and retired generators with operating month,
planned online date, retirement date — including batteries with MWh. Drop the
annual zip (or its extracted 3_1_Generator / 3_4_Energy_Storage / 2___Plant
workbooks) into data/inbox/eia860/.
"""
from __future__ import annotations

import glob
import io
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd

from .. import registry
from ..runlog import log
from .normalise import Collector, clean_str, find_col, num

TECH = [
    ("offshore wind", "wind_offshore"), ("wind", "wind_onshore"), ("solar thermal", "solar_thermal"),
    ("solar", "solar_pv"), ("batter", "battery"), ("pumped storage", "pumped_hydro"),
    ("flywheel", "storage_other"), ("hydro", "hydro"), ("nuclear", "nuclear"),
    ("natural gas", "gas_power"), ("other gases", "gas_power"), ("coal", "coal_power"),
    ("petroleum", "oil_power"), ("geothermal", "geothermal"), ("biomass", "bioenergy"), ("wood", "bioenergy"),
    ("landfill", "bioenergy"), ("municipal", "bioenergy"), ("hydrokinetic", "marine"),
]
SHEET_STATUS = {"operable": "operating", "proposed": None, "retired": "retired"}


def _tech(raw) -> str:
    s = str(raw or "").lower()
    for k, v in TECH:
        if k in s:
            return v
    return "other"


def _read_book(blob: bytes | Path) -> dict[str, pd.DataFrame]:
    src = io.BytesIO(blob) if isinstance(blob, bytes) else blob
    raw = pd.read_excel(src, sheet_name=None, header=None)
    out = {}
    for name, df in raw.items():
        hdr = next((i for i in range(min(5, len(df)))
                    if any(str(v).strip() in ("Plant Code", "Plant ID") for v in df.iloc[i].tolist())), None)
        if hdr is None:
            continue
        d = df.iloc[hdr + 1:].copy()
        d.columns = [str(c).strip() for c in df.iloc[hdr].tolist()]
        out[name] = d.reset_index(drop=True)
    return out


def _collect_books(folder: Path) -> dict[str, dict[str, pd.DataFrame]]:
    books = {}
    for f in sorted(folder.glob("*")):
        if f.suffix.lower() == ".zip":
            with zipfile.ZipFile(f) as z:
                for n in z.namelist():
                    low = n.lower()
                    if low.endswith(".xlsx") and ("generator" in low or "energy_storage" in low or "plant" in low):
                        books[Path(n).name] = _read_book(z.read(n))
        elif f.suffix.lower() == ".xlsx":
            books[f.name] = _read_book(f)
    return books


def _ym(y, m):
    yy, mm = num(y), num(m)
    if not yy or not (1900 < yy < 2100):
        return None, None
    if mm and 1 <= mm <= 12:
        return date(int(yy), int(mm), 15), "month"
    return date(int(yy), 7, 1), "year"


def load(lake, cfg) -> int:
    folder = cfg.inbox_dir / "eia860"
    if not folder.exists() or not any(folder.iterdir()):
        log.info("EIA-860: no files in inbox/eia860 — skipping")
        return 0
    books = _collect_books(folder)
    plants, gens, storage = {}, [], {}
    for name, sheets in books.items():
        low = name.lower()
        for sname, df in sheets.items():
            if "plant" in low and "generator" not in low:
                pc = find_col(df.columns, "Plant Code")
                for r in df.to_dict("records"):
                    plants[str(r.get(pc))] = r
            elif "energy_storage" in low:
                pc, gc = find_col(df.columns, "Plant Code"), find_col(df.columns, "Generator ID")
                ec = find_col(df.columns, "Nameplate Energy Capacity (MWh)", "Energy Capacity")
                for r in df.to_dict("records"):
                    storage[f"{r.get(pc)}-{r.get(gc)}"] = num(r.get(ec)) if ec else None
            elif "generator" in low:
                kind = next((k for k in SHEET_STATUS if k in sname.lower()), None)
                if kind:
                    gens.append((kind, df))
    col = Collector(registry.SOURCE_ID["EIA860"], source_release=next(iter(books), "")[-9:-5])
    for kind, df in gens:
        cols = df.columns
        c = {k: find_col(cols, *s) for k, s in dict(
            plant=("Plant Code",), pname=("Plant Name",), gen=("Generator ID",), tech=("Technology",),
            cap=("Nameplate Capacity (MW)",), status=("Status",), util=("Utility Name",), state=("State",),
            county=("County",), opm=("Operating Month",), opy=("Operating Year",),
            curm=("Current Month",), cury=("Current Year",), effm=("Effective Month",), effy=("Effective Year",),
            retm=("Retirement Month",), rety=("Retirement Year",), prm=("Planned Retirement Month",),
            pry=("Planned Retirement Year",), fuel=("Energy Source 1",), pm=("Prime Mover",),
            own=("Ownership",)).items()}
        for r in df.to_dict("records"):
            plant, gen = clean_str(r.get(c["plant"]), 20), clean_str(r.get(c["gen"]), 20)
            if not plant or not gen:
                continue
            tech = _tech(r.get(c["tech"]))
            p = plants.get(plant, {})
            cap = num(r.get(c["cap"]))
            key = f"{plant}-{gen}"
            mwh = storage.get(key)
            status = SHEET_STATUS[kind]
            sraw = clean_str(r.get(c["status"]), 120)
            if status is None:  # proposed: EIA status codes P, L, T, U, V, TS, OT
                code = (sraw or "").split()[0].upper() if sraw else ""
                status = {"P": "announced", "L": "pre_permit", "T": "permitted", "U": "construction",
                          "V": "construction", "TS": "construction", "OT": "unknown"}.get(code, "announced")
            pid = col.add(
                f"EIA860:{key}", parent_uid=f"EIA860:{plant}", name=clean_str(r.get(c["pname"])) or f"Plant {plant}",
                phase_name=f"Generator {gen}", technology=tech, sub_technology=clean_str(r.get(c["tech"]), 120),
                status=status, status_raw=sraw, country_iso3="USA", region_code="NORTH_AMERICA",
                subregion_code="NORTH_AMERICA:NORTHERN_AMERICA",
                admin_area=clean_str(r.get(c["state"]), 160), location_text=clean_str(r.get(c["county"])),
                latitude=num(p.get("Latitude")), longitude=num(p.get("Longitude")),
                onshore_offshore="offshore" if tech == "wind_offshore" else "onshore",
                capacity_value=cap, capacity_unit="MW" if cap is not None else None, capacity_mw=cap,
                storage_mwh=mwh, duration_h=(mwh / cap) if (mwh and cap) else None,
                fuel=clean_str(r.get(c["fuel"]), 40), operator=clean_str(r.get(c["util"])),
                source_record_id=key, confidence=3, source_url="https://www.eia.gov/electricity/data/eia860/")
            if kind in ("operable", "retired"):
                d, prec = _ym(r.get(c["opy"]), r.get(c["opm"]))
                if d:
                    col.milestones.append(dict(project_id=pid, milestone="commissioned", source_id=col.source_id,
                                               event_date=d, date_precision=prec, is_estimate=0, note=None))
            if kind == "proposed":
                d, prec = _ym(r.get(c["cury"]) or r.get(c["effy"]), r.get(c["curm"]) or r.get(c["effm"]))
                if d:
                    col.milestones.append(dict(project_id=pid, milestone="commissioned", source_id=col.source_id,
                                               event_date=d, date_precision=prec, is_estimate=1,
                                               note="planned operation date"))
            if kind == "retired":
                d, prec = _ym(r.get(c["rety"]), r.get(c["retm"]))
                if d:
                    col.milestones.append(dict(project_id=pid, milestone="decommissioned", source_id=col.source_id,
                                               event_date=d, date_precision=prec, is_estimate=0, note=None))
            elif c["pry"] and num(r.get(c["pry"])):
                d, prec = _ym(r.get(c["pry"]), r.get(c["prm"]))
                if d:
                    col.milestones.append(dict(project_id=pid, milestone="decommissioned", source_id=col.source_id,
                                               event_date=d, date_precision=prec, is_estimate=1,
                                               note="planned retirement"))
            col.attr(pid, "prime_mover", r.get(c["pm"]))
            col.attr(pid, "ownership_type", r.get(c["own"]))
    p, m, a = col.frames()
    lake.write_projects(p, m, a, "EIA860")
    log.info("EIA-860: %d generators, %d milestones", len(p), len(m))
    return len(p)
