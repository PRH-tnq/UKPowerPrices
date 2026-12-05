"""Daily capacity & reserves series built from project milestones.

For every (metric, technology group, region) a step series is produced and
stored sparsely (only change-points; fill_method='ffill'), so any date's value
is the last change-point on or before it — i.e. a true daily series.

Metrics
  OPER  operating capacity        + at commissioned, - at decommissioned
  CONS  under construction         + at construction_start, - at commissioned/cancelled
  FID   cumulative capacity FID'd  + at fid
  PIPE  announced, not yet built   + at first_mention, - at commissioned/cancelled/refused/expired

Fields (oil & gas extraction) use reserves instead of MW:
  RESOP producing-field reserves  + at production_start   (mmbbl oil, bcm gas)
  RESFID reserves FID'd           + at fid

Double counting: several sources cover the same assets (REPD + GEM in GB,
EIA-860 + GEM in the US, GEM single trackers + the Integrated Power Tracker).
For each (country, technology group) only the highest-priority source that
has data is used. The choice is logged and stored in the series description.

Regions: GLOBAL, continent, sub-region, each focus country (ISO3, e.g. GBR = the UK) and GB (the UK without
Northern Ireland, which is in the all-island market). Corrections (projects/corrections.py) are applied first.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from .. import registry
from ..runlog import log
from .normalise import tech_group

# lower = preferred
SOURCE_PRIORITY = {"PAID_1": 0, "REPD": 1, "EIA860": 1, "DUKES": 1, "GEM_SOLAR": 2, "GEM_WIND": 2, "GEM_HYDRO": 2,
                   "GEM_BIO": 2, "GEM_GEO": 2, "GEM_NUCLEAR": 2, "GEM_COAL": 2, "GEM_GOGPT": 2,
                   "GEM_GOGET": 2, "GEM_GGIT": 2, "GEM_GIPT": 3}
RENEW = {"SOLAR", "WIND_ON", "WIND_OFF", "HYDRO", "BIO", "GEO", "MARINE"}
STORAGE = {"STORAGE_BATT", "STORAGE_PHS", "STORAGE_OTHER"}
WIND = {"WIND_ON", "WIND_OFF"}
FIELD_GROUPS = {"OIL_FIELD", "GAS_FIELD", "OILGAS_FIELD", "FIELDS"}  # FIELDS = relabelled reserves stream
METRIC_NAMES = {"OPER": "operating", "CONS": "under construction", "FID": "cumulative FID'd",
                "PIPE": "announced pipeline", "RESOP": "reserves in producing fields", "RESFID": "reserves FID'd"}


def _best_dates(milestones: pd.DataFrame) -> pd.DataFrame:
    """Actual (non-estimate) best date per project & milestone -> wide frame."""
    m = milestones[milestones["is_estimate"].astype(int) == 0].copy()
    if m.empty:
        return pd.DataFrame()
    prec_rank = {"day": 0, "month": 1, "quarter": 2, "year": 3}
    m["_p"] = m["date_precision"].map(prec_rank).fillna(4)
    m["event_date"] = pd.to_datetime(m["event_date"])
    m = m.sort_values(["project_id", "milestone", "_p", "event_date"])
    best = m.drop_duplicates(["project_id", "milestone"], keep="first")
    return best.pivot(index="project_id", columns="milestone", values="event_date")


def select_sources(projects: pd.DataFrame) -> pd.DataFrame:
    """Keep only the preferred source per (country, tech_group)."""
    # DUKES lists current stations and recent closures only, with year-only dates: the step series keep GEM's
    # unit-level history for thermal plant (the database still prefers DUKES for each station, dedup.py)
    p = projects[projects["_src"] != "DUKES"].copy()
    p["_prio"] = p["_src"].map(SOURCE_PRIORITY).fillna(5)
    p["_cty"] = p["country_iso3"].fillna("UNK")
    best = p.groupby(["_cty", "tech_group"])["_prio"].transform("min")
    kept = p[p["_prio"] == best]
    dropped = len(p) - len(kept)
    if dropped:
        log.info("rollup: %d project rows excluded as lower-priority duplicates of another source", dropped)
    return kept


def _events(p: pd.DataFrame, dates: pd.DataFrame, baseline: pd.Timestamp, today: pd.Timestamp) -> pd.DataFrame:
    """One row per (project, metric, date, delta)."""
    d = dates.reindex(p["id"].astype("int64"))
    d.index = p.index
    def col(name):
        return d[name] if name in d.columns else pd.Series(pd.NaT, index=p.index)
    commissioned = col("commissioned").fillna(col("first_power")).fillna(col("production_start"))
    decom = col("decommissioned")
    cons = col("construction_start")
    fid = col("fid")
    first = col("first_mention").fillna(col("announced")).fillna(col("planning_submitted")).fillna(col("discovery"))
    ended = col("cancelled").fillna(col("planning_refused")).fillna(col("planning_expired"))

    is_field = p["tech_group"].isin(FIELD_GROUPS)
    status = p["status"].fillna("unknown")
    # operating with no date -> assume online at baseline
    online_undated = commissioned.isna() & status.isin(["operating", "mothballed"])
    commissioned = commissioned.where(~online_undated, baseline)
    # retired with no decommission date is unplaceable -> exclude from OPER
    unplaceable = status.eq("retired") & decom.isna()

    rows = []
    def add(mask, metric, when, sign, qty):
        ok = mask & when.notna() & qty.notna() & (qty != 0)
        if ok.any():
            w = when[ok].clip(lower=baseline)
            keep = w <= today
            rows.append(pd.DataFrame({"idx": p.index[ok][keep], "metric": metric,
                                      "date": w[keep].values, "delta": (sign * qty[ok])[keep].values}))

    cap = pd.to_numeric(p["qty"], errors="coerce")
    power = ~is_field
    add(power & ~unplaceable, "OPER", commissioned, 1, cap)
    # an end dated before its start (a data error in the source) closes the window on its first day, so a
    # stock can never go negative (audit, 5 Dec 2026: CAP.CONS / CAP.PIPE had dipped below zero)
    not_before = lambda end, start: end.where(~(end < start), start)
    add(power & ~unplaceable & commissioned.notna(), "OPER", not_before(decom, commissioned), -1, cap)
    add(power, "CONS", cons, 1, cap)
    cons_end = commissioned.where(commissioned.notna(), ended)
    add(power & cons.notna(), "CONS", not_before(cons_end, cons), -1, cap)
    add(power, "FID", fid, 1, cap)
    add(power, "PIPE", first, 1, cap)
    pipe_end = commissioned.where(commissioned.notna(), ended)
    add(power & first.notna(), "PIPE", not_before(pipe_end, first), -1, cap)
    # fields: reserves (oil and gas separately are handled by caller via qty column)
    add(is_field, "RESOP", commissioned, 1, cap)
    add(is_field, "RESFID", fid, 1, cap)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["idx", "metric", "date", "delta"])


def build(lake, cfg) -> int:
    projects, milestones, _ = lake.read_projects()
    if projects.empty:
        log.info("rollup: no projects loaded")
        return 0
    from . import corrections
    projects = corrections.prepare(projects.copy())        # UK nation, net nuclear capacity
    projects["tech_group"] = projects["technology"].map(tech_group)
    for c in ("capacity_mw", "storage_mwh", "capacity_value", "reserves_oil_mmbbl", "reserves_gas_bcm"):
        projects[c] = pd.to_numeric(projects[c], errors="coerce")
    projects["id"] = projects["id"].astype("int64")
    milestones = milestones.copy()
    milestones["project_id"] = milestones["project_id"].astype("int64")
    dates = _best_dates(milestones)
    baseline = pd.Timestamp(cfg.baseline_date)
    today = pd.Timestamp(date.today())
    kept = select_sources(projects)
    focus = set(cfg.focus_countries)

    # quantity streams: (label, unit, frame with qty, tech_group override)
    streams = []
    pw = kept[~kept["tech_group"].isin(FIELD_GROUPS | {"LNG_EXPORT", "LNG_IMPORT", "GAS_PIPELINE", "OIL_PIPELINE"})]
    streams.append(("CAP", "MW", pw.assign(qty=pw["capacity_mw"])))
    st = kept[kept["tech_group"].isin(STORAGE) & kept["storage_mwh"].notna()]
    streams.append(("CAPE", "MWh", st.assign(qty=st["storage_mwh"])))
    lng = kept[kept["tech_group"].isin({"LNG_EXPORT", "LNG_IMPORT"}) &
               kept["capacity_unit"].fillna("").str.lower().str.contains("mtpa")]
    streams.append(("CAP", "mtpa", lng.assign(qty=lng["capacity_value"])))
    fields = kept[kept["tech_group"].isin(FIELD_GROUPS)]
    streams.append(("OIL", "mmbbl", fields.assign(qty=fields["reserves_oil_mmbbl"], tech_group="FIELDS")))
    streams.append(("GAS", "bcm", fields.assign(qty=fields["reserves_gas_bcm"], tech_group="FIELDS")))

    src_choice = (kept.groupby(["country_iso3", "tech_group"])["_src"].first()
                  .reset_index().groupby("tech_group")["_src"].agg(lambda s: ", ".join(sorted(set(s)))))
    out_frames = []
    for prefix, unit, frame in streams:
        if frame.empty:
            continue
        ev = _events(frame, dates, baseline, today)
        if ev.empty:
            continue
        ev = ev.join(frame[["tech_group", "country_iso3", "region_code", "subregion_code", "uk_nation"]], on="idx")
        # tech aggregates
        groups = [ev]
        groups.append(ev[ev["tech_group"].isin(RENEW)].assign(tech_group="RENEW_ALL"))
        groups.append(ev[ev["tech_group"].isin(STORAGE)].assign(tech_group="STORAGE_ALL"))
        groups.append(ev[ev["tech_group"].isin(WIND)].assign(tech_group="WIND_ALL"))
        ev = pd.concat(groups, ignore_index=True)
        regional = [ev.assign(region="GLOBAL"),
                    ev.dropna(subset=["region_code"]).assign(region=lambda x: x["region_code"]),
                    ev.dropna(subset=["subregion_code"]).assign(region=lambda x: x["subregion_code"]),
                    ev[ev["country_iso3"].isin(focus)].assign(region=lambda x: x["country_iso3"]),
                    # Great Britain (the GB market): the UK without Northern Ireland
                    ev[(ev["country_iso3"] == "GBR") & (ev["uk_nation"].fillna("") != "NIR")].assign(region="GB")]
        ev = pd.concat(regional, ignore_index=True)
        if prefix in ("OIL", "GAS"):
            ev["code"] = "RES." + ev["metric"].str.replace("RES", "") + "." + prefix + "." + ev["region"]
        else:
            ev["code"] = prefix + "." + ev["metric"] + "." + ev["tech_group"] + "." + ev["region"]
        ev["code"] = ev["code"].str.upper().str.replace(":", "_", regex=False)
        daily = ev.groupby(["code", "date"])["delta"].sum().reset_index().sort_values(["code", "date"])
        daily["value"] = daily.groupby("code")["delta"].cumsum().round(6)
        # register series definitions
        meta = ev.drop_duplicates("code").set_index("code")
        for code, r in meta.iterrows():
            if prefix in ("OIL", "GAS"):
                name = f"{'Oil' if prefix == 'OIL' else 'Gas'} {METRIC_NAMES[r['metric']]} — {r['region']}"
                cat = "reserves"
            else:
                what = "storage energy" if prefix == "CAPE" else "capacity"
                name = f"{r['tech_group'].replace('_', ' ').title()} {what} {METRIC_NAMES[r['metric']]} — {r['region']}"
                cat = "capacity"
            registry.define_series(
                code, name, cat, unit, "DERIVED", region_code=str(r["region"])[:48],
                agg_method="last", fill_method="ffill",
                tags=f"metric:{r['metric'].lower()},tech:{r['tech_group'].lower()},stream:{prefix.lower()}",
                description=f"Step series from project milestones. Sources used: "
                            f"{src_choice.get(r['tech_group'], 'mixed')}. Undated operating assets placed at "
                            f"{cfg.baseline_date}; year-only dates placed at 1 July.")
        out_frames.append(daily[["code", "date", "value"]])
    if not out_frames:
        return 0
    allpts = pd.concat(out_frames, ignore_index=True).rename(columns={"code": "series_code", "date": "obs_date"})
    n = lake.write_daily(allpts, replace_series=True)
    log.info("rollup: %d change-points across %d series", n, allpts["series_code"].nunique())
    return n
