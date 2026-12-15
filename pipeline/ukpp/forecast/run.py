"""Hybrid GB power price forecast: short-term direct models blended into the long-horizon fundamentals model.

    days 1-45     short-term model (short.py)
    days 45-90    linear blend from short-term to fundamentals
    after day 90  fundamentals (fundamentals.py), daily values = monthly value x weekday pattern

Writes reports/forecast/<run>/ (forecast_point, forecast_skill, forecast_driver parquet + run.json and a CSV
per scenario) and queues it for `ukpp sync`. The forecast always looks `horizon_years` (10) ahead of the last price,
so the horizon moves forward with each run; `--to` can extend it further.
"""
from __future__ import annotations

import json
import uuid
import warnings
from datetime import date, datetime

import numpy as np
import pandas as pd

from ..ids import series_id
from ..runlog import log
from . import fundamentals as F
from . import pipeline_build as PB
from . import short as S

BLEND = (45, 90)
HORIZON_YEARS = 10


def _clean(o):
    """JSON-safe copy: NaN/inf become null (PHP's json_decode rejects NaN)."""
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (float, np.floating)):
        return float(o) if np.isfinite(o) else None
    if isinstance(o, np.integer):
        return int(o)
    return o


def _blend_weight(h: np.ndarray) -> np.ndarray:
    a, b = BLEND
    return np.clip((b - h) / (b - a), 0, 1)


def _weekday_factor(panel: pd.DataFrame) -> pd.Series:
    y = panel[S.TARGET].dropna()
    y = y[y.index >= y.index.max() - pd.DateOffset(years=3)]
    ratio = y / y.rolling(31, center=True, min_periods=20).mean()
    f = ratio.groupby(ratio.index.dayofweek).mean()
    return f / f.mean()


def data_health(lake, t0: pd.Timestamp, max_age_days: int = 7) -> dict:
    """Short-term drivers that are missing from the lake or older than `max_age_days` at the forecast date.

    The models fill a stale driver with its average, so a feed that stops does not break the forecast - it quietly
    removes that driver's information. This makes the loss visible (run summary, portal, report)."""
    codes = [c for c in S.DRIVERS if not c.startswith("NEWS.")]
    d = lake.read_daily(codes=codes)
    last = pd.to_datetime(d["obs_date"]).groupby(d["series_code"]).max() if len(d) else pd.Series(dtype="datetime64[ns]")
    missing = [c for c in codes if c not in last.index]
    from ..analysis.timing import availability_rule
    from .. import registry
    def allowed(c):                     # a source published in arrears is not stale until past its usual delay
        sd = registry.get(c)
        kind, delay = availability_rule(sd) if sd else ("day", 0)
        return max_age_days + (delay if kind == "day" else 0)
    stale = {c: int((t0 - last[c]).days) for c in last.index if (t0 - last[c]).days > allowed(c)}
    return {"missing": missing, "stale_days": dict(sorted(stale.items(), key=lambda x: -x[1])), "max_age_days": max_age_days}


def run(cfg, lake, end: date | None = None, demand_growth: float | None = None) -> tuple[str, pd.DataFrame]:
    from ..analysis.correlate import build_panel
    warnings.simplefilter("ignore")
    started = datetime.utcnow()
    years = int(cfg.get("forecast", "horizon_years", default=HORIZON_YEARS))
    g = float(demand_growth if demand_growth is not None else cfg.get("forecast", "demand_growth", default=0.01))

    panel, _ = build_panel(lake, start=cfg.uk_power_start, target=S.TARGET)
    y = panel[S.TARGET].dropna()
    t0 = y.index.max()
    # a forward look of `horizon_years` (10) from the last price; --to only extends it
    end = max(pd.Timestamp(end), t0 + pd.DateOffset(years=years)) if end else t0 + pd.DateOffset(years=years)
    days = pd.date_range(t0 + pd.Timedelta(days=1), end, freq="D")
    h = (days - t0).days.values

    health = data_health(lake, t0)

    # ---- short-term (with weather forecasts for the target day, up to 7 days ahead, when archived ones exist)
    from ..fetchers import openmeteo_fc as WF
    S.SHORT_MODEL = str(cfg.get("forecast", "short_model", default="boost7")).lower()
    if not cfg.get("forecast", "recency_weighting", default=True):
        S.RECENCY_HALFLIFE_DAYS = None
    wx_hist, wx_live, wx_info = S.weather_fc(panel, WF.read_leads(lake), WF.read_issued(lake))
    # Elexon system forecasts as issued: wind, demand and availability up to OFFICIAL_MAX_H days ahead, NESO's margin
    # forecast from MARGIN_MIN_H to MARGIN_MAX_H (short.official_columns)
    official = None
    if cfg.get("forecast", "official_forecasts", default=True):
        from ..fetchers import elexon_fc as EFC
        official = {}
        for hz in S.HORIZONS:                  # not `h`: that name holds the forecast's days ahead (above)
            if hz > max(S.OFFICIAL_MAX_H, S.MARGIN_MAX_H):
                continue
            v = EFC.features(lake, panel.index, hz)
            v = v[S.official_columns(hz, v.columns)]
            if len(v.columns):
                official[hz] = v
        official = official or None
    oos, _ = S.walk_forward(panel, wx=wx_hist, official=official)
    sk_short = S.skill_table(oos)
    now = S.forecast_now(panel, oos, wx=wx_hist, wx_live=wx_live, official=official)
    hs = now["h"].values
    short_q = {q: np.interp(np.minimum(h, hs.max()), hs, now[q].values) for q in ("p10", "p50", "p90")}

    # ---- long-term
    mdf = F.monthly_inputs(lake, real_year=t0.year)     # real GBP of the forecast year, like the output
    model = F.fit(mdf, str(cfg.get("forecast", "gas_history_from", default=F.GAS_HISTORY_FROM)),
                  int(cfg.get("forecast", "gas_level_years", default=F.GAS_LEVEL_YEARS)))
    bt = F.backtest(mdf)
    months = pd.date_range(t0.to_period("M").to_timestamp(), end.to_period("M").to_timestamp(), freq="MS")
    wk = _weekday_factor(panel)
    # PESTEL adjustment (ukpp pestel): annual GBP/MWh change from the model, and the extra band, by month
    pe_adj = pe_up = pe_dn = pd.Series(0.0, index=months)
    pe_meta = {}
    if cfg.get("forecast", "pestel", default=True):
        from ..pestel.engine import latest_totals
        tot, pe_meta = latest_totals(lake)
        if tot is not None and len(tot):
            mid = pd.to_datetime([f"{int(y)}-07-01" for y in tot["year"]])
            def monthly(col):
                s = pd.Series(tot[col].values, index=mid)
                return s.reindex(s.index.union(months)).interpolate(method="time").ffill().bfill().reindex(months)
            pe_adj, pe_up, pe_dn = monthly("adj"), monthly("band_up"), monthly("band_down")
    # demand: NESO FES pathway (median of pathways by default) instead of flat growth, when the table is in the lake
    from ..fetchers import fes
    dem_idx, dem_note = fes.demand_index(lake, months, str(cfg.get("forecast", "demand_pathway", default="median")))
    scenarios = dict(F.SCENARIOS)
    scenarios["model_only"] = dict(F.SCENARIOS["central"], pestel=False)

    def caps_lc(build):
        caps, notes = PB.capacity_paths(lake, months, build)
        small, small_note = PB.small_solar_path(lake, months, build)
        caps["solar"] = caps["solar"] + small.values
        notes["solar_small_scale"] = small_note
        return caps, notes, F.lowcarbon_path(mdf, caps, months, g, dem_idx)

    # market anchors: carbon path, and the gas forward curve (or the gas implied by power forwards)
    from . import anchors as A
    carbon, carbon_note = A.carbon_path(cfg, model, months, lake, t0, t0.year)
    central_caps = caps_lc(1.0)
    fwd, fwd_note = A.gas_forward(lake, cfg, model, months, central_caps[2], carbon, t0, t0.year)
    if fwd and fwd_note.get("kind") == "market":         # market vs model weight, learned from the LCCC record
        from . import market_blend as MB
        w_mkt, mb_note = MB.learn(cfg, lake, mdf, t0)
        fwd = MB.blend(fwd, w_mkt, model["mu_g"], t0,
                       int(cfg.get("forecast", "market_weight_full_months", default=MB.FULL_MONTHS)),
                       int(cfg.get("forecast", "market_weight_fade_months", default=MB.FADE_MONTHS)),
                       model["phi_g"])
        fwd_note = dict(fwd_note, market_weight=mb_note)

    # the hourly model (forecast/hourly.py) when the half-hourly history is in the lake and it tests no worse
    from . import hourly as H
    long_model, hm, prof, bt_h, hourly_note = "monthly", None, None, pd.DataFrame(), {}
    choice = str(cfg.get("forecast", "long_model", default="auto")).lower()
    if choice in ("auto", "hourly"):
        hh = H.dataset(lake, t0.year, mdf)
        if hh is None:
            hourly_note = {"used": False, "note": "no half-hourly history yet (run `ukpp backfill-hh` once)"}
        else:
            hm = H.fit(hh)
            # weather years: 1995 on from reanalysis on recent half-hourly shapes (forecast/weather_years.py), or the
            # last three actual years alone when `forecast.weather_years = false` or the weather series are missing
            wx_years, wy_note = None, {"source": "half-hourly history only (last 3 years)"}
            if cfg.get("forecast", "weather_years", default=True):
                from . import weather_years as WY
                wx_years = WY.daily_weather(lake)
                prof, wy_note = WY.build(hh, wx_years)
            else:
                prof = H.profiles(hh)
            bt_h = H.backtest(hh, mdf, wx=wx_years)
            better = (len(bt_h) and all(h_ in bt_h.index for h_ in (12, 24))
                      and bt_h.loc[[12, 24], "mae_hourly"].mean() <= bt_h.loc[[12, 24], "mae_monthly"].mean())
            long_model = "hourly" if (choice == "hourly" or better) else "monthly"
            # batteries installed in each weather year (their effect is already in that year's prices)
            bd = lake.read_daily(codes=["CAP.OPER.STORAGE_BATT.GB"])
            if bd.empty:                                    # before `ukpp rollup` has built the GB series
                bd = lake.read_daily(codes=["CAP.OPER.STORAGE_BATT.GBR"])
            bs = pd.Series(bd["value"].values, index=pd.to_datetime(bd["obs_date"])).sort_index() if len(bd) else pd.Series(dtype=float)
            bat_then = {y: float(bs[bs.index <= pd.Timestamp(y, 12, 31)].iloc[-1]) / 1000 if (bs.index <= pd.Timestamp(y, 12, 31)).any() else 0.0
                        for y in {k[0] for k in prof}}
            # DESNZ's own count where it exists (DUKES 5.16; REPD lags), on the same basis as the calibrated path
            bat_then.update({y: v / 1000 for y, v in PB.official_battery_by_year(lake).items() if y in bat_then})
            hourly_note = {"used": long_model == "hourly", "choice": choice, "weather_years": wy_note, "r2_halfhour": round(hm["r2_halfhour"], 3),
                           "r2_month": round(hm["r2_month"], 3), "n_halfhours": hm["n"], "sample": hm["sample"],
                           "carbon": hm["carbon"], "curve": H.curve(hm).to_dict("records"),
                           "band_scale": round(bt_h.attrs.get("band_scale", 1.0), 3) if len(bt_h) else None,
                           "backtest": bt_h.round(3).reset_index().to_dict("records") if len(bt_h) else []}
    points, drivers, cap_notes, built = [], [], {}, {1.0: central_caps}
    for name, sc in scenarios.items():
        if sc["build"] not in built:
            built[sc["build"]] = caps_lc(sc["build"])
        caps, notes, lc = built[sc["build"]]
        cap_notes[name] = notes
        # gas path: the forecasters' own Low / High cases when they set the anchor, else the scenario multiplier
        g_fwd, g_mult = (fwd or {}).get("central"), sc["gas_anchor"]
        if fwd and sc["gas_anchor"] != 1.0:
            alt = fwd.get("low" if sc["gas_anchor"] < 1 else "high")
            if alt is not None:
                g_fwd, g_mult = alt, 1.0
        sims, gas = F.simulate(model, months, lc, gas_anchor=g_mult, forward=g_fwd, carbon_path=carbon)
        if long_model == "monthly" and len(bt):        # calibrated bands, as for the hourly model
            sims = H.widen(sims, bt.attrs.get("band_scale", 1.0))
        surplus = pd.Series(np.nan, index=months)
        served = lc.clip(upper=1.0)                      # monthly model: output / demand (ceiling applied)
        if long_model == "hourly":
            terms = H.month_terms(hm, prof, months, caps, dem_idx,
                                  (caps["storage"] / 1000) if "storage" in caps else None, bat_then)
            cpath = (carbon.reindex(months).values if (carbon is not None and hm["carbon"]) else 0.0)
            sims = H.widen(H.simulate(hm, terms, months, gas + cpath), bt_h.attrs.get("band_scale", 1.0))
            surplus = H.surplus_share(terms)
            served = H.served_share(terms)
        mq = {q: pd.Series(np.percentile(sims, p, axis=0), index=months) for q, p in (("p10", 10), ("p50", 50), ("p90", 90))}
        use_pe = sc.get("pestel", True) and bool(pe_meta)
        adj = (pe_adj.clip(-0.35 * mq["p50"], 0.35 * mq["p50"]) if use_pe else pe_adj * 0)
        up, dn = (pe_up, pe_dn) if use_pe else (pe_up * 0, pe_dn * 0)
        drivers.append(pd.DataFrame({"scenario": name, "month": months.date,
                                     "pestel_adj": adj.values, "pestel_up": up.values, "pestel_down": dn.values,
                                     "price_p10": mq["p10"].values, "price_p50": mq["p50"].values, "price_p90": mq["p90"].values,
                                     "gas_p10": np.percentile(gas, 10, axis=0), "gas_p50": np.percentile(gas, 50, axis=0),
                                     "gas_p90": np.percentile(gas, 90, axis=0), "lowcarbon": lc.values,
                                     "wind_gw": caps["wind"].values / 1000, "solar_gw": caps["solar"].values / 1000,
                                     "nuclear_gw": caps["nuclear"].values / 1000,
                                     "storage_gw": (caps["storage"].values / 1000) if "storage" in caps else np.nan,
                                     "surplus_share": surplus.reindex(months).values,
                                     "lowcarbon_served": served.reindex(months).values}))
        fac = wk.reindex(days.dayofweek).values
        # monthly levels joined smoothly from mid-month to mid-month (not in steps at each month start)
        def daily(m: pd.Series) -> np.ndarray:
            mid = pd.Series(m.values, index=m.index + pd.Timedelta(days=14))
            return mid.reindex(mid.index.union(days)).interpolate(method="time").ffill().bfill().reindex(days).values
        long_q = {q: daily(mq[q]) * fac for q in mq}
        # PESTEL on the long-term part: shift the centre, widen the band in quadrature
        a, u, d = (daily(x) for x in (adj, up, dn))
        c50 = long_q["p50"] + a
        long_q = {"p50": c50, "p90": c50 + np.sqrt((long_q["p90"] - long_q["p50"]) ** 2 + u ** 2),
                  "p10": c50 - np.sqrt((long_q["p50"] - long_q["p10"]) ** 2 + d ** 2)}
        w = _blend_weight(h)
        pt = pd.DataFrame({"scenario": name, "target_date": days.date, "horizon_days": h, "w_short": w.round(3)})
        for q in ("p10", "p50", "p90"):
            pt[q] = w * short_q[q] + (1 - w) * long_q[q]
        # keep the band ordered after blending
        pt["p10"], pt["p90"] = np.minimum(pt["p10"], pt["p50"]), np.maximum(pt["p90"], pt["p50"])
        points.append(pt)

    uid = str(uuid.uuid4())
    rid = series_id(uid)
    out_dir = cfg.reports_dir / "forecast" / uid
    out_dir.mkdir(parents=True, exist_ok=True)
    fp = pd.concat(points, ignore_index=True).assign(run_id=rid)
    for q in ("p10", "p50", "p90"):
        fp[q] = fp[q].round(2)
    fp[["run_id", "scenario", "target_date", "horizon_days", "p10", "p50", "p90", "w_short"]].to_parquet(
        out_dir / "forecast_point.parquet", index=False)
    # long-term rows: the model in use is "long"; the other one is kept for comparison ("long_monthly" / "long_hourly")
    long_rows = []
    if len(bt):
        long_rows.append(bt.reset_index().rename(columns={"h": "horizon_days"}).assign(
            model="long" if long_model == "monthly" else "long_monthly"))
    if len(bt_h):
        b2 = bt_h.reset_index().drop(columns=["coverage80_hourly"]).rename(
            columns={"h": "horizon_days", "mae_hourly": "mae", "coverage80_calibrated": "coverage80"})
        b2["skill"] = 1 - b2["mae"] / b2["mae_naive"]
        long_rows.append(b2[["horizon_days", "n", "mae", "mae_naive", "skill", "coverage80"]].assign(
            model="long" if long_model == "hourly" else "long_hourly"))
    for r_ in long_rows:
        r_["horizon_days"] = (r_["horizon_days"] * 30.4).round().astype(int)
    sk = pd.concat([sk_short.reset_index().rename(columns={"h": "horizon_days"}).assign(model="short")] + long_rows,
                   ignore_index=True).assign(run_id=rid)
    sk[["run_id", "model", "horizon_days", "n", "mae", "mae_naive", "skill", "coverage80"]].round(4).to_parquet(
        out_dir / "forecast_skill.parquet", index=False)
    # past predictions (forecast/hindcast.py): the out-of-sample tests' forecasts beside what happened
    from . import hindcast as HC
    hc = HC.build(oos, bt_h if long_model == "hourly" else bt, t0, rid)
    hc.to_parquet(out_dir / "forecast_hindcast.parquet", index=False)
    dr = pd.concat(drivers, ignore_index=True).assign(run_id=rid).round(4)
    dr.to_parquet(out_dir / "forecast_driver.parquet", index=False)
    for name in scenarios:
        fp[fp["scenario"] == name].drop(columns=["run_id"]).to_csv(out_dir / f"forecast_{name}.csv", index=False)

    c = fp[fp["scenario"] == "central"].set_index("target_date")
    def at(days_ahead):
        d = (t0 + pd.Timedelta(days=days_ahead)).date()
        r = c.loc[d] if d in c.index else None
        return f"{r['p50']:.0f} ({r['p10']:.0f}-{r['p90']:.0f})" if r is not None else "-"
    s7, s30 = sk_short.loc[7, "skill"] if 7 in sk_short.index else np.nan, sk_short.loc[30, "skill"] if 30 in sk_short.index else np.nan
    yearly = dr[dr["scenario"] == "central"].assign(y=lambda x: pd.to_datetime(x["month"]).dt.year).groupby("y")["price_p50"].mean()
    summary = (f"GB baseload forecast from {t0:%d-%m-%Y} (last price {y.iloc[-1]:.0f} GBP/MWh). Central p50 (10-90%): "
               f"+7d {at(7)}, +30d {at(30)}, +1y {at(365)}. Annual central averages: "
               + ", ".join(f"{k} {v:.0f}" for k, v in yearly.head(6).items())
               + f". Short-term skill vs no-change: 7d {s7:+.0%}, 30d {s30:+.0%}. Long model R2 {model['r2']:.2f} on "
               f"{model['n']} months; gas long-run level {model['gas_long_run']:.0f} GBP/MWh(th), real {t0.year} money. "
               f"Long-term model: {long_model}" + (f" (half-hourly fit R2 {hm['r2_halfhour']:.2f})" if long_model == "hourly" else "")
               + f"; gas path: {fwd_note.get('source')}.")
    if health["missing"] or health["stale_days"]:
        parts = []
        if health["stale_days"]:
            parts.append("stale: " + ", ".join(f"{c} ({n} days)" for c, n in list(health["stale_days"].items())[:8]))
        if health["missing"]:
            parts.append("no data: " + ", ".join(health["missing"]))
        summary += " Short-term inputs " + "; ".join(parts) + " - the model uses their average instead."
    params = {"method": ("hybrid v2: direct ridge 1-90d (weather forecasts) + " + ("hourly residual-demand model" if long_model == "hourly" else "monthly fundamentals")
                         + " (real terms) with market-anchored gas, carbon, capacity pipeline and FES demand"),
              "blend_days": BLEND, "demand_growth": g, "end": str(end.date()), "as_of": str(t0.date()),
              "horizon_years": years, "money": f"real:{t0.year}", "data_health": health, "weather_forecast": wx_info,
              "gas_anchor": fwd_note, "carbon": carbon_note, "long_model": long_model, "hourly": hourly_note,
              "demand": {"source": dem_note, "index_end": None if dem_idx is None else round(float(dem_idx.iloc[-1]), 3)},
              "fundamentals": {k: (v.round(4).to_dict() if hasattr(v, "round") and hasattr(v, "to_dict") else v)
                               for k, v in model.items() if k in ("params", "r2", "n", "phi_e", "sd_e", "phi_g", "sd_g",
                                                                  "gas_long_run", "last_gas", "sample", "gas_history",
                                                                  "gas_level_years", "carbon", "last_carbon_th")},
              "lowcarbon_ceiling": F.lowcarbon_cap(mdf), "scenarios": F.SCENARIOS,
              # per-calendar-month output per MW (wind/solar/nuclear, capacity in MW) and demand, plus the month the
              # demand growth counts from: lets the portal explain each month's bump
              "lc_profiles": {k: [None if pd.isna(x) else round(float(x), 6) for x in v.values]
                              for k, v in F.lowcarbon_profiles(mdf).items()},
              "lc_profiles_start": str(months[0].date()),
              "capacity_assumptions": cap_notes.get("central", {}),
              "pestel": {"included": bool(pe_meta), "run_uid": pe_meta.get("run_uid"), "summary": pe_meta.get("summary"),
                         "as_of": pe_meta.get("as_of"), "cap_share": 0.35,
                         "note": "added to the long-term model from day 45 (fully from day 90); model_only = without it"}}
    meta = {"id": rid, "run_uid": uid, "kind": "forecast", "target_series_id": series_id(S.TARGET),
            "params_json": json.dumps(_clean(params), default=str, allow_nan=False),
            "started_at": started.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), "status": "ok", "summary": summary[:4000]}
    (out_dir / "run.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    st = lake.state()
    st.setdefault("pending_analysis", []).append(str(out_dir))
    lake.save_state(st)
    log.info("forecast: %s", summary)
    return str(out_dir), fp
