"""Forecast ledger: every stored forecast scored against what actually happened.

The out-of-sample tests (short.py walk-forward, fundamentals.backtest) re-create forecasts with today's code. The
ledger instead scores the forecasts the system actually published, as they were, so it also measures what the
tests cannot: the PESTEL adjustment (central vs model_only), the blend and every later change to the method.

For each forecast run (the last run of each as-of day), each scenario in SCENARIOS and each horizon bucket:
    n          days scored (target dates with an actual price)
    mae        mean absolute error, GBP/MWh in the forecast's money (real GBP of its as-of year)
    bias       mean of forecast - actual (positive = too high)
    coverage   share of actual prices inside the 10-90% band
    mae_naive  the same days forecast as "the last price stays" (no-change), for comparison
Actual prices are converted to the forecast's money with ONS CPI, as the forecast is in real terms.

Output: data/lake/ledger/forecast_ledger.parquet (one row per run, scenario and bucket), synced to the database.
`summary()` pools all runs per scenario and bucket (weighted by days scored).

Hits (forecast_hit.parquet): for each run, the published central forecast for 1, 7 and 30 days ahead beside the
actual price (real money of the run), for the Forecast page's chart of forecasts against outcomes and its drift
check (recent live error against the error the out-of-sample tests expect).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..runlog import log

SCENARIOS = ("central", "model_only")
BUCKETS = [(1, 7, "1-7 days"), (8, 30, "8-30 days"), (31, 90, "1-3 months"), (91, 365, "3-12 months"),
           (366, 1095, "1-3 years"), (1096, 4000, "3-10 years")]
COLS = ["run_id", "as_of", "scenario", "bucket", "bucket_order", "n", "mae", "bias", "coverage", "mae_naive"]
HIT_H = (1, 7, 30)
HIT_COLS = ["run_id", "as_of", "h", "target_date", "p10", "p50", "p90", "actual", "naive"]


def _runs(cfg) -> list[tuple[pd.Timestamp, int, Path]]:
    """(as_of, run id, dir) of the last successful run of each as-of day."""
    best: dict = {}
    for p in (Path(cfg.reports_dir) / "forecast").glob("*/run.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
            if m.get("status") != "ok" or not (p.parent / "forecast_point.parquet").exists():
                continue
            as_of = pd.Timestamp(json.loads(m.get("params_json") or "{}").get("as_of") or m["started_at"][:10])
        except Exception:
            continue
        if as_of not in best or m.get("started_at", "") > best[as_of][0]:
            best[as_of] = (m.get("started_at", ""), int(m["id"]), p.parent)
    return sorted((a, v[1], v[2]) for a, v in best.items())


def hits_run(fp: pd.DataFrame, actual: pd.Series, as_of: pd.Timestamp, run_id: int, defl) -> pd.DataFrame:
    """The central forecast for HIT_H days ahead with the actual price (real money of as_of's year), where known."""
    g = fp[fp["scenario"] == "central"].copy()
    g["target_date"] = pd.to_datetime(g["target_date"])
    g = g.set_index("target_date")
    last = actual[actual.index <= as_of]
    if g.empty or last.empty:
        return pd.DataFrame(columns=HIT_COLS)
    y0 = defl.year_level(as_of.year)
    naive = float(last.iloc[-1]) * y0 / defl.month_level(last.index[-1].to_period("M"))
    rows = []
    for h in HIT_H:
        t = as_of + pd.Timedelta(days=h)
        if t not in g.index or t not in actual.index:
            continue
        r = g.loc[t]
        rows.append({"run_id": run_id, "as_of": as_of.date(), "h": h, "target_date": t.date(),
                     "p10": float(r["p10"]), "p50": float(r["p50"]), "p90": float(r["p90"]),
                     "actual": float(actual.loc[t]) * y0 / defl.month_level(t.to_period("M")), "naive": naive})
    return pd.DataFrame(rows, columns=HIT_COLS)


def score_run(fp: pd.DataFrame, actual: pd.Series, as_of: pd.Timestamp, run_id: int, defl) -> pd.DataFrame:
    """Rows for one run. `actual` = nominal daily prices; converted to real GBP of as_of's year."""
    fp = fp.copy()
    fp["target_date"] = pd.to_datetime(fp["target_date"])
    act = actual[(actual.index > as_of)]
    if act.empty:
        return pd.DataFrame(columns=COLS)
    mon = act.index.to_period("M")
    f = {p: defl.year_level(as_of.year) / defl.month_level(p) for p in mon.unique()}
    act_real = act * np.array([f[p] for p in mon])
    last = actual[actual.index <= as_of]
    if last.empty:
        return pd.DataFrame(columns=COLS)
    naive = float(last.iloc[-1]) * defl.year_level(as_of.year) / defl.month_level(last.index[-1].to_period("M"))
    rows = []
    for sc in SCENARIOS:
        g = fp[fp["scenario"] == sc].set_index("target_date")
        j = g.join(act_real.rename("actual"), how="inner").dropna(subset=["actual", "p50"])
        if j.empty:
            continue
        j["h"] = (j.index - as_of).days
        for k, (a, b, name) in enumerate(BUCKETS):
            x = j[(j["h"] >= a) & (j["h"] <= b)]
            if x.empty:
                continue
            e = x["p50"] - x["actual"]
            rows.append({"run_id": run_id, "as_of": as_of.date(), "scenario": sc, "bucket": name, "bucket_order": k,
                         "n": int(len(x)), "mae": float(e.abs().mean()), "bias": float(e.mean()),
                         "coverage": float(((x["actual"] >= x["p10"]) & (x["actual"] <= x["p90"])).mean()),
                         "mae_naive": float((naive - x["actual"]).abs().mean())})
    return pd.DataFrame(rows, columns=COLS)


def build(cfg, lake) -> pd.DataFrame:
    from ..outlook.basis import Deflator
    a = lake.read_daily(["UK.POWER.MID.BASE"])
    actual = pd.Series(a["value"].values, index=pd.to_datetime(a["obs_date"])).sort_index()
    defl = Deflator.from_lake(lake)
    parts, hits = [], []
    for as_of, rid, d in _runs(cfg):
        try:
            fp = pd.read_parquet(d / "forecast_point.parquet", columns=["scenario", "target_date", "p10", "p50", "p90"])
        except Exception:
            continue
        parts.append(score_run(fp, actual, as_of, rid, defl))
        hits.append(hits_run(fp, actual, as_of, rid, defl))
    out = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=COLS)
    path = Path(lake.root) / "ledger"
    path.mkdir(parents=True, exist_ok=True)
    out.to_parquet(path / "forecast_ledger.parquet", index=False)
    hv = [x for x in hits if len(x)]
    (pd.concat(hv, ignore_index=True) if hv else pd.DataFrame(columns=HIT_COLS)).to_parquet(path / "forecast_hit.parquet",
                                                                                          index=False)
    st = lake.state()
    st["ledger_pending"] = True
    lake.save_state(st)
    s = summary(out)
    if len(s):
        c = s[s["scenario"] == "central"]
        log.info("ledger: %d runs scored; central MAE by horizon: %s", out["run_id"].nunique(),
                 ", ".join(f"{r.bucket} {r.mae:.1f} (no-change {r.mae_naive:.1f}, n={r.n})" for r in c.itertuples()))
    else:
        log.info("ledger: no forecast old enough to score yet")
    return out


def summary(ledger: pd.DataFrame) -> pd.DataFrame:
    if ledger.empty:
        return pd.DataFrame(columns=["scenario", "bucket", "bucket_order", "runs", "n", "mae", "bias", "coverage", "mae_naive"])
    w = ledger.assign(wm=ledger["mae"] * ledger["n"], wb=ledger["bias"] * ledger["n"],
                      wc=ledger["coverage"] * ledger["n"], wn=ledger["mae_naive"] * ledger["n"])
    g = w.groupby(["scenario", "bucket", "bucket_order"]).agg(runs=("run_id", "nunique"), n=("n", "sum"), wm=("wm", "sum"),
                                                              wb=("wb", "sum"), wc=("wc", "sum"), wn=("wn", "sum")).reset_index()
    for k, c in (("mae", "wm"), ("bias", "wb"), ("coverage", "wc"), ("mae_naive", "wn")):
        g[k] = g[c] / g["n"]
    return g.drop(columns=["wm", "wb", "wc", "wn"]).sort_values(["scenario", "bucket_order"])
