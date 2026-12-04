"""Corrections applied to project records wherever they are used (database sync, capacity series, forecast).

The lake keeps each source's rows as published; these are applied on top, so a fresh import never undoes them.

uk_nation   For UK records: ENG, SCT, WLS or NIR. REPD gives the country; GEM trackers give it as the state /
            province (England, Scotland, Wales, Northern Ireland); otherwise it is placed from the coordinates
            (a coarse outline of Northern Ireland). Northern Ireland is part of the all-island Single Electricity
            Market, not the GB market, so GB totals and the GB forecast leave NIR out.

Nuclear     GEM's nuclear tracker gives each reactor's gross design capacity (Sizewell B 1,250 MW). What a reactor
            sends to the grid is its net capacity (1,198 MW), the figure DESNZ, NESO and the IAEA use. UK reactors
            are set to the net capacity in the World Nuclear Association reactor database (from IAEA PRIS),
            checked 2026-12-04; the gross figure is kept as the attribute capacity_gross_mw. Sizewell C is not in
            that database and keeps GEM's figure.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

VERSION = 1            # raise when a correction changes, so the next sync resends the UK records
NUCLEAR_SOURCE = "World Nuclear Association reactor database (IAEA PRIS), net MWe, checked 2026-12-04"
# GEM nuclear unit id -> (reactor, net MWe)
NUCLEAR_NET = {
    "G100000500553": ("Berkeley 1", 138), "G100000500554": ("Berkeley 2", 138),
    "G100000500569": ("Bradwell 1", 123), "G100000500570": ("Bradwell 2", 123),
    "G100000500577": ("Calder Hall 1", 50), "G100001017725": ("Calder Hall 2", 50),
    "G100001017726": ("Calder Hall 3", 50), "G100000500580": ("Calder Hall 4", 50),
    "G100000500584": ("Chapelcross 1", 48), "G100000500585": ("Chapelcross 2", 48),
    "G100000500586": ("Chapelcross 3", 48), "G100001017727": ("Chapelcross 4", 48),
    "G100000500610": ("Dounreay DFR", 11), "G100000500556": ("Dounreay PFR", 234),
    "G100000501021": ("Dungeness A 1", 225), "G100000501022": ("Dungeness A 2", 225),
    "G100000501023": ("Dungeness B 1", 545), "G100000501024": ("Dungeness B 2", 545),
    "G100000501025": ("Hartlepool A 1", 590), "G100000501026": ("Hartlepool A 2", 595),
    "G100000501027": ("Heysham A 1", 485), "G100000501028": ("Heysham A 2", 575),
    "G100000501029": ("Heysham B 1", 620), "G100000501030": ("Heysham B 2", 620),
    "G100000501031": ("Hinkley Point A 1", 235), "G100000501032": ("Hinkley Point A 2", 235),
    "G100000501033": ("Hinkley Point B 1", 485), "G100000501034": ("Hinkley Point B 2", 480),
    "G100000501035": ("Hinkley Point C 1", 1630), "G100000501036": ("Hinkley Point C 2", 1630),
    "G100000501037": ("Hunterston A 1", 150), "G100000501038": ("Hunterston A 2", 150),
    "G100000501039": ("Hunterston B 1", 490), "G100000501040": ("Hunterston B 2", 495),
    "G100000501041": ("Oldbury A 1", 217), "G100000501042": ("Oldbury A 2", 217),
    "G100000501043": ("Sizewell A 1", 210), "G100000501044": ("Sizewell A 2", 210),
    "G100000501045": ("Sizewell B", 1198),
    "G100000500434": ("Torness 1", 595), "G100000500435": ("Torness 2", 605),
    "G100000500521": ("Trawsfynydd 1", 195), "G100000500522": ("Trawsfynydd 2", 195),
    "G100000500598": ("Windscale AGR", 24), "G100000500574": ("Winfrith SGHWR", 92),
    "G100000500430": ("Wylfa 1", 490), "G100000500396": ("Wylfa 2", 490),
}

# UK nuclear: announced end of generation for operating reactors, and expected start (with the probability used in
# the central forecast) for new ones. Reactors without an entry and without a consent and investment decision are
# not counted. Checked 2026-12-04:
#   AGR closures: EDF 2025 fleet update (Heysham 1, Hartlepool to March 2028; Heysham 2, Torness to March 2030).
#   Sizewell B: no closure date; EDF is seeking an extension from 2035 to 2055 (assumed to run).
#   Hinkley Point C: unit 1 start-up 2030 (EDF, Feb 2026); unit 2 a year later (EDF's unit spacing). p 0.9.
#   Sizewell C: FID July 2025; "generation to begin from the mid-to-late 2030s" (DESNZ business case). p 0.8.
#   Wylfa SMRs: site chosen Nov 2025, "grid by the mid-2030s", no investment decision yet. p 0.4.
#   Other SMRs (North Teesside, Cumbria, Llynfi, Wylfa units 4-8): announced only: not counted.
NUCLEAR_SCHEDULE = {
    "G100000501025": {"close": "2028-03-31"}, "G100000501026": {"close": "2028-03-31"},      # Hartlepool
    "G100000501027": {"close": "2028-03-31"}, "G100000501028": {"close": "2028-03-31"},      # Heysham 1
    "G100000501029": {"close": "2030-03-31"}, "G100000501030": {"close": "2030-03-31"},      # Heysham 2
    "G100000500434": {"close": "2030-03-31"}, "G100000500435": {"close": "2030-03-31"},      # Torness
    "G100000501035": {"online": "2030-07-01", "p": 0.9}, "G100000501036": {"online": "2031-07-01", "p": 0.9},   # Hinkley C
    "G100001017733": {"online": "2037-01-01", "p": 0.8}, "G100001017734": {"online": "2038-01-01", "p": 0.8},   # Sizewell C
    "G100001094936": {"online": "2036-07-01", "p": 0.4}, "G100001095041": {"online": "2037-07-01", "p": 0.4},   # Wylfa SMR 1-2
    "G100001095042": {"online": "2038-07-01", "p": 0.4},                                                        # Wylfa SMR 3
}

NATIONS = {"england": "ENG", "scotland": "SCT", "wales": "WLS", "northern ireland": "NIR"}
# Northern Ireland, coarse outline (lon, lat): leaves out the Mull of Kintyre (55.29 N) and Galloway (-5.0 E)
NI_OUTLINE = [(-8.18, 54.47), (-7.55, 54.12), (-6.62, 54.03), (-6.05, 54.02), (-5.43, 54.38), (-5.45, 54.72),
              (-5.75, 55.00), (-6.12, 55.24), (-6.95, 55.24), (-7.25, 55.07), (-7.55, 54.75), (-8.18, 54.47)]
# rough GB nations by coordinates, used only when a record names none
WALES_OUTLINE = [(-4.70, 53.43), (-3.08, 53.36), (-2.92, 53.20), (-3.12, 52.90), (-2.98, 52.55), (-3.12, 52.33),
                 (-2.98, 52.10), (-2.65, 51.85), (-2.65, 51.60), (-3.15, 51.38), (-4.30, 51.55), (-5.35, 51.70),
                 (-4.70, 52.10), (-4.10, 52.90), (-4.80, 52.75), (-4.70, 53.43)]
SCOTLAND_SOUTH = [(-5.2, 54.6), (-3.0, 54.95), (-2.5, 55.08), (-2.0, 55.8)]   # border, west to east (lon, lat)


def _in_poly(lon: np.ndarray, lat: np.ndarray, poly) -> np.ndarray:
    inside = np.zeros(len(lon), dtype=bool)
    xs, ys = np.array([p[0] for p in poly]), np.array([p[1] for p in poly])
    j = len(poly) - 1
    for i in range(len(poly)):
        cond = ((ys[i] > lat) != (ys[j] > lat)) & (lon < (xs[j] - xs[i]) * (lat - ys[i]) / (ys[j] - ys[i] + 1e-12) + xs[i])
        inside ^= cond
        j = i
    return inside


def _from_coords(lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    out = np.full(len(lon), None, dtype=object)
    ok = np.isfinite(lon) & np.isfinite(lat)
    ni = ok & _in_poly(lon, lat, NI_OUTLINE)
    border = np.interp(lon, [p[0] for p in SCOTLAND_SOUTH], [p[1] for p in SCOTLAND_SOUTH])
    sct = ok & ~ni & (lat > border)
    wls = ok & ~ni & ~sct & _in_poly(lon, lat, WALES_OUTLINE)
    out[ok] = "ENG"
    out[wls] = "WLS"
    out[sct] = "SCT"
    out[ni] = "NIR"
    return out


def uk_nation(projects: pd.DataFrame) -> pd.Series:
    """ENG / SCT / WLS / NIR for UK records (None elsewhere): named by the source where it says, else placed
    from the coordinates."""
    out = pd.Series(None, index=projects.index, dtype=object)
    uk = projects["country_iso3"] == "GBR"
    if not uk.any():
        return out
    q = projects[uk]
    # REPD: "..., <Region>, <Country>" in location_text; GEM: the nation as admin_area
    last = q["location_text"].astype(str).str.split(",").str[-1].str.strip().str.lower()
    named = last.map(NATIONS)
    adm = q["admin_area"].astype(str).str.strip().str.lower().map(NATIONS)
    named = named.where(named.notna(), adm)
    lon = pd.to_numeric(q["longitude"], errors="coerce").to_numpy(dtype=float)
    lat = pd.to_numeric(q["latitude"], errors="coerce").to_numpy(dtype=float)
    geo = pd.Series(_from_coords(lon, lat), index=q.index)
    out[uk] = named.where(named.notna(), geo)
    return out


def nuclear_net(projects: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """UK reactors to net capacity. Returns (projects, attribute rows keeping the gross figure)."""
    p = projects
    rid = p["source_record_id"].astype(str)
    hit = (p["technology"] == "nuclear") & rid.isin(NUCLEAR_NET.keys())
    if not hit.any():
        return p, pd.DataFrame(columns=["project_id", "attr_key", "source_id", "value_text", "value_num", "unit", "_src"])
    p = p.copy()
    gross = pd.to_numeric(p.loc[hit, "capacity_mw"], errors="coerce")
    net = rid[hit].map(lambda k: float(NUCLEAR_NET[k][1]))
    attrs = pd.DataFrame({"project_id": p.loc[hit, "id"].values, "attr_key": "capacity_gross_mw",
                          "source_id": p.loc[hit, "primary_source_id"].values if "primary_source_id" in p else None,
                          "value_text": f"GEM gross design capacity; capacity_mw set to net ({NUCLEAR_SOURCE})",
                          "value_num": gross.values, "unit": "MW", "_src": p.loc[hit, "_src"].values})
    for c in ("capacity_mw", "capacity_value"):
        if c in p:
            p[c] = p[c].astype(object)
            p.loc[hit, c] = net.values
    return p, attrs


def prepare(projects: pd.DataFrame, attributes: pd.DataFrame | None = None):
    """Apply every correction. Returns projects (with uk_nation), or (projects, attributes) when given them."""
    if projects is None or projects.empty:
        return projects if attributes is None else (projects, attributes)
    p, extra = nuclear_net(projects)
    p = p.assign(uk_nation=uk_nation(p))
    if attributes is None:
        return p
    if len(extra):
        a = attributes
        if len(a):
            a = a[~((a["attr_key"] == "capacity_gross_mw") & a["project_id"].astype("int64").isin(extra["project_id"].astype("int64")))]
        attributes = pd.concat([a, extra], ignore_index=True)
    return p, attributes


def is_gb(projects: pd.DataFrame) -> pd.Series:
    """Great Britain: UK records not placed in Northern Ireland."""
    nation = projects["uk_nation"] if "uk_nation" in projects else uk_nation(projects)
    return (projects["country_iso3"] == "GBR") & (nation.fillna("") != "NIR")
