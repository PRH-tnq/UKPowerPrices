"""Checks for project de-duplication (ukpp/projects/dedup.py).

    python tests/test_dedup.py

1. Merged: the same site under two names (Cleve Hill / Project Fortress), small name variations across sources
   (Larks Green Solar Farm / Larks Green solar farm), a missing capacity with the same name nearby.
2. Not merged: different sizes on one site (phases), sites far apart with the same name, a rebuild years later,
   oil and gas fields split by province, two EIA-860 plant codes, two records of one source in one project.
3. The kept record is the preferred source; milestones and attributes move to it; empty fields are filled;
   'also_listed_as' records the merged record.
4. affected_sources resends both sides of a merge and of any merge that appeared or went.
5. Power stations: a coal-to-biomass conversion dated differently by two sources (Drax), a station measured
   differently (Dinorwig 2,016 / 1,728 MW), units of one plant against one plant record (Lynemouth), an offshore
   wind farm placed at its array and its landfall 16 km apart (Moray West), a manual merge (manual_merges.csv).
"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
warnings.simplefilter("ignore")

from ukpp.projects import dedup as D  # noqa: E402

COLS = ["id", "name", "phase_name", "technology", "country_iso3", "capacity_mw", "latitude", "longitude", "_src",
        "operator", "source_record_id"]
ROWS = [
    # merged pairs
    (1, "Cleve Hill Solar Project", None, "solar_pv", "GBR", 373.0, 51.3240, 0.9450, "REPD", "Cleve Hill Solar", "R1"),
    (2, "Project Fortress solar farm", None, "solar_pv", "GBR", 373.0, 51.3245, 0.9452, "GEM_SOLAR", None, "G2"),
    (3, "Larks Green Solar Farm", None, "solar_pv", "GBR", 49.9, 51.5600, -2.4500, "REPD", None, "R3"),
    (4, "Larks Green solar farm", None, "solar_pv", "GBR", 49.9, 51.5900, -2.4700, "GEM_SOLAR", "Larks Op", "G4"),
    (5, "Skeeby Solar Farm", None, "solar_pv", "GBR", None, 54.4300, -1.7000, "REPD", None, "R5"),
    (6, "Skeeby solar farm", None, "solar_pv", "GBR", 16.0, 54.4310, -1.7010, "GEM_SOLAR", None, "G6"),
    # not merged: same site, different sizes (phases)
    (10, "Hornsea Wind", None, "wind_offshore", "GBR", 1218.0, 53.88, 1.79, "REPD", None, "R10"),
    (11, "Hornsea 2 wind farm", None, "wind_offshore", "GBR", 1386.0, 53.88, 1.79, "GEM_WIND", None, "G11"),
    # not merged: same name, 300 km apart
    (12, "Manor Farm Solar", None, "solar_pv", "GBR", 5.0, 50.80, -3.50, "REPD", None, "R12"),
    (13, "Manor Farm solar farm", None, "solar_pv", "GBR", 5.0, 52.90, -1.20, "GEM_SOLAR", None, "G13"),
    # not merged: rebuilt 20 years later
    (14, "Old Mill Wind", None, "wind_onshore", "GBR", 10.0, 55.00, -3.00, "REPD", None, "R14"),
    (15, "Old Mill wind farm", None, "wind_onshore", "GBR", 10.0, 55.00, -3.00, "GEM_WIND", None, "G15"),
    # not merged: one field split by province
    (16, "Desfiladero Bayo (Neuquen)", None, "gas_field", "ARG", None, -37.5, -69.0, "GEM_GOGET", None, "F16"),
    (17, "Desfiladero Bayo (Mendoza)", None, "gas_field", "ARG", None, -37.5, -69.0, "GEM_GOGET", None, "F17"),
    # not merged: two EIA-860 plant codes
    (18, "Tait Generating Station | GT4", None, "gas_power", "USA", 94.0, 39.70, -84.20, "EIA860", None, "55248-GT4"),
    (19, "Tait Generating Station | GT4", None, "gas_power", "USA", 94.0, 39.70, -84.20, "EIA860", None, "2847-GT4"),
    # same-source double entry (REPD re-filed): merged
    (20, "Brigg Solar", None, "solar_pv", "GBR", 30.0, 53.55, -0.49, "REPD", None, "R20"),
    (21, "Brigg Solar", None, "solar_pv", "GBR", 30.0, 53.55, -0.49, "REPD", None, "R21"),
    # stations
    (30, "Drax power station", "1", "bioenergy", "GBR", 645.0, 53.7360, -0.9960, "GEM_BIO", None, "B30"),
    (31, "Drax Biomass Power Station - Unit 1", None, "bioenergy", "GBR", 645.0, 53.7370, -0.9900, "REPD", None, "R31"),
    (32, "Dinorwig hydroelectric plant", None, "pumped_hydro", "GBR", 2016.0, 53.1180, -4.1140, "GEM_HYDRO", None, "H32"),
    (33, "Dinorwig", None, "pumped_hydro", "GBR", 1728.0, 53.1190, -4.1150, "REPD", None, "R33"),
    (34, "Lynemouth power station", "1", "bioenergy", "GBR", 140.0, 55.2050, -1.5200, "GEM_BIO", None, "B34"),
    (35, "Lynemouth power station", "2", "bioenergy", "GBR", 140.0, 55.2050, -1.5200, "GEM_BIO", None, "B35"),
    (36, "Lynemouth power station", "3", "bioenergy", "GBR", 140.0, 55.2050, -1.5200, "GEM_BIO", None, "B36"),
    (37, "Lynemouth Power Station", None, "bioenergy", "GBR", 420.0, 55.2100, -1.5250, "REPD", None, "R37"),
    (38, "Moray West Offshore Wind Farm Project", None, "wind_offshore", "GBR", 882.0, 58.0699, -3.3131, "REPD", None, "R38"),
    (39, "Moray West Offshore wind farm", None, "wind_offshore", "GBR", 882.0, 58.1069, -3.0500, "GEM_WIND", None, "G39"),
    # manual: GEM lists one farm under two names 9 km apart
    (40, "European Offshore Wind Deployment Centre (EOWDC)", None, "wind_offshore", "GBR", 96.8, 57.1462, -2.0728, "REPD", None, "2505"),
    (41, "Aberdeen Offshore wind farm", None, "wind_offshore", "GBR", 97.0, 57.2225, -1.9728, "GEM_WIND", None, "G100000925669"),
]


def frames():
    p = pd.DataFrame(ROWS, columns=COLS)
    m = pd.DataFrame([
        (2, "commissioned", 52, "2023-06-01", "day", 0, None),
        (1, "planning_approved", 1, "2022-05-01", "day", 0, None),
        (14, "commissioned", 1, "1995-01-01", "year", 0, None),
        (15, "commissioned", 52, "2016-01-01", "year", 0, None),
        (30, "commissioned", 54, "1974-07-01", "year", 0, None),
        (31, "commissioned", 1, "2013-04-01", "day", 0, None),
    ], columns=["project_id", "milestone", "source_id", "event_date", "date_precision", "is_estimate", "note"])
    a = pd.DataFrame([(2, "module_type", 52, "bifacial", None, None, "GEM_SOLAR")],
                     columns=["project_id", "attr_key", "source_id", "value_text", "value_num", "unit", "_src"])
    return p, m, a


def main():
    p, m, a = frames()
    mp = D.find_duplicates(p, m)
    to = dict(zip(mp["dup_id"], mp["keep_id"]))
    print(mp[["dup_id", "keep_id", "rule", "dup_name", "keep_name"]].to_string(index=False))
    assert to.get(2) == 1, "Cleve Hill / Project Fortress: same site and size, REPD kept"
    assert to.get(4) == 3, "Larks Green: similar name and size, 2.5 km apart"
    assert to.get(6) == 5 or to.get(5) == 6, "Skeeby: same name, one capacity missing"
    for i in (10, 11, 12, 13, 14, 15, 16, 17, 18, 19):
        assert i not in to and i not in to.values(), f"record {i} must not merge"
    assert to.get(21) == 20 or to.get(20) == 21, "REPD double entry merges"
    assert D.clean_name("Llanwern (Nextenergy) Solar Farm & Battery Storage") == "llanwern"
    assert to.get(30) == 31, "Drax: GEM dates the coal unit, REPD its biomass conversion - same station"
    assert to.get(32) == 33 and "D same station" in mp.set_index("dup_id").at[32, "rule"], "Dinorwig, measured differently"
    assert to.get(37) in (34, 35, 36) and not {34, 35, 36} & set(to), "Lynemouth: the plant record merges into a unit"
    assert to.get(39) == 38, "Moray West: array and landfall 16 km apart"
    assert to.get(41) == 40 and mp.set_index("dup_id").at[41, "rule"].startswith("M manual"), "manual merge"

    ids = {"REPD": 1, "GEM_SOLAR": 52, "GEM_WIND": 53}
    p2, m2, a2 = D.apply(p, m, a, mp, ids)
    assert 2 not in set(p2["id"]) and 1 in set(p2["id"])
    k = p2.set_index("id")
    assert k.at[3, "operator"] == "Larks Op", "empty fields filled from the duplicate"
    assert ((m2["project_id"] == 1) & (m2["milestone"] == "commissioned")).any(), "milestone moved to the kept record"
    assert ((a2["project_id"] == 1) & (a2["attr_key"] == "module_type")).any(), "attribute moved"
    also = a2[(a2["project_id"] == 1) & (a2["attr_key"] == "also_listed_as")]
    assert len(also) == 1 and "Project Fortress" in also["value_text"].iloc[0], also
    assert not a2.duplicated(["project_id", "attr_key", "source_id"]).any()

    empty = pd.DataFrame(columns=D.MAP_COLS)
    assert D.affected_sources({"REPD"}, mp, empty) >= {"REPD", "GEM_SOLAR"}
    assert D.affected_sources(set(), mp, mp) == set(), "nothing changed, nothing resent"
    assert D.affected_sources(set(), mp.iloc[1:], mp) == {mp.iloc[0]["dup_src"], mp.iloc[0]["keep_src"]}
    print("[ok] project de-duplication: merges, guards, kept record, moved dates, resend set")


if __name__ == "__main__":
    main()
