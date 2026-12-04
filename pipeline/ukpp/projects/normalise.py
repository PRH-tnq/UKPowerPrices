"""Shared normalisation for project sources: technology, status, geography,
dates and flexible column matching (tracker column names drift between
releases, so we match by synonyms rather than exact headers)."""
from __future__ import annotations

import csv
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import PROJECT_DIR
from ..ids import project_id

SEED_COUNTRIES = PROJECT_DIR / "db" / "seed" / "countries.csv"

# canonical technology -> (sector, tech_group used for capacity rollups)
TECH = {
    "solar_pv": ("renewable", "SOLAR"), "solar_thermal": ("renewable", "SOLAR"),
    "wind_onshore": ("renewable", "WIND_ON"), "wind_offshore": ("renewable", "WIND_OFF"),
    "hydro": ("renewable", "HYDRO"), "bioenergy": ("renewable", "BIO"), "geothermal": ("renewable", "GEO"),
    "marine": ("renewable", "MARINE"),
    "battery": ("storage", "STORAGE_BATT"), "pumped_hydro": ("storage", "STORAGE_PHS"),
    "storage_other": ("storage", "STORAGE_OTHER"),
    "gas_power": ("thermal_power", "GAS_POWER"), "oil_power": ("thermal_power", "OIL_POWER"),
    "coal_power": ("thermal_power", "COAL_POWER"), "nuclear": ("nuclear", "NUCLEAR"),
    "oil_field": ("oil_gas", "OIL_FIELD"), "gas_field": ("oil_gas", "GAS_FIELD"),
    "oil_gas_field": ("oil_gas", "OILGAS_FIELD"),
    "lng_export": ("oil_gas", "LNG_EXPORT"), "lng_import": ("oil_gas", "LNG_IMPORT"),
    "gas_pipeline": ("oil_gas", "GAS_PIPELINE"), "oil_pipeline": ("oil_gas", "OIL_PIPELINE"),
    "hydrogen": ("other", "HYDROGEN"), "other": ("other", "OTHER"),
}

STATUS_MAP = [
    # (regex on lower-cased raw status, canonical) — ORDER MATTERS: first match wins.
    (r"pre-?construction|awaiting construction", "permitted"),
    (r"^revised|superseded", "cancelled"),          # REPD: replaced by a resubmitted application
    (r"^(operat|commission|in operation|online|producing|active|existing)", "operating"),
    (r"(under construction|construction|^installing)", "construction"),
    (r"(\bfid\b|final investment)", "fid"),
    (r"(retired|decommission|closed|ceased|dismantled)", "retired"),
    (r"(cancel|refused|withdrawn|rejected)", "cancelled"),
    (r"(shelved|on hold|suspended|abandoned|expired)", "shelved"),
    (r"(mothball|idle|shut.?in)", "mothballed"),
    (r"(consented|permitted|approved|granted|^permit)", "permitted"),
    (r"(pre-?permit|application submitted|in planning|scoping|appeal lodged|awaiting decision|planning)", "pre_permit"),
    (r"(announc|proposed|concept|discovered|development|prospective|exploration)", "announced"),
]


def map_status(raw) -> str:
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return "unknown"
    s = str(raw).strip().lower()
    for pat, canon in STATUS_MAP:
        if re.search(pat, s):
            return canon
    return "unknown"


def tech_group(tech: str) -> str:
    return TECH.get(tech, ("other", "OTHER"))[1]


def sector_of(tech: str) -> str:
    return TECH.get(tech, ("other", "OTHER"))[0]


# ------------------------------------------------------------------ geography
@lru_cache(maxsize=1)
def _countries():
    by_name, by_iso3 = {}, {}
    with open(SEED_COUNTRIES, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            by_iso3[r["iso3"]] = r
            by_name[r["name"].lower()] = r
    aliases = {
        "united kingdom": "GBR", "uk": "GBR", "great britain": "GBR", "england": "GBR", "scotland": "GBR",
        "wales": "GBR", "northern ireland": "GBR", "united states": "USA", "usa": "USA",
        "united states of america": "USA", "russia": "RUS", "south korea": "KOR", "korea, republic of": "KOR",
        "north korea": "PRK", "iran": "IRN", "vietnam": "VNM", "viet nam": "VNM", "taiwan": "TWN",
        "turkey": "TUR", "türkiye": "TUR", "czech republic": "CZE", "czechia": "CZE", "laos": "LAO",
        "syria": "SYR", "bolivia": "BOL", "venezuela": "VEN", "tanzania": "TZA", "moldova": "MDA",
        "dr congo": "COD", "democratic republic of the congo": "COD", "republic of the congo": "COG",
        "côte d'ivoire": "CIV", "cote d'ivoire": "CIV", "ivory coast": "CIV", "brunei": "BRN",
        "palestine": "PSE", "kosovo": "XKX", "macedonia": "MKD", "north macedonia": "MKD", "eswatini": "SWZ",
        "the gambia": "GMB", "gambia": "GMB", "micronesia": "FSM", "cape verde": "CPV", "east timor": "TLS",
    }
    for k, iso in aliases.items():
        if iso in by_iso3:
            by_name[k] = by_iso3[iso]
    return by_name, by_iso3


def country_iso3(name) -> str | None:
    if name is None or (isinstance(name, float) and np.isnan(name)):
        return None
    s = str(name).strip()
    by_name, by_iso3 = _countries()
    if len(s) == 3 and s.upper() in by_iso3:
        return s.upper()
    r = by_name.get(s.lower())
    if r is None and "/" in s:      # GEM multi-country, e.g. "Norway/United Kingdom"
        r = by_name.get(s.split("/")[0].strip().lower())
    return r["iso3"] if r else None


def continent_of(iso3: str | None) -> str | None:
    if not iso3:
        return None
    r = _countries()[1].get(iso3)
    return r["continent"].upper().replace(" ", "_") if r else None


def region_rows() -> list[dict]:
    """Rows for the `region` table: GLOBAL > continents > countries.
    Subregions are added by loaders that publish them (GEM)."""
    _, by_iso3 = _countries()
    rows = [dict(code="GLOBAL", name="World", level="global", parent_code=None, iso2=None)]
    for cont in sorted({r["continent"] for r in by_iso3.values()}):
        rows.append(dict(code=cont.upper().replace(" ", "_"), name=cont, level="continent",
                         parent_code="GLOBAL", iso2=None))
    for iso3, r in sorted(by_iso3.items()):
        rows.append(dict(code=iso3, name=r["name"], level="country",
                         parent_code=r["continent"].upper().replace(" ", "_"), iso2=r["iso2"]))
    # the GB electricity market: the UK without Northern Ireland (capacity series *.GB, projects/rollup.py)
    rows.append(dict(code="GB", name="Great Britain (UK excluding Northern Ireland)", level="zone",
                     parent_code="GBR", iso2=None))
    return rows


def subregion_code(continent: str | None, sub: str | None) -> str | None:
    if not sub or (isinstance(sub, float) and np.isnan(sub)):
        return None
    slug = re.sub(r"[^A-Z0-9]+", "_", str(sub).upper()).strip("_")
    return f"{continent or 'GLOBAL'}:{slug}"[:48]


# ------------------------------------------------------------------ dates
def parse_date(v, dayfirst=True):
    """Return (date, precision) or (None, None). Handles datetimes, Excel serials,
    'YYYY', 'YYYY-MM', 'Q3 2024', 'dd/mm/yyyy'. Year-only -> 1 July (mid-year)."""
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NaT:
        return None, None
    if isinstance(v, (pd.Timestamp, date)):
        return pd.Timestamp(v).date(), "day"
    if isinstance(v, (int, float, np.integer, np.floating)):
        f = float(v)
        if 1900 <= f <= 2100 and f == int(f):
            return date(int(f), 7, 1), "year"
        if 20000 < f < 80000:  # Excel serial
            return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=f)).date(), "day"
        return None, None
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "n/a", "na", "-", "unknown", "tbd", "nat"):
        return None, None
    m = re.fullmatch(r"(\d{4})(?:\.0)?", s)
    if m:
        y = int(m.group(1))
        return (date(y, 7, 1), "year") if 1900 <= y <= 2100 else (None, None)
    m = re.fullmatch(r"[Qq]([1-4])[\s/-]*(\d{4})|(\d{4})[\s/-]*[Qq]([1-4])", s)
    if m:
        q = int(m.group(1) or m.group(4)); y = int(m.group(2) or m.group(3))
        return date(y, 3 * q - 1, 15), "quarter"
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), 15), "month"
    m = re.fullmatch(r"(\d{4})\s*[-–]\s*(\d{4})", s)   # ranges like 2027-2028 -> start year, estimate
    if m:
        return date(int(m.group(1)), 7, 1), "year"
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:                                        # ISO: year first, never day-first
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), "day"
        except ValueError:
            return None, None
    try:
        ts = pd.to_datetime(s, dayfirst=dayfirst, errors="raise")
        return ts.date(), "day"
    except Exception:
        return None, None


# ------------------------------------------------------------------ columns
def norm_col(c: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(c).lower()).strip()


def find_col(columns, *synonyms, required=False):
    """First column whose normalised name equals, then contains, a synonym."""
    normed = {norm_col(c): c for c in columns}
    for syn in synonyms:
        n = norm_col(syn)
        if n in normed:
            return normed[n]
    for syn in synonyms:
        n = norm_col(syn)
        for k, orig in normed.items():
            if n and n in k:
                return orig
    if required:
        raise KeyError(f"none of {synonyms} in columns {list(columns)[:40]}")
    return None


def num(v):
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", "").strip())
        return None if np.isnan(f) else f
    except (ValueError, TypeError):
        return None


def clean_str(v, maxlen=255):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    s = str(v).strip()
    return s[:maxlen] if s and s.lower() not in ("nan", "none", "n/a", "unknown", "-") else None


# ------------------------------------------------------------------ builder
PROJECT_COLS = [
    "id", "uid", "parent_uid", "name", "phase_name", "sector", "technology", "sub_technology", "status",
    "status_raw", "country_iso3", "region_code", "subregion_code", "admin_area", "location_text",
    "latitude", "longitude", "onshore_offshore", "capacity_value", "capacity_unit", "capacity_mw",
    "storage_mwh", "duration_h", "fuel", "discovery_year", "reserves_oil_mmbbl", "reserves_gas_bcm",
    "production_oil_kbpd", "production_gas_mmcfd", "operator", "owners", "developer", "epc_contractor",
    "offtaker", "revenue_model", "support_scheme", "cfd_round", "strike_price", "strike_price_unit",
    "capex_value", "capex_currency", "capex_year", "primary_source_id", "source_record_id",
    "source_release", "source_url", "confidence",
]


class Collector:
    """Accumulates normalised rows for one source load."""

    def __init__(self, source_id: int, source_release: str | None = None):
        self.source_id = source_id
        self.release = source_release
        self.projects, self.milestones, self.attributes = [], [], []

    def add(self, uid: str, **fields) -> int:
        pid = project_id(uid)
        tech = fields.get("technology", "other")
        row = {c: None for c in PROJECT_COLS}
        row.update(fields)
        row.update(id=pid, uid=uid, sector=fields.get("sector") or sector_of(tech),
                   primary_source_id=self.source_id, source_release=self.release)
        row.setdefault("confidence", 2)
        if row["confidence"] is None:
            row["confidence"] = 2
        if row.get("onshore_offshore") is None:
            row["onshore_offshore"] = "unknown"
        if row.get("country_iso3") and not row.get("region_code"):
            row["region_code"] = continent_of(row["country_iso3"])
        self.projects.append(row)
        return pid

    def milestone(self, pid: int, milestone: str, value, estimate=False, note=None, dayfirst=True):
        d, prec = parse_date(value, dayfirst=dayfirst)
        if d is None or d.year < 1900 or d.year > 2100:
            return
        if not estimate and pd.Timestamp(d) > pd.Timestamp.today().normalize() + pd.Timedelta(days=31):
            estimate = True        # a date in the future cannot have happened (e.g. REPD's planning expiry dates)
        self.milestones.append(dict(project_id=pid, milestone=milestone, source_id=self.source_id,
                                    event_date=d, date_precision=prec, is_estimate=int(estimate), note=note))

    def attr(self, pid: int, key: str, value, unit=None):
        if value is None or (isinstance(value, float) and np.isnan(value)):
            return
        s = str(value).strip()
        if not s or s.lower() in ("nan", "none", "n/a", "-"):
            return
        n = num(value)
        self.attributes.append(dict(project_id=pid, attr_key=key[:80], source_id=self.source_id,
                                    value_text=s[:1000], value_num=n, unit=unit))

    def frames(self):
        p = pd.DataFrame(self.projects, columns=PROJECT_COLS).drop_duplicates("uid", keep="last")
        m = pd.DataFrame(self.milestones, columns=["project_id", "milestone", "source_id", "event_date",
                                                   "date_precision", "is_estimate", "note"])
        m = m.drop_duplicates(["project_id", "milestone", "source_id"], keep="last")
        m = derive_first_mention(m)
        a = pd.DataFrame(self.attributes, columns=["project_id", "attr_key", "source_id", "value_text",
                                                   "value_num", "unit"])
        a = a.drop_duplicates(["project_id", "attr_key", "source_id"], keep="last")
        return p, m, a


def derive_first_mention(milestones: pd.DataFrame) -> pd.DataFrame:
    """first_mention = earliest dated milestone when no source gave one explicitly."""
    if milestones.empty:
        return milestones
    have = set(milestones.loc[milestones["milestone"] == "first_mention", "project_id"])
    m = milestones[~milestones["project_id"].isin(have) & (milestones["is_estimate"] == 0)]
    if m.empty:
        return milestones
    idx = m.groupby("project_id")["event_date"].idxmin()
    first = m.loc[idx].copy()
    first["milestone"] = "first_mention"
    first["note"] = "derived: earliest recorded milestone"
    return pd.concat([milestones, first], ignore_index=True)
