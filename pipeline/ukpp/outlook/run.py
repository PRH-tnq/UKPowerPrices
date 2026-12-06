"""`ukpp outlook`: import new third-party editions and the PESTEL workbook, compare all models, write the synthesis.

Writes data/lake/outlook/{models,values,synthesis,pestel_factor,pestel_effect}.parquet and meta.json, and flags
them for `ukpp sync`. Every value is converted to real GBP of the year of the latest UKPP forecast
(`ref_year`) with ONS CPI (basis.py). UKPP's own forecast is read, never changed.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..runlog import log
from . import pestel as PE
from . import synthesis as SY
from . import third_party as TP
from .basis import Deflator

TARGET = "UK.POWER.MID.BASE"


def _latest_forecast(cfg) -> tuple[Path | None, dict]:
    best, meta = None, {}
    for p in (cfg.reports_dir / "forecast").glob("*/run.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if m.get("status") == "ok" and (best is None or m.get("started_at", "") > meta.get("started_at", "")):
            best, meta = p.parent, m
    return best, meta


def _annual_from_daily(s: pd.Series) -> pd.Series:
    return s.groupby(s.index.year).mean()


def third_party_dir(cfg) -> Path | None:
    """The folder for forecasters' and market files: data/inbox/third_party unless `outlook.third_party_dir` names
    another (absolute, or relative to the pipeline folder). Every source for the model lives under data/."""
    from ..config import PIPELINE_DIR
    raw = str(cfg.get("outlook", "third_party_dir", default="") or "").strip()
    p = Path(raw) if raw else Path(cfg.inbox_dir) / "third_party"
    if not p.is_absolute():
        p = (PIPELINE_DIR / p).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def run(cfg, lake, force: bool = False) -> dict:
    oc = lambda k, d=None: cfg.get("outlook", k, default=d)
    threshold = float(oc("divergence_threshold", 0.20))
    defl = Deflator.from_lake(lake, float(oc("future_inflation", 0.02)))
    out_dir = Path(lake.root) / "outlook"
    out_dir.mkdir(parents=True, exist_ok=True)
    msgs = []
    if not defl.has_data:
        msgs.append("no ONS CPI in the lake yet (run `ukpp fetch --only ons_cpi`): assuming 2% inflation a year")

    # ---- UKPP's latest forecast and actual prices
    fdir, fmeta = _latest_forecast(cfg)
    if fdir is None:
        raise SystemExit("No forecast yet: run `ukpp forecast` first.")
    params = json.loads(fmeta.get("params_json") or "{}")
    as_of = pd.Timestamp(params.get("as_of") or fmeta["started_at"][:10])
    ref_year = int(as_of.year)
    fp = pd.read_parquet(fdir / "forecast_point.parquet")
    fp["target_date"] = pd.to_datetime(fp["target_date"])
    act = lake.read_daily([TARGET])
    act = pd.Series(act["value"].values, index=pd.to_datetime(act["obs_date"])).sort_index()
    act = act[act.index <= as_of]

    models, values = [], []

    def add_model(code, name, kind, provider=None, vintage=None, basis=f"real:{ref_year}", in_syn=True,
                  source_file=None, notes=None, latest=True):
        models.append({"code": code, "name": name, "kind": kind, "provider": provider, "vintage": vintage,
                       "basis": basis, "in_synthesis": int(in_syn), "latest": int(latest),
                       "source_file": (Path(source_file).name if source_file else None), "notes": notes})

    def add_values(code, scenario, periods, raw, basis, gran):
        periods = list(pd.to_datetime(pd.Series(list(periods))).dt.date)
        real = defl.to_real(list(raw), periods, basis, ref_year) if basis != f"real:{ref_year}" else pd.Series(list(raw), dtype=float)
        values.append(pd.DataFrame({"model_code": code, "scenario": scenario, "period_start": periods, "granularity": gran,
                                    "value_raw": np.round(list(raw), 4), "value_real": np.round(real.values, 4)}))

    # actual outturn, annual, in ref-year money (nominal by month -> real)
    if len(act):
        mon = act.groupby(act.index.to_period("M")).mean()
        real_m = defl.to_real(mon.values, mon.index.to_timestamp(), "nominal", ref_year)
        ann = pd.Series(real_m.values, index=mon.index.year).groupby(level=0).mean()
        ann = ann[ann.index >= 2016]
        add_model("ACTUAL", "Actual (day-ahead baseload)", "actual", basis="nominal", in_syn=False,
                  notes=f"to {as_of.date()}; the latest year is the average to date")
        values.append(pd.DataFrame({"model_code": "ACTUAL", "scenario": "central",
                                    "period_start": [pd.Timestamp(y, 1, 1).date() for y in ann.index], "granularity": "A",
                                    "value_raw": np.nan, "value_real": ann.round(4).values}))

    # UKPP: daily p50/p10/p90 -> annual; the current year blends actual-to-date with the forecast
    cen = fp[fp["scenario"] == "central"].set_index("target_date").sort_index()
    for sc, col in (("central", "p50"), ("low", "p10"), ("high", "p90")):
        s = cen[col]
        if sc == "central" and len(act):
            s = pd.concat([act[act.index.year == ref_year], s])
        a = _annual_from_daily(s)
        n = s.groupby(s.index.year).size()
        a = a[n >= 300]                                         # whole years only
        add_values("UKPP", sc, [pd.Timestamp(y, 1, 1) for y in a.index], a.values, f"real:{ref_year}", "A")
        m = s.groupby(s.index.to_period("M")).mean()
        add_values("UKPP", sc, m.index.to_timestamp(), m.values, f"real:{ref_year}", "M")
    add_model("UKPP", "UKPP central (this system)", "own",
              notes=f"forecast of {fmeta['started_at'][:10]} from prices to {as_of.date()}; low/high = average 10%/90% band")
    s_c = pd.concat([act[act.index.year == ref_year], cen["p50"]])
    ukpp_ann = _annual_from_daily(s_c)[s_c.groupby(s_c.index.year).size() >= 300]   # whole years only
    # UKPP without the live PESTEL adjustment (forecast scenario model_only), for comparison
    mo = fp[fp["scenario"] == "model_only"].set_index("target_date").sort_index()["p50"]
    if len(mo) and params.get("pestel", {}).get("included"):
        s = pd.concat([act[act.index.year == ref_year], mo])
        a = _annual_from_daily(s)
        a = a[s.groupby(s.index.year).size() >= 300]
        add_values("UKPP_MODEL", "central", [pd.Timestamp(y, 1, 1) for y in a.index], a.values, f"real:{ref_year}", "A")
        add_model("UKPP_MODEL", "UKPP model only (before PESTEL)", "own_overlay", in_syn=False,
                  notes="UKPP's quantitative model without the live PESTEL adjustment (PESTEL page)")

    # ---- PESTEL
    wb_path = oc("pestel_workbook")
    pestel_info = {}
    if wb_path and Path(wb_path).exists():
        try:
            wbk = PE.read_workbook(wb_path)
            override = oc("pestel_captured")
            if override is not None:                            # config list of factor-name fragments
                frag = [str(x).lower() for x in override]
                wbk["factors"]["captured_by"] = wbk["factors"]["factor"].map(
                    lambda n: "set in config" if any(f in n.lower() for f in frag) else None)
            chk = PE.check(wbk)
            yrs = sorted(wbk["factors"]["year"].unique())
            pm = PE.model_as_built(wbk, years=yrs)
            shift = 0.0
            if oc("pestel_rebase", True) and len(act):
                a25 = act[act.index.year == 2025]
                if len(a25) >= 300:
                    shift = float(a25.mean()) - wbk["baseline"]
            vin = datetime.fromtimestamp(Path(wb_path).stat().st_mtime).date()
            add_model("PESTEL", "PESTEL model (Phil, 2025)", "pestel", provider="Own PESTEL workbook", vintage=vin,
                      basis=PE.BASIS, source_file=wb_path,
                      notes=(f"Model 1 and Model 2 averaged, as the workbook's Combined Models sheet; shifted "
                             f"{shift:+.1f} from the GBP {wbk['baseline']:.0f} 2025 baseline to the actual 2025 average"
                             if shift else "Model 1 and Model 2 averaged, as the workbook's Combined Models sheet"))
            for sc in ("central", "low", "high"):
                add_values("PESTEL", sc, [pd.Timestamp(y, 1, 1) for y in pm.index], (pm[sc] + shift).values, PE.BASIS, "A")
            ov_years = [y for y in ukpp_ann.index if y >= ref_year]
            ov = PE.overlay(wbk, ov_years)          # the 2025 workbook's overlay, kept for reference in meta only
            f25 = float(defl.to_real([1.0], [pd.Timestamp(2025, 1, 1)], PE.BASIS, ref_year).iloc[0])
            fac = wbk["factors"].copy()
            fac.to_parquet(out_dir / "pestel_factor.parquet", index=False)
            eff = PE.category_effects(wbk)
            eff["effect"] = eff["effect"] * f25
            eff = eff.merge(wbk["attr"], on=["year", "category"], how="left")
            eff.to_parquet(out_dir / "pestel_effect.parquet", index=False)
            bad = chk[chk.abs() > 0.05]
            pestel_info = {"file": Path(wb_path).name, "baseline": wbk["baseline"], "rebase_shift": round(shift, 2),
                           "check_max_gap": float(chk.abs().max()) if len(chk) else None,
                           "check_years_differ": {int(k): float(v) for k, v in bad.items()},
                           "captured": sorted(fac.loc[fac["captured_by"].notna(), "factor"].unique().tolist()),
                           "overlay_2030": round(float(ov["likely"].get(2030, np.nan) * f25), 2) if 2030 in ov.index else None}
            if len(bad):
                msgs.append("PESTEL: recomputed Model 2 differs from the workbook's cached figure in "
                            + ", ".join(f"{k} ({v:+.2f})" for k, v in bad.items())
                            + " - the workbook's 2031 Economic cell (=-V111) drops that year's Economic factors")
        except Exception as e:
            msgs.append(f"PESTEL workbook could not be read: {type(e).__name__}: {e}")
            log.exception("outlook: PESTEL")
    elif wb_path:
        msgs.append(f"PESTEL workbook not found: {wb_path}")

    # ---- third-party forecasts
    store = TP.Store(lake.root)
    st = lake.state()
    tp_dir = third_party_dir(cfg)
    if tp_dir:
        _, seen, m = TP.import_dir(tp_dir, store, st.get("outlook_files", {}), force=force)
        msgs += m
        st = lake.state()
        st["outlook_files"] = seen
        lake.save_state(st)
    tp = store.read()
    # gas forward curves (provider named NBP / gas) feed the forecast's gas path (forecast/anchors.py), not this page
    tp = tp[~tp["provider"].astype(str).str.contains("nbp|gas|carbon", case=False, regex=True)] if len(tp) else tp
    if len(tp):
        latest_v = tp.groupby("provider")["vintage"].max()
        for (prov, vin), part in tp.groupby(["provider", "vintage"]):
            code = f"{''.join(w[0] for w in prov.split()).upper()}_{vin:%Y%m}"[:48]
            is_latest = vin == latest_v[prov]
            add_model(code, f"{prov} ({vin:%b %Y})", "market" if "forward" in prov.lower() else "consultant",
                      provider=prov, vintage=vin, basis=part["basis"].iloc[0], in_syn=bool(is_latest),
                      source_file=part["source_file"].iloc[0], latest=is_latest)
            for (sc, g), q in part.groupby(["scenario", "granularity"]):
                add_values(code, sc, q["period_start"], q["value"], q["basis"].iloc[0], g)
            # annual from monthly where the provider gives no annual figures (forwards): whole years only
            if not (part["granularity"] == "A").any():
                for sc, q in part[part["granularity"] == "M"].groupby("scenario"):
                    q = q.assign(y=pd.to_datetime(q["period_start"]).dt.year)
                    real = defl.to_real(q["value"].values, q["period_start"], q["basis"].iloc[0], ref_year)
                    q = q.assign(real=real.values)
                    g = q.groupby("y").agg(raw=("value", "mean"), real=("real", "mean"), n=("value", "size"))
                    g = g[g["n"] == 12]
                    values.append(pd.DataFrame({"model_code": code, "scenario": sc,
                                                "period_start": [pd.Timestamp(y, 1, 1).date() for y in g.index],
                                                "granularity": "A", "value_raw": g["raw"].round(4).values,
                                                "value_real": g["real"].round(4).values}))

    mdf = pd.DataFrame(models)
    vdf = pd.concat(values, ignore_index=True)
    vdf = vdf.drop_duplicates(["model_code", "scenario", "period_start", "granularity"], keep="last")

    # ---- synthesis: annual centrals of the included models, years from ref_year to UKPP's last whole year
    ann = vdf[(vdf["granularity"] == "A") & (vdf["scenario"].isin(["central", "forward"]))]
    central = ann.assign(year=pd.to_datetime(ann["period_start"]).dt.year).pivot_table(
        index="year", columns="model_code", values="value_real")
    # the current year counts only while most of it is still forecast (before July); after that it is mostly
    # actual prices and is shown as 'actual to date' instead
    first = ref_year if as_of.month < 7 else ref_year + 1
    years = [y for y in central.index if first <= y <= int(ukpp_ann.index.max())]
    central = central.reindex(years)
    include = mdf.loc[mdf["in_synthesis"] == 1, "code"].tolist()
    excl = [str(x) for x in (oc("exclude_from_synthesis") or [])] + ["UKPP_MODEL"]
    include = [c for c in include if c not in excl and not any(c.startswith(e) for e in excl)]
    # age weighting: an edition's weight halves every `age_half_life_months`; editions older than
    # `max_age_months` leave the average (they stay on the page). UKPP and live models have no vintage: weight 1.
    half = float(oc("age_half_life_months", 6))
    max_age = float(oc("max_age_months", 12))
    ages = {r.code: (as_of - pd.Timestamp(r.vintage)).days / 30.44 for r in mdf.itertuples()
            if r.code in include and pd.notna(r.vintage)}
    too_old = [c for c, a in ages.items() if a > max_age]
    include = [c for c in include if c not in too_old]
    user_w = oc("weights") or {}
    weights = {c: float(user_w.get(c, 1.0)) * (0.5 ** (ages[c] / half) if c in ages else 1.0) for c in include}
    mdf["synthesis_weight"] = mdf["code"].map(weights).fillna(0.0).round(4)
    mdf.loc[mdf["code"].isin(too_old), "in_synthesis"] = 0
    for c, w in weights.items():
        if c in ages:
            i = mdf.index[mdf["code"] == c]
            mdf.loc[i, "notes"] = (mdf.loc[i, "notes"].fillna("") + f" Weight in the synthesis {w:.2f} ({ages[c]:.0f} months old).").str.strip()
    mdf["age_months"] = mdf["code"].map(lambda c: round(ages[c], 1) if c in ages else None)
    syn = SY.synthesise(central, include, threshold, weights)
    a = vdf[vdf["model_code"] == "ACTUAL"].assign(year=lambda x: pd.to_datetime(x["period_start"]).dt.year)
    syn["actual_to_date"] = a.set_index("year")["value_real"].reindex(syn.index)
    stat = SY.status(syn, threshold)
    if too_old:
        names = mdf.set_index("code").loc[too_old, "name"].tolist()
        stat += (f" Left out of the average as more than {max_age:.0f} months old: {', '.join(names)}"
                 " - load newer editions to restore them.")
    stale_m = int(oc("stale_months", 6))
    stale = mdf[(mdf["in_synthesis"] == 1) & mdf["vintage"].notna()].copy()
    if len(stale):
        age = (as_of - pd.to_datetime(stale["vintage"])).dt.days / 30.44
        stale = stale[age > stale_m]
        mdf["stale"] = mdf["code"].isin(stale["code"]).astype(int)
        if len(stale):
            stat += (f" Note: {', '.join(stale['name'])} {'is' if len(stale) == 1 else 'are'} more than {stale_m} months "
                     f"old, so {'its' if len(stale) == 1 else 'their'} near-term years predate recent price moves.")
    else:
        mdf["stale"] = 0
    syn = syn.reset_index()

    mdf.to_parquet(out_dir / "models.parquet", index=False)
    vdf.to_parquet(out_dir / "values.parquet", index=False)
    syn.to_parquet(out_dir / "synthesis.parquet", index=False)
    meta = {"generated_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), "ref_year": ref_year,
            "as_of": str(as_of.date()), "forecast_run": fmeta.get("id"), "threshold": threshold,
            "future_inflation": defl.g, "cpi_to": str(defl.monthly.index.max()) if defl.has_data else None,
            "included": include, "weights": weights, "age_half_life_months": half, "max_age_months": max_age,
            "status": stat, "pestel": pestel_info, "messages": msgs}
    from .. import reminders
    try:
        meta["reminders"] = reminders.collect(cfg, lake, synthesis_included=include)
        for r in meta["reminders"]:
            log.info("reminder: %s - %s", r["title"], r["message"])
    except Exception as e:                       # reminders must never stop the outlook
        log.warning("reminders: %s", e)
        meta["reminders"] = []
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=1, default=str), encoding="utf-8")
    st = lake.state()
    st["outlook_pending"] = True
    lake.save_state(st)
    for m in msgs:
        log.info("outlook: %s", m)
    log.info("outlook: %s", stat)
    return {"meta": meta, "synthesis": syn, "models": mdf, "central": central}
