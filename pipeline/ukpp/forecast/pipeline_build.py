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
    historical share of consented capacity (consented since 2014, Kaplan-Meier) that was built, given how long the consent
    has already gone unbuilt (stale consents are rarely built); if the date has passed, spread over the next
    36 months (60 for offshore wind);
  * applications awaiting a decision (pre_permit): probability = historical approval rate x build rate.
Removals: operating projects with an estimated decommissioning date (e.g. the AGR nuclear stations).
Pace: whatever the consented and planned pipeline implies, no year adds more than the largest year of additions
in the last ten (0.75x in the slow-build scenario, 1.5x in the fast one); the rest queues for later years.
Projects under construction always proceed. The slow / fast scenarios also scale every project's expected
capacity by 0.5 / 1.25.

Every probability and lag is computed from the user's own REPD history, separately for projects under 5 MW,
5-30 MW and 30 MW+, as capacity-weighted medians (so the many small rooftop and FiT-era schemes, which were
built within months, do not set the pace for large farms). Projects of 100 MW+ hardly appear in the history,
so their consent-to-operation time has a floor (3 years for solar, 4.5 for onshore wind).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..projects import corrections
from ..runlog import log

GROUPS = {"wind": ["wind_onshore", "wind_offshore"], "solar": ["solar_pv"], "nuclear": ["nuclear"],
          "storage": ["battery"]}           # batteries: used by the hourly model (forecast/hourly.py) only
DEFAULT_LAG_YEARS = {"wind_onshore": 2.5, "wind_offshore": 4.0, "solar_pv": 1.5, "nuclear": 8.0, "battery": 1.5}
# when a project's expected date has already passed, its capacity is spread over this many months
# (under construction, consented, awaiting decision); offshore wind and nuclear take longer to finish
SPREAD_MONTHS = {"wind_offshore": (30, 60, 72), "nuclear": (36, 96, 120)}


def _load(lake):
    root = lake.root / "projects"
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


# Probabilities and lead times come from projects consented since ERA_FROM: the current era of grid queues, CfD
# auctions and large schemes. The earlier 2010-2018 cohort (Feed-in Tariff solar built within months, onshore wind
# before the 2015 planning change) built far more of what it consented than recent cohorts are doing.
ERA_FROM = "2014-01-01"
KM_HORIZON_Y = 10.0
KM_STEP_Y = 0.25
DEAD = ["cancelled", "shelved", "refused"]


def build_curve(appr: pd.Series, built_at: pd.Series, status: pd.Series, mw: pd.Series, today: pd.Timestamp) -> pd.Series:
    """Share of consented capacity built within t years of consent (t = 0, 0.25, ... 10), capacity-weighted
    Kaplan-Meier. Built projects count at their build age; cancelled ones stay in the denominator and are never
    built; projects still pending count only up to their present age (they may yet be built). This uses the
    recent cohorts without treating their pending projects as failures or as successes."""
    ok = appr.notna() & mw.gt(0)
    a, b, st, w = appr[ok], built_at.reindex(appr.index)[ok], status[ok], mw[ok]
    built = st.isin(["operating", "retired", "mothballed"]) & b.notna()
    t_build = ((b - a).dt.days / 365.25).clip(lower=0).where(built)
    dead = st.isin(DEAD)
    age_now = (today - a).dt.days / 365.25
    grid = np.arange(0, KM_HORIZON_Y + 1e-9, KM_STEP_Y)
    S, out = 1.0, []
    for t in grid:
        out.append(1 - S)
        t1 = t + KM_STEP_Y
        # at risk at t: not built before t, and observed at t (built later, dead, or pending and older than t)
        risk = (~(t_build < t)) & (t_build.notna() | dead | (age_now > t))
        ev = t_build.ge(t) & t_build.lt(t1)
        r = float(w[risk].sum())
        if r > 0:
            S *= 1 - float(w[ev & risk].sum()) / r
    return pd.Series(out, index=grid)


def _km_stats(F: pd.Series) -> dict:
    """p_build, the chance given age, and the median remaining wait given age, from a build curve."""
    if F is None or F.empty or F.iloc[-1] <= 0:
        return {}
    Fend = float(F.iloc[-1])

    def p_at(age):
        f = float(np.interp(age, F.index, F.values))
        return max(Fend - f, 0.0) / max(1 - f, 1e-9)

    def wait_at(age):
        f = float(np.interp(age, F.index, F.values))
        half = f + (Fend - f) / 2
        later = F[(F.index >= age) & (F.values >= half - 1e-12)]
        return float(later.index[0] - age) if len(later) else np.nan
    return {"p_build": Fend, "p_by_age": {k: round(p_at(k), 3) for k in (0, 1, 2, 3, 4, 5, 6, 8, 10)},
            "p_at": p_at, "wait_at": wait_at, "median_y": wait_at(0.0)}


def history_stats(p, m, techs, mw_lo: float = 0, mw_hi: float = np.inf) -> dict:
    """Probabilities and lags for projects of mw_lo-mw_hi MW. Consent -> operation from a capacity-weighted
    Kaplan-Meier curve over consents since ERA_FROM (build_curve); construction -> operation and application ->
    consent from projects started / submitted since ERA_FROM. All lags are capacity-weighted medians."""
    today = pd.Timestamp.today().normalize()
    q = p[p["technology"].isin(techs)].set_index("id")
    q = q[(q["mw"] >= mw_lo) & (q["mw"] < mw_hi)]
    appr, start, comm = _first(m, "planning_approved"), _first(m, "construction_start"), _first(m, "commissioned", 0)
    refused, subm = _first(m, "planning_refused"), _first(m, "planning_submitted")
    built = q["status"].isin(["operating", "retired", "mothballed"])
    a = appr.reindex(q.index)
    cohort = a.ge(ERA_FROM) & a.le(today - pd.DateOffset(years=1))
    mw = q["mw"].fillna(0)
    c = comm.reindex(q.index)
    km = _km_stats(build_curve(a[cohort], c, q["status"], mw, today)) if cohort.sum() > 20 else {}
    s = start.reindex(q.index)
    started = s.ge(ERA_FROM) & s.le(today - pd.DateOffset(years=2))
    fin = build_curve(s[started], c, q["status"], mw, today) if started.sum() > 10 else None
    p_finish = float(fin.loc[6.0]) if fin is not None else np.nan
    lag_sc = ((c - s).dt.days / 365.25)[s.notna() & c.notna() & (c > s) & s.ge(ERA_FROM)]
    sub = subm.reindex(q.index)
    decided = sub.ge(ERA_FROM) & sub.le(today - pd.DateOffset(years=2)) & (a.notna() | refused.reindex(q.index).notna())
    p_approve = float(mw[decided & a.notna()].sum() / max(mw[decided].sum(), 1)) if decided.sum() > 20 else np.nan
    lag_sa = ((a - sub).dt.days / 365.25)[decided & a.notna() & (a > sub)]
    return {"p_build_consented": km.get("p_build", np.nan), "p_finish_started": p_finish, "p_approve": p_approve,
            "p_by_age": km.get("p_by_age", {}), "_p_at": km.get("p_at"), "_wait_at": km.get("wait_at"),
            "lag_approved_to_online_y": km.get("median_y", np.nan),
            "lag_start_to_online_y": _wmedian(lag_sc, mw) if len(lag_sc) > 10 else np.nan,
            "lag_submitted_to_approved_y": _wmedian(lag_sa, mw) if len(lag_sa) > 10 else np.nan,
            "n_cohort": int(cohort.sum()), "n_built_with_dates": int((cohort & built & c.notna()).sum()),
            "era_from": ERA_FROM}


# Contracts for Difference. A consented project that has won a CfD is far likelier to be built, and does not go
# stale with age as other consents do (REPD history: solar with a CfD still had a 30% chance four years after
# consent, without one 9%). Its chance is the delivery record of the CfD rounds old enough to judge (awarded at least
# CFD_JUDGE_YEARS ago): capacity operating or under construction, plus half of what is still only consented, over
# all capacity awarded (cancelled and shelved count as failures). On the REPD of Dec 2026 that is about 0.92
# (rounds 1-4). Timing: the round's award year plus a typical award-to-operation time; if that has passed, spread
# over the next months as for other consents. Checked 6 Dec 2026.
CFD_ROUND_YEAR = {"AR1": 2015, "AR2": 2017, "AR3": 2019, "AR4": 2022, "AR5": 2023, "AR6": 2024, "AR7": 2026,
                  "AR7a": 2026}
CFD_JUDGE_YEARS = 4
CFD_DELIVERY_Y = {"wind_offshore": 5.0, "wind_onshore": 3.0, "solar_pv": 2.5, "battery": 2.0}
CFD_MIN_MW = 1000.0


def _cfd_year(rnd) -> int | None:
    """Award year of a CfD round label ('AR6', 'AR6 & AR7a' -> the latest named)."""
    import re
    ys = [CFD_ROUND_YEAR[k] for k in re.findall(r"AR\d+a?", str(rnd or "")) if k in CFD_ROUND_YEAR]
    return max(ys) if ys else None


def cfd_delivery(p: pd.DataFrame, today: pd.Timestamp | None = None) -> dict:
    """Delivery rate of CfD rounds awarded at least CFD_JUDGE_YEARS ago (capacity-weighted), or {} if too little."""
    today = today or pd.Timestamp.today().normalize()
    if "cfd_round" not in p:
        return {}
    q = p[p["cfd_round"].notna() & p["technology"].isin(list(CFD_DELIVERY_Y))].copy()
    q["year"] = q["cfd_round"].map(_cfd_year)
    q = q[q["year"].notna() & (q["year"] <= today.year - CFD_JUDGE_YEARS)]
    mw = q["mw"].fillna(0.0)
    st = q["status"].replace({"retired": "operating", "mothballed": "operating"})
    total = float(mw.sum())
    if total < CFD_MIN_MW:
        return {}
    ok = float(mw[st.isin(["operating", "construction"])].sum()) + 0.5 * float(mw[st == "permitted"].sum())
    return {"p_build": round(ok / total, 3), "judged_mw": round(total), "rounds": sorted(q["cfd_round"].unique().tolist()),
            "failed_mw": round(float(mw[st.isin(DEAD)].sum()))}


# build_factor -> multiple of the best year of the last RECORD_YEARS allowed for consented and planned projects
PACE = {1.0: 1.0, 0.5: 0.75, 1.25: 1.5}
RECORD_YEARS = 10


def _record_annual_additions(q, qm, techs) -> float:
    """Largest calendar-year capacity commissioned in the last RECORD_YEARS complete years (MW): today's supply
    chain, grid and planning system rather than the 2015 Feed-in Tariff rush."""
    comm = _first(qm, "commissioned", 0)
    built = q[q["status"].isin(["operating", "retired", "mothballed"])]
    d = comm.reindex(built.index)
    yr = d.dt.year
    by = built["mw"].groupby(yr).sum()
    this = pd.Timestamp.today().year
    by = by[(by.index >= this - RECORD_YEARS) & (by.index < this)]
    return float(by.max()) if len(by) else 0.0


def _official_battery_record(lake) -> float:
    """Largest year of grid-scale battery additions in DESNZ's count (DUKES 5.16), MW; 0 without it."""
    off = official_battery_by_year(lake)
    ys = sorted(off)
    return max((off[b] - off[a] for a, b in zip(ys, ys[1:])), default=0.0)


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
            ok = lambda v: ((isinstance(v, dict) and v) or isinstance(v, (int, str)) or callable(v)
                            or (isinstance(v, float) and np.isfinite(v)))
            out = {k: (st.get(k) if ok(st.get(k)) else fallback.get(k)) for k in fallback}
            # the chance-given-age curve and the wait go together with the p_build they came from
            if not ok(st.get("_p_at")):
                out["_p_at"], out["_wait_at"] = fallback.get("_p_at"), fallback.get("_wait_at")
            return out
        stats_by_tech, stats_by_band = {}, {}
        for t in techs:                       # per technology, then per size band where the history is large enough
            stats_by_tech[t] = merged(history_stats(q.reset_index(), qm, [t]), group_st)
            for lo, hi, name in SIZE_BANDS:
                stats_by_band[(t, name)] = merged(history_stats(q.reset_index(), qm, [t], lo, hi), stats_by_tech[t])
        rnd = lambda v: round(v, 3) if isinstance(v, float) else ({a: round(b, 3) for a, b in v.items()} if isinstance(v, dict) else v)
        notes[group] = {"source_id": src, **{t: {k: rnd(v) for k, v in d.items() if not k.startswith("_")}
                                             for t, d in stats_by_tech.items()},
                        "by_size": {f"{t} {b}": {k: rnd(v) for k, v in d.items()
                                                  if k in ("p_build_consented", "lag_approved_to_online_y", "n_cohort",
                                                           "n_built_with_dates")}
                                    for (t, b), d in stats_by_band.items()},
                        "very_large_min_lag_y": {t: v for t, v in VERY_LARGE_MIN_LAG_Y.items() if t in techs}}
        cfd = cfd_delivery(p, today)
        notes[group]["cfd"] = cfd
        est_comm = _first(qm, "commissioned", 1)
        est_dec = _first(qm, "decommissioned", 1)
        appr, start, subm = _first(qm, "planning_approved"), _first(qm, "construction_start"), _first(qm, "planning_submitted")
        sched = corrections.NUCLEAR_SCHEDULE if group == "nuclear" else {}
        cap = pd.Series(0.0, index=months)
        operating = q[q["status"] == "operating"]
        for pid, r in operating.iterrows():
            end = est_dec.get(pid)
            sc = sched.get(str(r.get("source_record_id"))) if group == "nuclear" else None
            if sc and sc.get("close"):
                end = pd.Timestamp(sc["close"])          # the operator's announced end of generation
            cap += np.where((months < end) if pd.notna(end) else True, r["mw"] or 0.0, 0.0)
        adds = []                                   # (when, MW x probability, spread months, under construction?)
        for pid, r in q[q["status"].isin(["construction", "permitted", "pre_permit", "announced"])].iterrows():
            mw = float(r["mw"] or 0.0)
            tech = r["technology"]
            st = stats_by_band.get((tech, band_of(mw)), stats_by_tech.get(tech, group_st))
            lag_default = DEFAULT_LAG_YEARS.get(tech, 3.0)
            if group == "nuclear":
                # new nuclear follows the official schedule (corrections.NUCLEAR_SCHEDULE); a reactor without one
                # (no consent and no investment decision) is not counted
                sc = sched.get(str(r.get("source_record_id")))
                if sc and sc.get("online"):
                    adds.append((pd.Timestamp(sc["online"]), mw * sc["p"], 0, r["status"] == "construction"))
                continue
            if pd.notna(est_comm.get(pid)):
                adds.append((est_comm[pid], mw * (0.9 if r["status"] == "construction" else 0.5), 0,
                             r["status"] == "construction"))
                continue
            if r["status"] == "construction":
                prob = st["p_finish_started"] if np.isfinite(st["p_finish_started"]) else 0.9
                lag = st["lag_start_to_online_y"] if np.isfinite(st["lag_start_to_online_y"]) else lag_default / 2
                base, spread = start.get(pid, today), SPREAD_MONTHS.get(tech, (12, 36, 48))[0]
            elif r["status"] == "permitted" and cfd and _cfd_year(r.get("cfd_round")) and tech in CFD_DELIVERY_Y:
                # holds a CfD: the CfD rounds' delivery record, timed from the award year (no ageing)
                prob = cfd["p_build"]
                base = pd.Timestamp(_cfd_year(r.get("cfd_round")), 7, 1)
                lag = CFD_DELIVERY_Y[tech]
                spread = SPREAD_MONTHS.get(tech, (12, 36, 48))[1]
            elif r["status"] == "permitted":
                prob = st["p_build_consented"] if np.isfinite(st["p_build_consented"]) else 0.4
                a0 = appr.get(pid)
                lag = st["lag_approved_to_online_y"] if np.isfinite(st["lag_approved_to_online_y"]) else lag_default
                if pd.notna(a0) and callable(st.get("_p_at")):
                    # an unbuilt consent of this age: its chance and its remaining wait from the build curve
                    age = max((today - a0).days / 365.25, 0.0)
                    prob = st["_p_at"](age)
                    w = st["_wait_at"](age)
                    lag = age + (w if np.isfinite(w) else lag_default)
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
            adds.append((when, mw * prob, spread if when < today else 0, r["status"] == "construction"))
        k = np.arange(1, len(months) + 1)

        def path(items):
            w = pd.Series(0.0, index=months)
            for when, mw_, spread, _ in items:
                mw_ *= build_factor
                # date already passed: spread evenly over the next `spread` months
                w += mw_ * np.clip(k / spread, 0, 1) if spread else np.where(months >= when, mw_, 0.0)
            return w
        cons_w = path([a_ for a_ in adds if a_[3]])          # under construction: built on its own schedule
        rest_w = path([a_ for a_ in adds if not a_[3]])      # consented and planned: limited by the build pace
        # pace: in any year, all additions together may not exceed `pace` x the best year of the last ten (projects
        # under construction always proceed; consented ones queue for what is left)
        rec = _record_annual_additions(q, qm, techs)
        if group == "storage":
            rec = max(rec, _official_battery_record(lake))
        pace = PACE.get(build_factor, 1.0) if group != "nuclear" else np.inf
        limit_m = rec * pace / 12 if rec > 0 else np.inf
        built, delivered, prev_c = 0.0, [], 0.0
        for c_, v in zip(cons_w.values, rest_w.values):
            room = max(limit_m - (c_ - prev_c), 0.0)
            prev_c = c_
            step = min(max(v - built, 0.0), room)
            built += step
            delivered.append(c_ + built)
        cap += np.array(delivered)
        notes[group]["record_year_mw"] = round(rec, 0)
        notes[group]["pace_limit_mw_per_year"] = None if not np.isfinite(limit_m) else round(limit_m * 12, 0)
        notes[group]["under_construction_mw_expected"] = round(float(cons_w.iloc[-1]), 0)
        notes[group]["pipeline_mw_not_delivered_by_end"] = round(float(rest_w.iloc[-1] - built), 0)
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
