"""Future GB wind, solar and nuclear capacity from the project database.

Great Britain only: Northern Ireland's projects are left out (it is in the all-island market), and UK reactors
are at net capacity (projects/corrections.py).

For each technology group the source with the most operating capacity in GB is used (REPD for wind and
solar, the GEM nuclear tracker for nuclear), so projects are not counted twice.

Additions:
  * projects with an estimated commissioning date (e.g. Hinkley Point C) come online on that date;
  * under construction: online after the median construction time seen in the REPD history (if that date has
    passed, spread over the next 12 months, 30 for offshore wind), with probability = the historical share of
    started projects that were finished;
  * consented (permitted): online after the median approval-to-operation time, with probability = the
    historical share of consented capacity (approved 2010-2018) that was built, given how long the consent
    has already gone unbuilt (stale consents are rarely built); if the date has passed, spread over the next
    36 months (60 for offshore wind);
  * applications awaiting a decision (pre_permit): probability = historical approval rate x build rate.
Removals: operating projects with an estimated decommissioning date (e.g. the AGR nuclear stations).
Pace: whatever the pipeline implies, no year adds more than 1.5x the largest year of additions on record
(1x in the slow-build scenario, 2x in the fast one); the rest queues for later years.

Every probability and lag is computed from the user's own REPD history, separately for projects under 5 MW,
5-30 MW and 30 MW+, as capacity-weighted medians (so the many small rooftop and FiT-era schemes, which were
built within months, do not set the pace for large farms). Projects of 100 MW+ hardly appear in the history,
so their consent-to-operation time has a floor (3 years for solar, 4.5 for onshore wind).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..runlog import log

GROUPS = {"wind": ["wind_onshore", "wind_offshore"], "solar": ["solar_pv"], "nuclear": ["nuclear"],
          "storage": ["battery"]}           # batteries: used by the hourly model (forecast/hourly.py) only
DEFAULT_LAG_YEARS = {"wind_onshore": 2.5, "wind_offshore": 4.0, "solar_pv": 1.5, "nuclear": 8.0, "battery": 1.5}
# when a project's expected date has already passed, its capacity is spread over this many months
# (under construction, consented, awaiting decision); offshore wind and nuclear take longer to finish
SPREAD_MONTHS = {"wind_offshore": (30, 60, 72), "nuclear": (36, 96, 120)}


def _load(lake):
    root = lake.root / "projects"
    from ..projects import corrections
    p = pd.read_parquet(root / "project.parquet")
    m = pd.read_parquet(root / "milestone.parquet")
    p = corrections.prepare(p[p["country_iso3"] == "GBR"].copy())   # net nuclear capacity, UK nation
    p = p[corrections.is_gb(p)].copy()                               # GB market: Northern Ireland left out
    p["mw"] = pd.to_numeric(p["capacity_mw"], errors="coerce").fillna(0.0)
    m = m[m["project_id"].isin(p["id"])].copy()
    m["d"] = pd.to_datetime(m["event_date"], errors="coerce")
    return p, m


def _first(m, milestone, estimate=None):
    x = m[m["milestone"] == milestone]
    if estimate is not None:
        x = x[x["is_estimate"].astype(int) == estimate]
    return x.groupby("project_id")["d"].min()


SIZE_BANDS = [(0, 5, "under 5 MW"), (5, 30, "5-30 MW"), (30, np.inf, "30 MW and over")]
# Projects of 100 MW+ are almost absent from the 2010-2020 history (one solar farm), but today's consented
# solar pipeline is mostly such farms (national infrastructure consents, long grid-connection queues).
# Their consent-to-operation time is not allowed below these floors (years). An assumption, not a measurement.
VERY_LARGE_MW = 100
VERY_LARGE_MIN_LAG_Y = {"solar_pv": 3.0, "wind_onshore": 4.5}


def _wmedian(values: pd.Series, weights: pd.Series) -> float:
    """Capacity-weighted median, so one 50 MW farm counts as much as fifty 1 MW rooftops."""
    v = pd.DataFrame({"v": values, "w": weights}).dropna()
    v = v[v["w"] > 0].sort_values("v")
    if v.empty:
        return np.nan
    c = v["w"].cumsum()
    return float(v.loc[c >= v["w"].sum() / 2, "v"].iloc[0])


def band_of(mw: float) -> str:
    for lo, hi, name in SIZE_BANDS:
        if lo <= (mw or 0) < hi:
            return name
    return SIZE_BANDS[-1][2]


def history_stats(p, m, techs, mw_lo: float = 0, mw_hi: float = np.inf) -> dict:
    """Probabilities and lags from projects decided 2010-2018 (old enough to have been built), for projects
    of mw_lo-mw_hi MW. All lags are capacity-weighted medians."""
    q = p[p["technology"].isin(techs)].set_index("id")
    q = q[(q["mw"] >= mw_lo) & (q["mw"] < mw_hi)]
    appr, start, comm = _first(m, "planning_approved"), _first(m, "construction_start"), _first(m, "commissioned", 0)
    refused, subm = _first(m, "planning_refused"), _first(m, "planning_submitted")
    built = q["status"].isin(["operating", "retired", "mothballed"])
    a = appr.reindex(q.index)
    cohort = a.between("2010-01-01", "2018-12-31")
    mw = q["mw"].fillna(0)
    p_build = float(mw[cohort & built].sum() / max(mw[cohort].sum(), 1)) if cohort.sum() > 20 else np.nan
    s = start.reindex(q.index)
    started = s.between("2010-01-01", "2021-12-31")
    p_finish = float(mw[started & built].sum() / max(mw[started].sum(), 1)) if started.sum() > 10 else np.nan
    c = comm.reindex(q.index)
    lag_ac = ((c - a).dt.days / 365.25)[cohort & c.notna() & built & (c > a - pd.Timedelta(days=180))]
    lag_sc = ((c - s).dt.days / 365.25)[s.notna() & c.notna() & (c > s)]
    sub = subm.reindex(q.index)
    decided = sub.between("2010-01-01", "2020-12-31") & (a.notna() | refused.reindex(q.index).notna())
    p_approve = float(mw[decided & a.notna()].sum() / max(mw[decided].sum(), 1)) if decided.sum() > 20 else np.nan
    lag_sa = ((a - sub).dt.days / 365.25)[decided & a.notna() & (a > sub)]
    # chance a consent that is still unbuilt after `age` years gets built at all (stale consents rarely are)
    ttb = ((c - a).dt.days / 365.25).where(built)
    cm, ct = mw[cohort], ttb[cohort]
    def p_given_age(age: float) -> float:
        alive = cm[(ct.isna()) | (ct > age)]
        if alive.sum() <= 0:
            return 0.0
        return float(cm[(ct > age)].sum() / alive.sum())
    age_curve = {k: p_given_age(k) for k in (0, 1, 2, 3, 4, 5, 6, 8, 10)} if cohort.sum() > 20 else {}
    return {"p_build_consented": p_build, "p_finish_started": p_finish, "p_approve": p_approve, "p_by_age": age_curve,
            "lag_approved_to_online_y": _wmedian(lag_ac, mw) if len(lag_ac) > 10 else np.nan,
            "lag_start_to_online_y": _wmedian(lag_sc, mw) if len(lag_sc) > 10 else np.nan,
            "lag_submitted_to_approved_y": _wmedian(lag_sa, mw) if len(lag_sa) > 10 else np.nan,
            "n_cohort": int(cohort.sum()), "n_built_with_dates": int(len(lag_ac))}


PACE = {1.0: 1.5, 0.5: 1.0, 1.25: 2.0}     # build_factor -> multiple of the record year allowed


def _record_annual_additions(q, qm, techs) -> float:
    """Largest calendar-year capacity commissioned in the source's history (MW)."""
    comm = _first(qm, "commissioned", 0)
    built = q[q["status"].isin(["operating", "retired", "mothballed"])]
    d = comm.reindex(built.index)
    yr = d.dt.year
    by = built["mw"].groupby(yr).sum()
    by = by[(by.index >= 2000) & (by.index < pd.Timestamp.today().year)]
    return float(by.max()) if len(by) else 0.0


def _source_for(p, techs):
    op = p[p["technology"].isin(techs) & (p["status"] == "operating")]
    if op.empty:
        return None
    return int(op.groupby("primary_source_id")["mw"].sum().idxmax())


def capacity_paths(lake, months: pd.DatetimeIndex, build_factor: float = 1.0) -> tuple[pd.DataFrame, dict]:
    """Monthly operating capacity (MW) per group from now to the end of `months`, plus the assumptions used."""
    p, m = _load(lake)
    today = pd.Timestamp.today().normalize()
    out, notes = {}, {}
    for group, techs in GROUPS.items():
        src = _source_for(p, techs)
        if src is None:
            out[group] = pd.Series(0.0, index=months)
            continue
        q = p[p["technology"].isin(techs) & (p["primary_source_id"] == src)].set_index("id")
        qm = m[m["project_id"].isin(q.index)]
        group_st = history_stats(q.reset_index(), qm, techs)
        def merged(st, fallback):
            return {k: (st[k] if (isinstance(st[k], dict) and st[k]) or isinstance(st[k], int) or
                        (isinstance(st[k], float) and np.isfinite(st[k])) else fallback[k]) for k in fallback}
        stats_by_tech, stats_by_band = {}, {}
        for t in techs:                       # per technology, then per size band where the history is large enough
            stats_by_tech[t] = merged(history_stats(q.reset_index(), qm, [t]), group_st)
            for lo, hi, name in SIZE_BANDS:
                stats_by_band[(t, name)] = merged(history_stats(q.reset_index(), qm, [t], lo, hi), stats_by_tech[t])
        rnd = lambda v: round(v, 3) if isinstance(v, float) else ({a: round(b, 3) for a, b in v.items()} if isinstance(v, dict) else v)
        notes[group] = {"source_id": src, **{t: {k: rnd(v) for k, v in d.items()} for t, d in stats_by_tech.items()},
                        "by_size": {f"{t} {b}": {k: rnd(v) for k, v in d.items()
                                                  if k in ("p_build_consented", "lag_approved_to_online_y", "n_cohort",
                                                           "n_built_with_dates")}
                                    for (t, b), d in stats_by_band.items()},
                        "very_large_min_lag_y": {t: v for t, v in VERY_LARGE_MIN_LAG_Y.items() if t in techs}}
        est_comm = _first(qm, "commissioned", 1)
        est_dec = _first(qm, "decommissioned", 1)
        appr, start, subm = _first(qm, "planning_approved"), _first(qm, "construction_start"), _first(qm, "planning_submitted")
        cap = pd.Series(0.0, index=months)
        operating = q[q["status"] == "operating"]
        for pid, r in operating.iterrows():
            end = est_dec.get(pid)
            cap += np.where((months < end) if pd.notna(end) else True, r["mw"] or 0.0, 0.0)
        adds = []
        for pid, r in q[q["status"].isin(["construction", "permitted", "pre_permit", "announced"])].iterrows():
            mw = float(r["mw"] or 0.0)
            tech = r["technology"]
            st = stats_by_band.get((tech, band_of(mw)), stats_by_tech.get(tech, group_st))
            lag_default = DEFAULT_LAG_YEARS.get(tech, 3.0)
            if pd.notna(est_comm.get(pid)):
                adds.append((est_comm[pid], mw * (0.9 if r["status"] == "construction" else 0.5), 0))
                continue
            if r["status"] == "construction":
                prob = st["p_finish_started"] if np.isfinite(st["p_finish_started"]) else 0.9
                lag = st["lag_start_to_online_y"] if np.isfinite(st["lag_start_to_online_y"]) else lag_default / 2
                base, spread = start.get(pid, today), SPREAD_MONTHS.get(tech, (12, 36, 48))[0]
            elif r["status"] == "permitted":
                prob = st["p_build_consented"] if np.isfinite(st["p_build_consented"]) else 0.4
                a0 = appr.get(pid)
                if pd.notna(a0) and st["p_by_age"]:
                    age = (today - a0).days / 365.25
                    ks = sorted(st["p_by_age"])
                    prob = st["p_by_age"][max(k for k in ks if k <= max(age, 0))]
                lag = st["lag_approved_to_online_y"] if np.isfinite(st["lag_approved_to_online_y"]) else lag_default
                if mw >= VERY_LARGE_MW:
                    lag = max(lag, VERY_LARGE_MIN_LAG_Y.get(tech, 0.0))
                base, spread = appr.get(pid, today), SPREAD_MONTHS.get(tech, (12, 36, 48))[1]
            else:
                pa = st["p_approve"] if np.isfinite(st["p_approve"]) else 0.6
                pb = st["p_build_consented"] if np.isfinite(st["p_build_consented"]) else 0.4
                prob = pa * pb
                lag = ((st["lag_submitted_to_approved_y"] if np.isfinite(st["lag_submitted_to_approved_y"]) else 1.0)
                       + (st["lag_approved_to_online_y"] if np.isfinite(st["lag_approved_to_online_y"]) else lag_default))
                if mw >= VERY_LARGE_MW:
                    lag = max(lag, VERY_LARGE_MIN_LAG_Y.get(tech, 0.0) + 1.0)   # plus at least a year to consent
                base, spread = subm.get(pid, today), SPREAD_MONTHS.get(tech, (12, 36, 48))[2]
            base = base if pd.notna(base) else today
            when = base + pd.Timedelta(days=int(lag * 365.25))
            adds.append((when, mw * prob, spread if when < today else 0))
        wanted = pd.Series(0.0, index=months)        # cumulative additions the pipeline would deliver
        for when, mw, spread in adds:
            mw *= build_factor
            if spread:
                # date already passed: spread evenly over the next `spread` months
                k = np.arange(1, len(months) + 1)
                wanted += mw * np.clip(k / spread, 0, 1)
            else:
                wanted += np.where(months >= when, mw, 0.0)
        # pace: no year may add more than `pace` x the fastest year on record (queued capacity waits)
        rec = _record_annual_additions(q, qm, techs)
        pace = PACE.get(build_factor, 1.5) if group != "nuclear" else np.inf
        limit_m = rec * pace / 12 if rec > 0 else np.inf
        built, delivered = 0.0, []
        for v in wanted.values:
            step = min(max(v - built, 0.0), limit_m)
            built += step
            delivered.append(built)
        cap += np.array(delivered)
        notes[group]["record_year_mw"] = round(rec, 0)
        notes[group]["pace_limit_mw_per_year"] = None if not np.isfinite(limit_m) else round(limit_m * 12, 0)
        notes[group]["pipeline_mw_not_delivered_by_end"] = round(float(wanted.iloc[-1] - built), 0)
        out[group] = cap
    if "storage" in out:
        out["storage"], notes["storage_official"] = battery_calibration(lake, months, out["storage"], p, m)
    df = pd.DataFrame(out, index=months)
    log.info("forecast: capacity paths (MW, %s -> %s): %s", months[0].date(), months[-1].date(),
             "; ".join(f"{g} {df[g].iloc[0]:,.0f} -> {df[g].iloc[-1]:,.0f}" for g in df))
    return df, notes


BATTERY_CATCH_UP_MONTHS = 18          # REPD's battery records trail commissioning; its pipeline catches up


def battery_calibration(lake, months: pd.DatetimeIndex, path: pd.Series, p: pd.DataFrame, m: pd.DataFrame):
    """Grid-scale batteries: REPD lists fewer than DESNZ counts (DUKES 5.16: 7.5 GW at the end of 2025 against
    about 5 GW in REPD), because its records lag commissioning. The shortfall at DESNZ's latest year end is added
    to the REPD path and fades out over BATTERY_CATCH_UP_MONTHS, as the projects REPD still shows under
    construction come through its pipeline. Unchanged when the DUKES series is not in the lake."""
    off = lake.read_daily(codes=["UK.DUKES.STORAGE.BATTERY.CAP"])
    if off.empty:
        return path, {"included": False, "note": "DUKES 5.16 not loaded"}
    off = off.assign(obs_date=pd.to_datetime(off["obs_date"])).sort_values("obs_date")
    d, official = off["obs_date"].iloc[-1], float(off["value"].iloc[-1])
    bat = p[p["technology"] == "battery"]
    on = _first(m[m["project_id"].isin(bat["id"])], "commissioned", 0)
    listed = float(bat[(bat["status"].isin(["operating", "retired", "mothballed"]))
                       & bat["id"].map(on).le(d)]["mw"].sum())
    gap = max(official - listed, 0.0)
    k = ((months.year - d.year) * 12 + (months.month - d.month)).values
    fade = np.clip(1 - k / BATTERY_CATCH_UP_MONTHS, 0, 1)
    return path + gap * fade, {"included": True, "as_of": str(d.date()), "desnz_mw": round(official),
                               "repd_listed_mw": round(listed), "gap_mw": round(gap),
                               "fades_over_months": BATTERY_CATCH_UP_MONTHS}


def official_battery_by_year(lake) -> dict:
    """DESNZ grid-scale battery capacity at each year end, MW (DUKES 5.16), or {}."""
    off = lake.read_daily(codes=["UK.DUKES.STORAGE.BATTERY.CAP"])
    return {pd.Timestamp(d).year: float(v) for d, v in zip(off["obs_date"], off["value"])} if len(off) else {}


def small_solar_path(lake, months: pd.DatetimeIndex, build_factor: float = 1.0) -> tuple[pd.Series, dict]:
    """Rooftop and other small solar that REPD does not list: DESNZ's total capacity minus REPD's operating
    capacity, carried forward from its latest value at its trend over the last 24 months (never negative).
    Zero when the DESNZ series (fetchers/desnz.py) is not in the lake yet."""
    d = lake.read_daily(codes=["UK.DESNZ.SOLAR.CAP", "CAP.OPER.SOLAR.GB", "CAP.OPER.SOLAR.GBR"])
    if d.empty or "UK.DESNZ.SOLAR.CAP" not in set(d["series_code"]):
        return pd.Series(0.0, index=months), {"included": False, "note": "no DESNZ solar data yet"}
    # DESNZ's figure is for Great Britain: subtract GB's listed sites (the UK series only until GB is built)
    gb = "CAP.OPER.SOLAR.GB" if "CAP.OPER.SOLAR.GB" in set(d["series_code"]) else "CAP.OPER.SOLAR.GBR"
    d = d[d["series_code"].isin(["UK.DESNZ.SOLAR.CAP", gb])].replace({"series_code": {gb: "CAP.OPER.SOLAR.GBR"}})
    w = d.pivot_table(index="obs_date", columns="series_code", values="value")
    w.index = pd.to_datetime(w.index)
    w = w.reindex(pd.date_range(w.index.min(), w.index.max(), freq="D")).ffill().resample("MS").last()
    small = (w["UK.DESNZ.SOLAR.CAP"] - w.get("CAP.OPER.SOLAR.GBR", 0.0)).dropna()
    small = small[small.index <= w["UK.DESNZ.SOLAR.CAP"].dropna().index.max()].clip(lower=0)
    if small.empty:
        return pd.Series(0.0, index=months), {"included": False, "note": "DESNZ and REPD do not overlap"}
    recent = small[small.index >= small.index.max() - pd.DateOffset(months=24)]
    slope = float(np.polyfit(np.arange(len(recent)), recent.values, 1)[0]) if len(recent) >= 6 else 0.0
    slope = max(slope, 0.0) * build_factor
    k = ((months.year - small.index.max().year) * 12 + (months.month - small.index.max().month)).values
    path = pd.Series(float(small.iloc[-1]) + slope * np.clip(k, 0, None), index=months)
    return path, {"included": True, "small_mw_now": round(float(small.iloc[-1])), "growth_mw_per_year": round(slope * 12),
                  "as_of": str(small.index.max().date())}
