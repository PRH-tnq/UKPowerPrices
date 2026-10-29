"""UK Renewable Energy Planning Database (DESNZ, quarterly, OGL v3).

Best free source anywhere for lifecycle dates: planning submitted, granted,
refused, appeal, under construction, operational — for every UK renewable and
storage project >150 kW (>1 MW before 2021). Place the CSV or XLSX in
data/inbox/repd/ (latest file is used).
"""
from __future__ import annotations

import glob
from pathlib import Path

import pandas as pd

from .. import registry
from ..runlog import log
from .normalise import Collector, clean_str, find_col, map_status, num

TECH_MAP = {
    "solar photovoltaics": "solar_pv", "solar thermal": "solar_thermal",
    "wind onshore": "wind_onshore", "wind offshore": "wind_offshore",
    "battery": "battery", "pumped storage hydroelectricity": "pumped_hydro",
    "liquid air energy storage": "storage_other", "compressed air energy storage": "storage_other",
    "flywheels": "storage_other", "large hydro": "hydro", "small hydro": "hydro",
    "geothermal": "geothermal", "hot dry rocks (hdr)": "geothermal",
    "shoreline wave": "marine", "tidal barrage and tidal stream": "marine", "tidal lagoon": "marine",
    "hydrogen": "hydrogen", "fuel cell (hydrogen)": "hydrogen",
}
BIO_WORDS = ("biomass", "anaerobic", "landfill", "sewage", "efw", "advanced conversion", "incineration")

MILESTONES = [
    ("planning_submitted", ("Planning Application Submitted",)),
    ("cancelled", ("Planning Application Withdrawn",)),
    ("planning_refused", ("Planning Permission Refused", "Secretary of State - Refusal", "Appeal Refused")),
    ("appeal_lodged", ("Appeal Lodged",)),
    ("appeal_granted", ("Appeal Granted",)),
    ("planning_approved", ("Planning Permission Granted", "Secretary of State - Granted")),
    ("planning_expired", ("Planning Permission Expired",)),
    ("construction_start", ("Under Construction",)),
    ("commissioned", ("Operational",)),
]
ATTRS = [
    ("turbine_capacity_mw", ("Turbine Capacity (MW)", "Turbine Capacity"), "MW"),
    ("turbine_count", ("No. of Turbines",), None),
    ("turbine_height_m", ("Height of Turbines (m)",), "m"),
    ("solar_mounting", ("Mounting Type for Solar",), None),
    ("storage_type", ("Storage Type",), None),
    ("storage_colocation_ref", ("Storage Co-location REPD Ref ID",), None),
    ("cfd_capacity_mw", ("CfD Capacity (MW)", "CfD Capacity"), "MW"),
    ("ro_banding_roc_mwh", ("RO Banding (ROC/MWh)",), "ROC/MWh"),
    ("fit_tariff_p_kwh", ("FiT Tariff (p/kWh)",), "p/kWh"),
    ("chp_enabled", ("CHP Enabled",), None),
    ("community_scheme", ("Share Community Scheme",), None),
    ("planning_authority", ("Planning Authority",), None),
    ("planning_reference", ("Planning Application Reference",), None),
    ("sos_reference", ("Secretary of State Reference",), None),
    ("offshore_wind_round", ("Offshore Wind Round",), None),
    ("judicial_review", ("Judicial Review",), None),
    ("postcode", ("Post Code",), None),
    ("development_status_detail", ("Development Status",), None),
    ("record_last_updated", ("Record Last Updated (dd/mm/yyyy)", "Record Last Updated"), None),
    ("reapplying_new_ref", ("Are they re-applying (New REPD Ref)",), None),
    ("reapplying_old_ref", ("Are they re-applying (Old REPD Ref)",), None),
]


def _tech(raw: str | None) -> str:
    s = (raw or "").strip().lower()
    if s in TECH_MAP:
        return TECH_MAP[s]
    if any(w in s for w in BIO_WORDS):
        return "bioenergy"
    return "other"


def _bng_to_wgs84(x, y):
    try:
        from pyproj import Transformer
    except ImportError:
        return None, None
    if not hasattr(_bng_to_wgs84, "_t"):
        _bng_to_wgs84._t = Transformer.from_crs("EPSG:27700", "EPSG:4326", always_xy=True)
    lon, lat = _bng_to_wgs84._t.transform(x, y)
    return round(lat, 6), round(lon, 6)


def read_repd(path: Path) -> pd.DataFrame:
    if path.suffix.lower() in (".xlsx", ".xls"):
        book = pd.read_excel(path, sheet_name=None)
        # the data sheet is the one with 'Ref ID'
        for df in book.values():
            if any("ref id" in str(c).lower() for c in df.columns):
                return df
        return next(iter(book.values()))
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return pd.read_csv(path, encoding=enc, low_memory=False)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"cannot decode {path}")


def load(lake, cfg) -> int:
    files = sorted(glob.glob(str(cfg.inbox_dir / "repd" / "*.csv")) + glob.glob(str(cfg.inbox_dir / "repd" / "*.xlsx")),
                   key=lambda f: Path(f).stat().st_mtime)
    if not files:
        log.info("REPD: no file in inbox/repd — skipping")
        return 0
    path = Path(files[-1])
    df = read_repd(path)
    cols = df.columns
    c_id = find_col(cols, "Ref ID", required=True)
    c_name = find_col(cols, "Site Name", required=True)
    c_tech = find_col(cols, "Technology Type", required=True)
    c_cap = find_col(cols, "Installed Capacity (MWelec)", "Installed Capacity")
    c_stat = find_col(cols, "Development Status (short)", "Development Status")
    c_op = find_col(cols, "Operator (or Applicant)", "Operator")
    c_cfd = find_col(cols, "CfD Allocation Round")
    c_ro = find_col(cols, "RO Banding (ROC/MWh)")
    c_fit = find_col(cols, "FiT Tariff (p/kWh)")
    c_x, c_y = find_col(cols, "X-coordinate"), find_col(cols, "Y-coordinate")
    c_county, c_region, c_country = find_col(cols, "County"), find_col(cols, "Region"), find_col(cols, "Country")
    c_addr = find_col(cols, "Address")
    ms_cols = [(m, [find_col(cols, s) for s in syns]) for m, syns in MILESTONES]
    attr_cols = [(k, find_col(cols, *syns), u) for k, syns, u in ATTRS]

    col = Collector(registry.SOURCE_ID["REPD"], source_release=path.stem)
    for r in df.to_dict("records"):
        ref = clean_str(r.get(c_id), 40)
        name = clean_str(r.get(c_name))
        if not ref or not name:
            continue
        tech = _tech(r.get(c_tech))
        lat = lon = None
        x, y = num(r.get(c_x)) if c_x else None, num(r.get(c_y)) if c_y else None
        if x and y and 0 < x < 800000 and 0 < y < 1300000:
            lat, lon = _bng_to_wgs84(x, y)
        cap = num(r.get(c_cap)) if c_cap else None
        revenue = ("CfD" if c_cfd and clean_str(r.get(c_cfd)) else
                   "RO" if c_ro and clean_str(r.get(c_ro)) else
                   "FiT" if c_fit and clean_str(r.get(c_fit)) else None)
        status_raw = clean_str(r.get(c_stat), 120) if c_stat else None
        pid = col.add(
            f"REPD:{ref}", name=name, technology=tech, sub_technology=clean_str(r.get(c_tech), 120),
            status=map_status(status_raw), status_raw=status_raw, country_iso3="GBR",
            region_code="EUROPE", subregion_code="EUROPE:NORTHERN_EUROPE",
            admin_area=clean_str(r.get(c_county), 160) if c_county else None,
            location_text=", ".join(filter(None, [clean_str(r.get(c_addr)) if c_addr else None,
                                                  clean_str(r.get(c_region)) if c_region else None,
                                                  clean_str(r.get(c_country)) if c_country else None]))[:255] or None,
            latitude=lat, longitude=lon,
            onshore_offshore="offshore" if tech == "wind_offshore" or tech == "marine" else "onshore",
            capacity_value=cap, capacity_unit="MW" if cap is not None else None, capacity_mw=cap,
            operator=clean_str(r.get(c_op)) if c_op else None, revenue_model=revenue,
            support_scheme=revenue, cfd_round=clean_str(r.get(c_cfd), 40) if c_cfd else None,
            source_record_id=ref, confidence=3,
            source_url="https://www.gov.uk/government/publications/renewable-energy-planning-database-quarterly-extract")
        for m, cs in ms_cols:
            vals = [r.get(c) for c in cs if c]
            for v in vals:
                before = len(col.milestones)
                col.milestone(pid, m, v, dayfirst=True)
                if len(col.milestones) > before:
                    break
        for key, c, unit in attr_cols:
            if c:
                col.attr(pid, key, r.get(c), unit)

    p, m, a = col.frames()
    lake.write_projects(p, m, a, "REPD")
    log.info("REPD: %d projects, %d milestones, %d attributes from %s", len(p), len(m), len(a), path.name)
    return len(p)
