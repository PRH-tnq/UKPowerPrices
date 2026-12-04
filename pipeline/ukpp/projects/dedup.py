"""Find projects recorded more than once (across sources, or twice in one source) and merge them.

Several sources cover the same assets - REPD and GEM in GB, EIA-860 and GEM in the US, GEM's own trackers -
often with slightly different names ("Larks Green Solar Farm" / "Larks Green solar farm", "Llanwern Solar Farm &
Battery Storage" / "Llanwern (Nextenergy) solar farm") or a different name altogether ("Cleve Hill Solar Project" /
"Project Fortress solar farm", same site and 373 MW).

Two records are the same project when they have the same country and technology group and

    A. same site and size: within 0.5 km and capacity within 3%, or
    B. similar name and size: name similarity >= 0.85 after removing generic words ("solar farm", "project",
       punctuation, bracketed notes), capacity within 5%, and within 10 km when both have coordinates, or
    C. the same name: identical cleaned name and within 2 km, where one capacity is missing,

unless both give an online year and they differ by more than 2 years (a rebuilt or repowered site). Oil and gas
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

import numpy as np
import pandas as pd

from ..runlog import log
from .normalise import tech_group
from .rollup import SOURCE_PRIORITY

GENERIC = {"solar", "farm", "park", "pv", "photovoltaic", "project", "wind", "windfarm", "energy", "renewable",
           "renewables", "power", "station", "plant", "battery", "storage", "bess", "the", "and", "of", "ltd",
           "limited", "plc", "llc", "inc", "site", "scheme", "array", "facility", "centre", "center", "generating",
           "generation", "system", "systems", "onshore", "offshore", "land", "at", "near", "nr", "on", "to", "de",
           "la", "le", "del", "da", "do", "parc", "eolien", "solaire", "fotovoltaica", "fotovoltaico", "solar's"}
# sources whose own ids are stable unit codes: two codes are two units, never a double entry
NO_SAME_SOURCE = {"EIA860"}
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
    c5 = _cap_close(r1.mw, r2.mw, 0.05)
    if c5 is False:
        return None                                        # clearly different sizes
    if np.isfinite(r1.oy) and np.isfinite(r2.oy) and abs(r1.oy - r2.oy) > 2:
        return None                                        # built years apart: a rebuild or a different project
    d = _km(r1.lat, r1.lon, r2.lat, r2.lon)
    far = np.isfinite(d) and d > 10
    if far:
        return None
    same_name = bool(r1.clean) and r1.clean == r2.clean
    if same_src:                                           # a true double entry in one source
        if same_name and (not np.isfinite(d) or d <= 0.5) and (str(r1.phase or "") == str(r2.phase or "")):
            return ("same source", 1.0, d)
        return None
    c3 = _cap_close(r1.mw, r2.mw, 0.03)
    if np.isfinite(d) and d <= 0.5 and c3:
        return ("A same site and size", 3.0 if same_name else 2.5, d)
    if c5:
        sim = 1.0 if same_name else name_sim(r1.clean, r2.clean)
        if sim >= 0.85:
            return ("B similar name and size", 1.0 + sim, d)
    if same_name and c5 is None and np.isfinite(d) and d <= 2:
        return ("C same name, one size missing", 1.0, d)
    return None


def find_duplicates(projects: pd.DataFrame, milestones: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per record to merge away: dup_id -> keep_id, with the rule that matched."""
    if projects.empty:
        return pd.DataFrame(columns=MAP_COLS)
    p = projects[["id", "name", "phase_name", "technology", "country_iso3", "capacity_mw", "latitude", "longitude", "_src"]].copy()
    p = p.rename(columns={"_src": "src"})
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
    if not pairs:
        return pd.DataFrame(columns=MAP_COLS)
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
    return pd.DataFrame(out, columns=MAP_COLS)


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
