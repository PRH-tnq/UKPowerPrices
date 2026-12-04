"""Find projects recorded more than once (across sources, or twice in one source) and merge them.

Several sources cover the same assets - REPD and GEM in GB, EIA-860 and GEM in the US, GEM's own trackers -
often with slightly different names ("Larks Green Solar Farm" / "Larks Green solar farm", "Llanwern Solar Farm &
Battery Storage" / "Llanwern (Nextenergy) solar farm") or a different name altogether ("Cleve Hill Solar Project" /
"Project Fortress solar farm", same site and 373 MW).

Two records are the same project when they have the same country and technology group and

    A. same site and size: within 0.5 km and capacity within 3%, or within 2 km and 1% for projects of 100 MW
       and more (other than offshore wind, whose phases share a point and a size), or
    B. similar name and size: name similarity >= 0.85 after removing generic words ("solar farm", "project",
       punctuation, bracketed notes), capacity within 5%, and within 10 km when both have coordinates (60 km for
       offshore wind, whose sources place a farm at its array or at its landfall), or
    C. the same name: identical cleaned name and within 2 km, where one capacity is missing, or
    D. the same power station: for named stations (thermal, nuclear, bioenergy, hydro and pumped storage) one
       name contains the other, within 2 km and capacity within 15% - sources measure a station differently
       (gross or net, generating or pumping: Dinorwig 2,016 / 1,728 MW) - or the same name within 0.5 km and
       capacity within 40% (re-rated: Lochaber 65 / 90 MW), or
    E. units of one plant: several records of one source with one cleaned name within 2 km (Lynemouth's three
       140 MW units) whose capacities add up, within 3%, to another source's single record for the plant
       (Lynemouth Power Station, 420 MW) - the units are kept and the plant record merges into the largest, or
    F. a DUKES power station: every gas, oil, coal, hydro or pumped storage record of another source within 2.5 km
       (or by name, below) of a station in the
       official DUKES 5.11 list merges into it (GEM lists stations unit by unit and under other names: DUKES
       'EP SHB Ltd' is GEM's South Humber Bank units 1 and 2). Combined-cycle units go to a CCGT station and
       other units to an open-cycle one where a site has both; an operating station before a closed one, then
       the nearest. Coal goes only to coal, gas and oil only to gas and oil, or
    M. a manual merge listed in manual_merges.csv, for pairs no rule can safely find (each line gives a reason),

unless both give an online year and they differ by more than 2 years (a rebuilt or repowered site). For named
stations that test is skipped when site and size agree (within 2 km and 3%): sources date different events
(GEM the original coal units at Drax, 1974-86; REPD their biomass conversions, 2013-18). Oil and gas
fields, pipelines and LNG terminals are left alone: their sources split them by jurisdiction or segment on purpose. Each merged
project holds at most one record per source, so separate phases cannot chain together; within one source only
records with the same cleaned name, site and size merge.

The record kept is the preferred source's (REPD, EIA-860, then GEM trackers, then the GEM Integrated Power
Tracker), else the one with more dates. The others' milestones and attributes move onto it (keeping their own
source), its empty fields are filled from them, and an 'also_listed_as' attribute records each merged record.
The lake keeps every source's rows untouched; the merge is applied when projects are synced to the database.

    ukpp dedup-projects [--report file.csv]    list the merges (data/lake/projects/dedup.parquet, optional CSV)

`ukpp sync` works the merges out afresh whenever project sources have changed, compares them with the merges
last sent (dedup_synced.parquet) and resends the sources on both sides of anything new or dropped.
"""
from __future__ import annotations

import math
import re
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import pandas as pd

from ..runlog import log
from .normalise import tech_group
from .rollup import SOURCE_PRIORITY

GENERIC = {"solar", "farm", "park", "pv", "photovoltaic", "project", "wind", "windfarm", "energy", "renewable",
           "renewables", "power", "station", "plant", "battery", "storage", "bess", "the", "and", "of", "ltd",
           "limited", "plc", "llc", "inc", "site", "scheme", "array", "facility", "centre", "center", "generating",
           "generation", "system", "systems", "onshore", "offshore", "land", "at", "near", "nr", "on", "to", "de",
           "la", "le", "del", "da", "do", "parc", "eolien", "solaire", "fotovoltaica", "fotovoltaico", "solar's",
           "hydro", "hydroelectric", "hydroelectricity", "hydropower", "pumped", "storage"}
# sources whose own ids are stable unit codes: two codes are two units, never a double entry
NO_SAME_SOURCE = {"EIA860"}
# named power stations: one site, one name, measured differently by different sources (rules D, E, year test)
STATIONS = {"BIO", "HYDRO", "STORAGE_PHS", "GAS_POWER", "COAL_POWER", "OIL_POWER", "NUCLEAR", "GEO"}
FAR_KM = {"WIND_OFF": 60.0, "STORAGE_PHS": 30.0}   # default 10 km; big schemes are placed at a dam or a power house
MANUAL = Path(__file__).with_name("manual_merges.csv")
BUILT = {"operating", "mothballed", "retired"}
DEAD = {"cancelled", "shelved"}                    # a built station is never the same as a cancelled scheme
MAP_COLS = ["dup_id", "keep_id", "rule", "score", "distance_km", "dup_src", "keep_src", "dup_name", "keep_name",
            "country_iso3", "tech_group", "dup_mw", "keep_mw"]


def clean_name(name) -> str:
    s = str(name or "").lower()
    s = re.sub(r"\([^)]*\)", " ", s)                       # bracketed notes: "(Nextenergy)"
    s = s.replace("&", " ").replace("'", "")
    toks = [t for t in re.split(r"[^a-z0-9]+", s) if t and t not in GENERIC]
    return " ".join(toks)


def name_sim(a: str, b: str) -> float:
    """Max of token containment and character similarity, on cleaned names."""
    if not a or not b:
        return 0.0
    ta, tb = set(a.split()), set(b.split())
    cont = len(ta & tb) / min(len(ta), len(tb))
    return max(cont if min(len(ta), len(tb)) >= 1 and len(ta & tb) >= 1 else 0.0, SequenceMatcher(None, a, b).ratio())


def _km(lat1, lon1, lat2, lon2) -> float:
    if any(v is None or (isinstance(v, float) and math.isnan(v)) for v in (lat1, lon1, lat2, lon2)):
        return float("nan")
    p = math.pi / 180
    a = 0.5 - math.cos((lat2 - lat1) * p) / 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * (1 - math.cos((lon2 - lon1) * p)) / 2
    return 12742 * math.asin(math.sqrt(max(a, 0.0)))


def _cap_close(a, b, tol) -> bool | None:
    if not (np.isfinite(a) and np.isfinite(b)) or a <= 0 or b <= 0:
        return None
    return abs(a - b) <= max(0.05, tol * max(a, b))


def online_years(milestones: pd.DataFrame) -> pd.Series:
    if milestones is None or milestones.empty:
        return pd.Series(dtype=float)
    m = milestones[(milestones["milestone"] == "commissioned") & (milestones["is_estimate"].astype(int) == 0)]
    return pd.to_datetime(m["event_date"], errors="coerce").dt.year.groupby(m["project_id"].astype("int64")).min()


def _judge(r1, r2, same_src: bool):
    """(rule, score, km) if the two records are the same project, else None. Cheap tests first."""
    station = r1.tg in STATIONS
    c5 = _cap_close(r1.mw, r2.mw, 0.05)
    c15 = _cap_close(r1.mw, r2.mw, 0.15) if station else c5
    c40 = _cap_close(r1.mw, r2.mw, 0.40) if station else c5
    if c40 is False:
        return None                                        # clearly different sizes
    d = _km(r1.lat, r1.lon, r2.lat, r2.lon)
    far = np.isfinite(d) and d > FAR_KM.get(r1.tg, 10.0)
    if far:
        return None
    years_apart = np.isfinite(r1.oy) and np.isfinite(r2.oy) and abs(r1.oy - r2.oy) > 2
    same_name = bool(r1.clean) and r1.clean == r2.clean
    if years_apart:
        # a rebuild or a different project - except a named station on the same site at the same size, which
        # sources date differently (original build / conversion)
        if not (station and not same_src and (not np.isfinite(d) or d <= 2) and _cap_close(r1.mw, r2.mw, 0.03)
                and (same_name or name_sim(r1.clean, r2.clean) >= 0.85)):
            return None
    if same_src:                                           # a true double entry in one source
        if c5 is not False and same_name and (not np.isfinite(d) or d <= 0.5) and (str(r1.phase or "") == str(r2.phase or "")):
            return ("same source", 1.0, d)
        return None
    c3 = _cap_close(r1.mw, r2.mw, 0.03)
    if np.isfinite(d) and d <= 0.5 and c3:
        return ("A same site and size", 3.0 if same_name else 2.5, d)
    if (np.isfinite(d) and d <= 2 and _cap_close(r1.mw, r2.mw, 0.01) and min(r1.mw, r2.mw) >= 100
            and r1.tg != "WIND_OFF"):
        # a large scheme renamed between sources (Red John / Loch na Cathrach, 450 MW, 0.8 km apart)
        return ("A2 same large project nearby", 2.2, d)
    if c5:
        sim = 1.0 if same_name else name_sim(r1.clean, r2.clean)
        if sim >= 0.85:
            return ("B similar name and size", 1.0 + sim, d)
    if same_name and c5 is None and np.isfinite(d) and d <= 2:
        return ("C same name, one size missing", 1.0, d)
    if (station and np.isfinite(d) and not ({r1.st, r2.st} & DEAD and {r1.st, r2.st} & BUILT)
            and ((c15 and d <= 2 and (same_name or name_sim(r1.clean, r2.clean) >= 0.99))
                 or (c40 and d <= 0.5 and same_name))):
        # same name on the same spot: a refurbished or re-rated station (Lochaber 65 / 90 MW)
        # the nearest and closest in size wins when a station has several candidates (Thetford / Thetford 2)
        gap = abs(r1.mw - r2.mw) / max(r1.mw, r2.mw)
        return ("D same station, measured differently", 0.9 - 0.01 * d - 0.2 * gap, d)
    return None


def find_duplicates(projects: pd.DataFrame, milestones: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per record to merge away: dup_id -> keep_id, with the rule that matched."""
    if projects.empty:
        return pd.DataFrame(columns=MAP_COLS)
    cols = ["id", "name", "phase_name", "technology", "country_iso3", "capacity_mw", "latitude", "longitude", "_src"]
    extra = ("source_record_id", "status", "sub_technology")
    p = projects[cols + [c for c in extra if c in projects]].copy()
    for c in extra:
        if c not in p:
            p[c] = None
    p = p.rename(columns={"_src": "src", "status": "st"})
    p["id"] = p["id"].astype("int64")
    p["tg"] = p["technology"].map(tech_group)
    p["clean"] = p["name"].map(clean_name)
    p["mw"] = pd.to_numeric(p["capacity_mw"], errors="coerce")
    p["lat"] = pd.to_numeric(p["latitude"], errors="coerce")
    p["lon"] = pd.to_numeric(p["longitude"], errors="coerce")
    p["phase"] = p["phase_name"].where(~p["phase_name"].isin(["--", "", "None"]), None)
    oy = online_years(milestones) if milestones is not None else pd.Series(dtype=float)
    p["oy"] = p["id"].map(oy).astype(float)
    p["prio"] = p["src"].map(SOURCE_PRIORITY).fillna(5)
    # oil and gas fields, pipelines and LNG terminals are split by jurisdiction or segment on purpose: not merged
    p = p[p["country_iso3"].notna() & p["tg"].notna() & ~p["tg"].astype(str).str.contains("FIELD|PIPELINE|LNG", regex=True)]
    p["cell"] = list(zip((p["lat"] * 10).round(), (p["lon"] * 10).round()))
    pairs = []
    for (cty, tg), g in p.groupby(["country_iso3", "tg"], sort=False):
        if len(g) < 2:
            continue
        rows = list(g.itertuples(index=False))
        seen = set()

        def consider(a, b):
            key = (a.id, b.id) if a.id < b.id else (b.id, a.id)
            if key in seen:
                return
            seen.add(key)
            if a.src == b.src and a.src in NO_SAME_SOURCE:
                return
            j = _judge(a, b, a.src == b.src)
            if j:
                pairs.append((a, b, *j))
        # 1. neighbouring 0.1-degree cells (records with coordinates)
        cells = {}
        for r in rows:
            if np.isfinite(r.lat) and np.isfinite(r.lon):
                cells.setdefault(r.cell, []).append(r)
        for (cy, cx), members in cells.items():
            near = [x for dy in (-1, 0, 1) for dx in (-1, 0, 1) for x in cells.get((cy + dy, cx + dx), [])]
            for a in members:
                for b in near:
                    if a.id < b.id:
                        consider(a, b)
        # 2. identical or near-identical cleaned names where a record has no coordinates
        by_name = {}
        for r in rows:
            if r.clean:
                by_name.setdefault(r.clean, []).append(r)
        for members in by_name.values():
            if len(members) > 1:
                for i, a in enumerate(members):
                    for b in members[i + 1:]:
                        if not (np.isfinite(a.lat) and np.isfinite(b.lat)):
                            consider(a, b)
        # 3. offshore wind: sources place a farm at its array or its landfall, often more than one cell apart
        if tg in FAR_KM and len(rows) <= 3000:
            for i, a in enumerate(rows):
                for b in rows[i + 1:]:
                    if a.clean and b.clean and name_sim(a.clean, b.clean) >= 0.85:
                        consider(a, b)
    # clusters: strongest pairs first; at most one record per source in a cluster (except same-source pairs)
    pairs.sort(key=lambda x: -x[3])
    parent, srcs, members = {}, {}, {}

    def find(x):
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x
    info = {}
    for a, b, rule, score, d in pairs:
        for r in (a, b):
            info[r.id] = r
            if r.id not in parent:
                parent[r.id], srcs[r.id], members[r.id] = r.id, {r.src}, [r.id]
        ra, rb = find(a.id), find(b.id)
        if ra == rb:
            continue
        if rule != "same source" and srcs[ra] & srcs[rb]:
            continue                                           # would put two records of one source together
        parent[rb] = ra
        srcs[ra] |= srcs.pop(rb)
        members[ra] += members.pop(rb)
    rule_of = {}
    for a, b, rule, score, d in pairs:
        rule_of.setdefault(a.id, (rule, score, d))
        rule_of.setdefault(b.id, (rule, score, d))
    nm = milestones["project_id"].astype("int64").value_counts() if milestones is not None and len(milestones) else pd.Series(dtype=int)
    out = []
    clustered = {i for ids in members.values() if len(ids) > 1 for i in ids}
    for root, ids in members.items():
        if len(ids) < 2:
            continue
        recs = [info[i] for i in ids]
        keep = min(recs, key=lambda r: (r.prio, -int(nm.get(r.id, 0)), -int(np.isfinite(r.mw)), r.id))
        for r in recs:
            if r.id == keep.id:
                continue
            rule, score, d = rule_of.get(r.id, ("", 0.0, float("nan")))
            out.append({"dup_id": r.id, "keep_id": keep.id, "rule": rule, "score": round(score, 3),
                        "distance_km": round(_km(r.lat, r.lon, keep.lat, keep.lon), 3), "dup_src": r.src, "keep_src": keep.src,
                        "dup_name": r.name, "keep_name": keep.name, "country_iso3": r.country_iso3, "tech_group": r.tg,
                        "dup_mw": r.mw, "keep_mw": keep.mw})
    out += _units_of_plants(p, clustered)
    mp = _dukes_sites(p, pd.DataFrame(out, columns=MAP_COLS))
    return _manual(p, mp)


def _row(dup, keep, rule, score) -> dict:
    return {"dup_id": int(dup.id), "keep_id": int(keep.id), "rule": rule, "score": score,
            "distance_km": round(_km(dup.lat, dup.lon, keep.lat, keep.lon), 3), "dup_src": dup.src, "keep_src": keep.src,
            "dup_name": dup.name, "keep_name": keep.name, "country_iso3": dup.country_iso3, "tech_group": dup.tg,
            "dup_mw": dup.mw, "keep_mw": keep.mw}


def _units_of_plants(p: pd.DataFrame, clustered: set) -> list[dict]:
    """Rule E: a plant recorded as one record by one source and as several units by another."""
    out, used = [], set()
    # (DUKES stations are matched to units by rule F instead)
    q = p[p["tg"].isin(STATIONS | set(FAR_KM)) & ~p["id"].isin(clustered) & p["clean"].astype(bool) & (p["src"] != "DUKES")]
    for (cty, tg), g in q.groupby(["country_iso3", "tg"], sort=False):
        far = 2.0 if tg in STATIONS else FAR_KM[tg]
        # unit sets: one source, one cleaned name, all within 2 km of the first, two or more, all with a size
        sets = []
        for (src, clean), u in g.groupby(["src", "clean"], sort=False):
            if len(u) < 2 or u["mw"].isna().any():
                continue
            first = u.iloc[0]
            if all((not np.isfinite(_km(first.lat, first.lon, r.lat, r.lon))) or _km(first.lat, first.lon, r.lat, r.lon) <= 2
                   for r in u.itertuples(index=False)):
                sets.append((src, clean, list(u.itertuples(index=False))))
        for src, clean, units in sets:
            total = sum(r.mw for r in units)
            for x in g[(g["src"] != src)].itertuples(index=False):
                if x.id in used or any(r.id in used for r in units) or not _cap_close(x.mw, total, 0.03):
                    continue
                if name_sim(x.clean, clean) < 0.85:
                    continue
                d = _km(x.lat, x.lon, units[0].lat, units[0].lon)
                if np.isfinite(d) and d > far:
                    continue
                keep = max(units, key=lambda r: (r.mw, -r.id))
                out.append(_row(x, keep, "E units of one plant", 0.8))
                used |= {x.id, *(r.id for r in units)}
    return out


FOSSIL = {"GAS_POWER", "OIL_POWER", "COAL_POWER"}
# rule F families: a unit merges only into a DUKES station of its own family
FAMILY = {"GAS_POWER": "fossil", "OIL_POWER": "fossil", "COAL_POWER": "coal", "HYDRO": "hydro", "STORAGE_PHS": "phs"}
DUKES_KM = 2.5


def _cls(tg, sub) -> str:
    if tg == "COAL_POWER":
        return "coal"
    return "cc" if "combined" in str(sub or "").lower() else "sc"


def _repoint(rows: list[dict], dup, keep) -> list[dict]:
    """Make `dup` merge into `keep`, overriding earlier merges of either."""
    rows = [r for r in rows if r["dup_id"] != dup.id]
    for r in rows:
        if r["keep_id"] == dup.id:
            r["keep_id"] = keep.id
    return rows


DUKES_WORDS = {"ltd", "company", "ep", "epuki", "esb", "generation", "gt", "ocgt", "ccgt", "chp"}


def _dclean(name) -> str:
    return " ".join(t for t in clean_name(name).split() if t not in DUKES_WORDS)


def _dukes_sites(p: pd.DataFrame, mp: pd.DataFrame) -> pd.DataFrame:
    """Rule F: gas, oil and coal records of a DUKES station merge into it.

    A record belongs to a station when it is within 2.5 km of it, or its name matches (0.85+) within 30 km or with
    no coordinates (GEM places some stations kilometres off: Corby 24 km). Only built units count: operating or
    mothballed ones go to any station, retired ones only to a closed or mothballed one, and planned units (Keadby
    3, Connah's Quay CC1/CC2) never. Where a site has several DUKES stations (Keadby and Keadby 2; Kilroot's oil
    and gas turbines) the units are shared out so each station's units add up to its DUKES capacity as closely
    as possible, with combined-cycle units going to CCGT stations."""
    from itertools import product
    d = p[(p["src"] == "DUKES") & p["tg"].isin(FAMILY)]
    if d.empty:
        return mp
    c = p[(p["src"] != "DUKES") & p["tg"].isin(FAMILY) & p["country_iso3"].isin(set(d["country_iso3"]))
          & p["st"].isin(BUILT)]
    sub = p["sub_technology"] if "sub_technology" in p else pd.Series(None, index=p.index)
    st = [(r, _cls(r.tg, sub.get(i)), _dclean(r.name)) for i, r in zip(d.index, d.itertuples(index=False))]
    opts, unit_cls, by_name, exact_of = {}, {}, {}, {}
    for i, x in zip(c.index, c.itertuples(index=False)):
        xc, xn = _cls(x.tg, sub.get(i)), _dclean(x.name)
        for s, scls, sn in st:
            if FAMILY[s.tg] != FAMILY[x.tg]:
                continue
            if x.st == "retired" and s.st not in ("retired", "mothballed"):
                continue
            km = _km(x.lat, x.lon, s.lat, s.lon)
            named = bool(xn) and bool(sn) and name_sim(xn, sn) >= 0.85
            # one exact, distinctive name and size: the same station wherever a source has put it (DUKES places
            # Tummel 180 km from the dam and gives Deanie Clachan's grid reference)
            exact = (xn == sn and len(xn) >= 4 and _cap_close(x.mw, s.mw, 0.15) is True)
            if (np.isfinite(km) and km <= DUKES_KM) or (named and (not np.isfinite(km) or km <= 30)) or exact:
                if exact:
                    exact_of.setdefault(x.id, []).append((s, scls, 0.0))
                opts.setdefault(x.id, []).append((s, scls, km if np.isfinite(km) else 30.0))
                unit_cls[x.id] = (x, xc)
                by_name[x.id] = by_name.get(x.id, False) or named
        if x.id in opts and not by_name[x.id]:
            # matched by place only: it may be a different plant next door (Fawley refinery beside Hythe)
            opts[x.id].append((None, None, 0.0))
    if not opts:
        return mp
    # an exact name and size settles it: no other option for that unit
    for u, ex in exact_of.items():
        if len(ex) == 1:
            opts[u] = ex
    # sites: units and stations linked by any option
    parent = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            a = parent[a]
        return a
    for u, os_ in opts.items():
        for s, _, _ in os_:
            if s is not None:
                parent[find(("u", u))] = find(("s", s.id))
    sites = {}
    for u in opts:
        sites.setdefault(find(("u", u)), []).append(u)
    rows = mp.to_dict("records")
    by_id = {r.id: r for r in p.itertuples(index=False)}
    for units in sites.values():
        choices = [opts[u] for u in units]
        site_st = {o[0].id: o[0] for ch in choices for o in ch if o[0] is not None}
        site_mw = max(sum(s.mw for s in site_st.values() if np.isfinite(s.mw)), 1.0)
        best, best_cost = None, np.inf
        combos = 1
        for ch in choices:
            combos *= len(ch)
        # large sites (Scottish hydro cascades): each unit to its best-named, then nearest, station
        rank = lambda o, u: (o[0] is None, _dclean(o[0].name) != _dclean(unit_cls[u][0].name),
                             name_sim(_dclean(o[0].name), _dclean(unit_cls[u][0].name)) < 0.85, o[2])
        pick = product(*choices) if combos <= 50000 else [tuple(min(ch, key=lambda o, u=u: rank(o, u) if o[0] is not None else (True,))
                                                                 for u, ch in zip(units, choices))]
        for assign in pick:
            tot = {}
            cost = 0.0
            for u, (s, scls, km) in zip(units, assign):
                if s is None:
                    cost += 0.5                         # left out: not part of a DUKES station
                    continue
                tot[s.id] = tot.get(s.id, 0.0) + (unit_cls[u][0].mw if np.isfinite(unit_cls[u][0].mw) else 0.0)
                cost += 0.3 * (scls != unit_cls[u][1]) + 0.01 * km
            for s in site_st.values():                  # every station on the site, given units or not, by MW
                if np.isfinite(s.mw) and s.mw > 0:
                    cost += abs(s.mw - tot.get(s.id, 0.0)) / site_mw
            if cost < best_cost:
                best, best_cost = assign, cost
        for u, (s, _, _) in zip(units, best):
            if s is None:
                continue
            x = unit_cls[u][0]
            rows = [r for r in rows if r["dup_id"] != s.id]   # a DUKES station is always kept
            # the record x had merged with (REPD's Tummel Bridge, for GEM's Tummel) comes along
            k = next((r["keep_id"] for r in rows if r["dup_id"] == x.id), None)
            if k is not None and k != s.id and k in by_id and by_id[k].src != "DUKES":
                rows = _repoint(rows, by_id[k], s)
                rows.append(_row(by_id[k], s, "F DUKES power station (with its match)", 4.0))
            rows = _repoint(rows, x, s)
            rows.append(_row(x, s, "F DUKES power station", 4.0))
    return pd.DataFrame(rows, columns=MAP_COLS)


def manual_merges() -> pd.DataFrame:
    if not MANUAL.exists():
        return pd.DataFrame(columns=["dup_src", "dup_record_id", "keep_src", "keep_record_id", "reason"])
    m = pd.read_csv(MANUAL, dtype=str, comment="#").fillna("")
    return m[m["dup_src"].str.len() > 0]


def _manual(p: pd.DataFrame, mp: pd.DataFrame) -> pd.DataFrame:
    """Rule M: merges listed in manual_merges.csv override what the rules found for those records."""
    mm = manual_merges()
    if mm.empty:
        return mp
    by = {(r.src, str(r.source_record_id)): r for r in p.itertuples(index=False) if r.source_record_id is not None}
    rows = mp.to_dict("records")
    for m in mm.itertuples(index=False):
        dup, keep = by.get((m.dup_src, m.dup_record_id)), by.get((m.keep_src, m.keep_record_id))
        if dup is None or keep is None or dup.id == keep.id:
            continue
        to = {r["dup_id"]: r["keep_id"] for r in rows}
        k = to.get(keep.id, keep.id)                       # the keep may itself have merged into another record
        if k == dup.id:
            continue
        kr = keep if k == keep.id else next(x for x in p.itertuples(index=False) if x.id == k)
        rows = _repoint(rows, dup, kr)                     # records that had merged into the dup follow it
        rows.append({**_row(dup, kr, "M manual: " + str(m.reason)[:80], 5.0)})
    return pd.DataFrame(rows, columns=MAP_COLS)


FILL = ["latitude", "longitude", "admin_area", "location_text", "capacity_mw", "capacity_value", "capacity_unit",
        "storage_mwh", "duration_h", "operator", "owners", "developer", "epc_contractor", "offtaker", "revenue_model",
        "support_scheme", "cfd_round", "strike_price", "strike_price_unit", "capex_value", "capex_currency", "capex_year"]


def apply(projects: pd.DataFrame, milestones: pd.DataFrame, attributes: pd.DataFrame, mapping: pd.DataFrame,
          source_ids: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Merge duplicates into the kept records. Returns new (projects, milestones, attributes)."""
    if mapping is None or mapping.empty:
        return projects, milestones, attributes
    to = dict(zip(mapping["dup_id"].astype("int64"), mapping["keep_id"].astype("int64")))
    p = projects.copy()
    p["id"] = p["id"].astype("int64")
    dups = p[p["id"].isin(to)]
    keep = p[~p["id"].isin(to)].set_index("id")
    # fill the kept record's empty fields from its duplicates (preferred-source values win)
    for _, d in dups.iterrows():
        k = to[d["id"]]
        if k not in keep.index:
            continue
        for c in FILL:
            if c in keep.columns and (pd.isna(keep.at[k, c]) or keep.at[k, c] in ("", "None")) and pd.notna(d.get(c)) and d.get(c) not in ("", "None"):
                keep.at[k, c] = d[c]
    # DUKES grid references are sometimes wrong (Tummel placed in Galloway). Where a merged record of the station is
    # more than 5 km away, its coordinates are used if it is REPD's (planning records, surveyed) or if two other
    # sources agree on them; GEM alone does not overrule DUKES (it misplaces some too: Corby 24 km, Lochay 170 km)
    for k, g in dups.groupby(dups["id"].map(to)):
        if k not in keep.index or keep.at[k, "_src"] != "DUKES":
            continue
        lat0, lon0 = pd.to_numeric(keep.at[k, "latitude"], errors="coerce"), pd.to_numeric(keep.at[k, "longitude"], errors="coerce")
        own = np.isfinite(lat0) and np.isfinite(lon0)
        pts = [(src, la, lo) for src, la, lo in zip(g["_src"], pd.to_numeric(g["latitude"], errors="coerce"),
                                                     pd.to_numeric(g["longitude"], errors="coerce")) if np.isfinite(la) and np.isfinite(lo)]
        far = [x for x in pts if not own or _km(lat0, lon0, x[1], x[2]) > 5]
        repd = [x for x in far if x[0] == "REPD"]
        agree = [x for x in far if sum(_km(x[1], x[2], y[1], y[2]) < 2 for y in far) >= 2]
        pick = repd[0] if repd else agree[0] if agree else (far[0] if far and not own else None)
        if pick:
            keep.at[k, "latitude"], keep.at[k, "longitude"] = pick[1], pick[2]
    keep = keep.reset_index()
    m, a = milestones.copy(), attributes.copy()
    if not m.empty:
        m["project_id"] = m["project_id"].astype("int64").map(lambda x: to.get(x, x))
        m = m.drop_duplicates(["project_id", "milestone", "source_id"], keep="first")
    if not a.empty:
        a["project_id"] = a["project_id"].astype("int64").map(lambda x: to.get(x, x))
        a = a.drop_duplicates(["project_id", "attr_key", "source_id"], keep="first")
    # record each merged record on the kept project
    extra = []
    for _, d in dups.iterrows():
        sid = source_ids.get(d["_src"])
        if sid is None:
            continue
        txt = f"{d['_src']} {d.get('source_record_id') or ''}: {d['name']}".strip()
        extra.append({"project_id": to[d["id"]], "attr_key": "also_listed_as", "source_id": sid, "value_text": txt[:1000],
                      "value_num": None, "unit": None, "_src": d["_src"]})
    if extra:
        a = pd.concat([a, pd.DataFrame(extra)], ignore_index=True).drop_duplicates(["project_id", "attr_key", "source_id"], keep="first")
    return keep, m, a


def _pairs(mp: pd.DataFrame) -> set:
    return set(zip(mp["dup_id"].astype("int64"), mp["keep_id"].astype("int64"), mp["dup_src"], mp["keep_src"]))


def affected_sources(touched: set, new: pd.DataFrame, old: pd.DataFrame) -> set:
    """Sources to resend: the touched ones, their merge partners, and both sides of any merge added or dropped."""
    out = set(touched)
    for mp in (new, old):
        hit = mp[mp["dup_src"].isin(touched) | mp["keep_src"].isin(touched)]
        out |= set(hit["dup_src"]) | set(hit["keep_src"])
    for _, _, a, b in _pairs(new) ^ _pairs(old):
        out |= {a, b}
    return out


def run(lake, report: str | None = None) -> pd.DataFrame:
    projects, milestones, _ = lake.read_projects()
    mp = find_duplicates(projects, milestones)
    mp.to_parquet(lake.root / "projects" / "dedup.parquet", index=False)
    if report:
        mp.to_csv(report, index=False, encoding="utf-8-sig")
    if len(mp):
        by = mp.groupby(["dup_src", "keep_src"]).size().sort_values(ascending=False)
        log.info("dedup: %d duplicate records in %d projects; %s", len(mp), mp["keep_id"].nunique(),
                 ", ".join(f"{a}->{b} {n}" for (a, b), n in by.head(8).items()))
    else:
        log.info("dedup: no duplicates found")
    return mp
