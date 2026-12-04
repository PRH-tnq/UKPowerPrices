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
    stale = {c: int((t0 - last[c]).days) for c in last.index if (t0 - last[c]).days > max_age_days}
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

    # ---- short-term
    oos, _ = S.walk_forward(panel)
    sk_short = S.skill_table(oos)
    now = S.forecast_now(panel, oos)
    hs = now["h"].values
    short_q = {q: np.interp(np.minimum(h, hs.max()), hs, now[q].values) for q in ("p10", "p50", "p90")}

    # ---- long-term
    mdf = F.monthly_inputs(lake, real_year=t0.year)     # real GBP of the forecast year, like the output
    model = F.fit(mdf)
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
    scenarios = dict(F.SCENARIOS)
    scenarios["model_only"] = dict(F.SCENARIOS["central"], pestel=False)
    points, drivers, cap_notes = [], [], {}
    for name, sc in scenarios.items():
        caps, notes = PB.capacity_paths(lake, months, sc["build"])
        cap_notes[name] = notes
        lc = F.lowcarbon_path(mdf, caps, months, g)
        sims, gas = F.simulate(model, months, lc, gas_anchor=sc["gas_anchor"])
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
                                     "nuclear_gw": caps["nuclear"].values / 1000}))
        month_of = days.to_period("M").to_timestamp()
        fac = wk.reindex(days.dayofweek).values
        long_q = {q: mq[q].reindex(month_of).values * fac for q in mq}
        # PESTEL on the long-term part: shift the centre, widen the band in quadrature
        a, u, d = (x.reindex(month_of).values for x in (adj, up, dn))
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
    sk = pd.concat([sk_short.reset_index().rename(columns={"h": "horizon_days"}).assign(model="short"),
                    bt.reset_index().rename(columns={"h": "horizon_days"}).assign(
                        model="long", horizon_days=lambda x: (x["horizon_days"] * 30.4).round().astype(int))
                    if len(bt) else pd.DataFrame()], ignore_index=True).assign(run_id=rid)
    sk[["run_id", "model", "horizon_days", "n", "mae", "mae_naive", "skill", "coverage80"]].round(4).to_parquet(
        out_dir / "forecast_skill.parquet", index=False)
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
    summary = (f"GB baseload forecast from {t0.date()} (last price {y.iloc[-1]:.0f} GBP/MWh). Central p50 (10-90%): "
               f"+7d {at(7)}, +30d {at(30)}, +1y {at(365)}. Annual central averages: "
               + ", ".join(f"{k} {v:.0f}" for k, v in yearly.head(6).items())
               + f". Short-term skill vs no-change: 7d {s7:+.0%}, 30d {s30:+.0%}. Long model R2 {model['r2']:.2f} on "
               f"{model['n']} months; gas long-run level {model['gas_long_run']:.0f} GBP/MWh(th), real {t0.year} money.")
    if health["missing"] or health["stale_days"]:
        parts = []
        if health["stale_days"]:
            parts.append("stale: " + ", ".join(f"{c} ({n} days)" for c, n in list(health["stale_days"].items())[:8]))
        if health["missing"]:
            parts.append("no data: " + ", ".join(health["missing"]))
        summary += " Short-term inputs " + "; ".join(parts) + " - the model uses their average instead."
    params = {"method": "hybrid v1.1: direct ridge 1-90d + monthly fundamentals (real terms) with simulated gas and capacity pipeline",
              "blend_days": BLEND, "demand_growth": g, "end": str(end.date()), "as_of": str(t0.date()),
              "horizon_years": years, "money": f"real:{t0.year}", "data_health": health,
              "fundamentals": {k: (v.round(4).to_dict() if hasattr(v, "round") and hasattr(v, "to_dict") else v)
                               for k, v in model.items() if k in ("params", "r2", "n", "phi_e", "sd_e", "phi_g", "sd_g",
                                                                  "gas_long_run", "last_gas", "sample")},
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
