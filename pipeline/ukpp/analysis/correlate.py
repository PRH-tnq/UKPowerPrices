"""Correlation scan: how does UK power price co-move with every other series?

With hundreds of series, naive correlation is guaranteed to "find" things that
aren't there. The scan therefore:

0. Dates every feature by when it was publicly known (timing.py), so a lead of
   k days only uses information that existed k days before the price.
1. Uses matched transforms on BOTH sides, all computed from past data only:
     level  — raw levels (shows long-run co-trending; most prone to spuriousness)
     diff   — day-on-day changes (short-run co-movement)
     anom   — anomaly: minus the trailing 365-day mean and minus a day-of-year
              profile estimated from earlier years only
     yoy    — 365-day change (for slow step series: capacity, reserves)
   Daily series also have their weekday pattern removed (weekday means from
   earlier data), so a shared weekly cycle is not mistaken for a relationship.
2. Scans lead times (lag_days > 0 = feature known BEFORE the price: the only
   kind of relationship that can help forecasting).
3. Adjusts significance for autocorrelation (effective sample size from the
   full autocorrelation of both series, Pyper & Peterman 1998).
4. A test counts only if BOTH the Pearson and the rank (Spearman) correlation
   are significant (p = the larger of the two), so a handful of price spikes
   cannot carry a result on their own.
5. Controls the false discovery rate across every test with Benjamini-Yekutieli,
   which stays valid when tests are dependent (same feature, many lags).
6. Repeats over regime windows (pre-2011, 2011-20, 2021-22 gas crisis, 2023+)
   so you can see whether a relationship is stable or a one-off.
7. Runs Granger tests with out-of-sample checks on every feature (granger.py).
8. Computes rolling 365-day correlations for the top features.
"""
from __future__ import annotations

import json
import uuid
import warnings
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from .. import registry
from ..ids import series_id
from ..runlog import log
from .timing import point_in_time

DEFAULT_LAGS = [0, 1, 2, 3, 5, 7, 14, 21, 30, 60, 90, 180, 365]
DEFAULT_WINDOWS = {
    "full": (None, None),
    "2001-2010": ("2001-01-01", "2010-12-31"),
    "2011-2020": ("2011-01-01", "2020-12-31"),
    "2021-2022": ("2021-01-01", "2022-12-31"),
    "2023-now": ("2023-01-01", None),
}
# features that are arithmetic restatements of the target are excluded
EXCLUDE_PREFIXES = ("UK.POWER.MID.", "UK.POWER.SPARK")
ACF_MAX_LAG = 120          # autocorrelation lags used for effective sample size


# ---------------------------------------------------------------------- data prep
def build_panel(lake, start=None, target: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Wide daily panel (calendar days), every feature dated by when it was known, fill rules applied."""
    lake.restore_registry()
    long = lake.read_daily()
    if long.empty:
        raise SystemExit("lake is empty — run fetch first")
    long = point_in_time(long, registry.get, keep={target} if target else None)
    wide = long.pivot_table(index="obs_date", columns="series_code", values="value", aggfunc="last")
    wide = wide.sort_index()
    idx = pd.date_range(start or wide.index.min(), wide.index.max(), freq="D")
    wide = wide.reindex(idx)
    meta = {}
    for code in wide.columns:
        sd = registry.get(code)
        fill = sd.fill_method if sd else "none"
        meta[code] = {"fill": fill, "category": sd.category if sd else "?", "name": sd.name if sd else code,
                      "daily": fill != "ffill"}
        if fill == "ffill":
            wide[code] = wide[code].ffill()
        elif fill == "ffill_limited":
            wide[code] = wide[code].ffill(limit=5)
    return wide, meta


def remove_weekday(s: pd.Series) -> pd.Series:
    """Subtract each weekday's mean, estimated from earlier values of the same weekday only."""
    dow = s.index.dayofweek
    m = s.groupby(dow).transform(lambda x: x.expanding(min_periods=8).mean().shift(1))
    return s - m


def _seasonal_anomaly(detr: pd.Series) -> pd.Series:
    """Remove a smoothed day-of-year profile estimated from EARLIER years only (none for the first two)."""
    out = pd.Series(np.nan, index=detr.index)
    years = detr.index.year
    doy = detr.index.dayofyear
    for y in np.unique(years):
        past = detr[(years < y)].dropna()
        if past.index.year.nunique() < 2:
            continue
        prof = past.groupby(past.index.dayofyear).mean().reindex(range(1, 367)).interpolate(limit_direction="both")
        prof = pd.concat([prof.iloc[-15:], prof, prof.iloc[:15]]).rolling(31, center=True).mean().iloc[15:-15]
        prof.index = range(1, 367)
        m = years == y
        out[m] = detr[m].values - prof.reindex(doy[m]).values
    return out


def transform(s: pd.Series, how: str, daily: bool = True) -> pd.Series:
    """All transforms use only data up to each date. `daily` series also lose their weekday pattern."""
    if how == "level":
        return s
    if how == "diff":
        out = s.diff()
    elif how == "anom":
        trend = s.rolling(365, min_periods=180).mean()          # trailing, not centred
        out = _seasonal_anomaly(s - trend)
    elif how == "yoy":
        return s - s.shift(365)
    else:
        raise ValueError(how)
    return remove_weekday(out) if daily else out


def transforms_for(meta: dict) -> tuple[str, ...]:
    return ("level", "yoy") if meta["fill"] == "ffill" else ("level", "diff", "anom")


def acf_matrix(df: pd.DataFrame, max_lag: int) -> np.ndarray:
    """Autocorrelations r_1..r_K for every column (rows = lags). NaN-tolerant."""
    out = np.full((max_lag, df.shape[1]), np.nan)
    v = df.values
    for k in range(1, max_lag + 1):
        a, b = v[k:], v[:-k]
        m = ~np.isnan(a) & ~np.isnan(b)
        with np.errstate(invalid="ignore", divide="ignore"):
            am = np.where(m, a, np.nan); bm = np.where(m, b, np.nan)
            ac = am - np.nanmean(am, axis=0); bc = bm - np.nanmean(bm, axis=0)
            out[k - 1] = np.nansum(ac * bc, axis=0) / np.sqrt(np.nansum(ac ** 2, axis=0) * np.nansum(bc ** 2, axis=0))
    return out


def n_effective(n: pd.Series, acf_y: np.ndarray, acf_x: np.ndarray) -> pd.Series:
    """Pyper & Peterman (1998): 1/N* = 1/N + (2/N) * sum_j (N-j)/N * r_x(j) r_y(j).
    Accounts for the full autocorrelation of both series, so two trending or
    persistent series no longer look 'significant' just because N is large."""
    K = acf_x.shape[0]
    nn = n.values.astype(float)
    j = np.arange(1, K + 1)[:, None]
    w = np.clip((nn[None, :] - j) / np.maximum(nn[None, :], 1), 0, None)
    s = np.nansum(w * acf_x * acf_y[:, None], axis=0)
    inv = 1.0 / np.maximum(nn, 1) + (2.0 / np.maximum(nn, 1)) * s
    ne = 1.0 / np.clip(inv, 1e-12, None)
    return pd.Series(np.clip(ne, 3, nn), index=n.index)


def by_fdr(p: np.ndarray) -> np.ndarray:
    """Benjamini-Yekutieli FDR: valid under arbitrary dependence (tests across
    lags and transforms of the same feature are strongly dependent)."""
    p = np.asarray(p, dtype=float)
    m = np.sum(~np.isnan(p))
    c_m = np.sum(1.0 / np.arange(1, m + 1)) if m else 1.0
    return np.clip(bh_fdr(p) * c_m, 0, 1)


def bh_fdr(p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, dtype=float)
    q = np.full_like(p, np.nan)
    ok = ~np.isnan(p)
    pv = p[ok]
    if pv.size == 0:
        return q
    order = np.argsort(pv)
    ranked = pv[order] * pv.size / (np.arange(pv.size) + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty_like(pv)
    out[order] = np.clip(ranked, 0, 1)
    q[ok] = out
    return q


def corr_block(y: pd.Series, X: pd.DataFrame, lag: int, min_obs: int, chunk: int = 250):
    """Pearson + rank correlation of y_t with X_{t-lag}, pairwise-complete.
    Processed in column chunks to bound memory with thousands of features."""
    rs_all, r_all, n_all = [], [], []
    yv = y.values
    for i in range(0, X.shape[1], chunk):
        Xs = X.iloc[:, i:i + chunk].shift(lag)
        mask = Xs.notna().values & ~np.isnan(yv)[:, None]
        xm = np.where(mask, Xs.values, np.nan)
        ym = np.where(mask, yv[:, None], np.nan)
        n = mask.sum(axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            xc = xm - np.nanmean(xm, axis=0)
            yc = ym - np.nanmean(ym, axis=0)
            r = np.nansum(xc * yc, axis=0) / np.sqrt(np.nansum(xc ** 2, axis=0) * np.nansum(yc ** 2, axis=0))
            xr = pd.DataFrame(xm).rank().values
            yr = pd.DataFrame(ym).rank().values
            xrc = xr - np.nanmean(xr, axis=0)
            yrc = yr - np.nanmean(yr, axis=0)
            rs = np.nansum(xrc * yrc, axis=0) / np.sqrt(np.nansum(xrc ** 2, axis=0) * np.nansum(yrc ** 2, axis=0))
        r[n < min_obs] = np.nan
        rs[n < min_obs] = np.nan
        r_all.append(r); rs_all.append(rs); n_all.append(n)
    cols = X.columns
    return (pd.Series(np.concatenate(r_all), index=cols), pd.Series(np.concatenate(rs_all), index=cols),
            pd.Series(np.concatenate(n_all), index=cols))


def p_values(r: pd.Series, n_eff: pd.Series) -> pd.Series:
    df_ = (n_eff - 2).clip(lower=1)
    rr = r.clip(-0.999999, 0.999999)
    t = rr * np.sqrt(df_ / (1 - rr ** 2))
    return pd.Series(2 * stats.t.sf(np.abs(t), df_), index=r.index)


# ---------------------------------------------------------------------- scan
def run(cfg, lake, *args, **kwargs) -> Path:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return _run(cfg, lake, *args, **kwargs)


def _run(cfg, lake, target: str = "UK.POWER.MID.BASE", lags=None, windows=None, min_obs: int = 250,
        top_rolling: int = 20, categories=None, max_features: int | None = None) -> Path:
    lags = lags or DEFAULT_LAGS
    windows = windows or DEFAULT_WINDOWS
    run_uid = str(uuid.uuid4())
    run_id = series_id(run_uid)            # 31-bit deterministic id
    started = datetime.utcnow().replace(microsecond=0)
    panel, meta = build_panel(lake, start=cfg.uk_power_start, target=target)
    if target not in panel:
        raise SystemExit(f"target {target} not in lake")
    feats = [c for c in panel.columns if c != target and not c.startswith(EXCLUDE_PREFIXES)]
    if categories:
        feats = [c for c in feats if meta[c]["category"] in categories]
    # drop features with too little data or no variation over the target's span
    tgt_span = panel[target].dropna().index
    sub = panel.loc[tgt_span.min():tgt_span.max(), feats]
    good = (sub.notna().sum() >= min_obs) & (sub.nunique() >= 5)
    excluded = list(good[~good].index)      # too little data or variation; recorded so staleness.py does not flag them
    feats = list(good[good].index)
    if max_features and len(feats) > max_features:
        feats = list(sub[feats].notna().sum().sort_values(ascending=False).index[:max_features])
    log.info("correlate: target=%s features=%d lags=%d windows=%d", target, len(feats), len(lags), len(windows))

    results = []
    by_tf: dict[str, list[str]] = {}
    for f in feats:
        for tf in transforms_for(meta[f]):
            by_tf.setdefault(tf, []).append(f)
    for tf, cols in by_tf.items():
        y_all = transform(panel[target], tf, meta[target]["daily"])
        X_all = pd.DataFrame({c: transform(panel[c], tf, meta[c]["daily"]) for c in cols}, index=panel.index)
        for wcode, (ws, we) in windows.items():
            y = y_all.loc[ws:we] if (ws or we) else y_all
            X = X_all.loc[y.index]
            if y.notna().sum() < min_obs:
                continue
            K = int(min(ACF_MAX_LAG, max(10, y.notna().sum() // 10)))
            acf_y = acf_matrix(y.to_frame(), K)[:, 0]
            acf_x = acf_matrix(X, K)
            for lag in lags:
                r, rs, n = corr_block(y, X, lag, min_obs)
                n_eff = n_effective(n, acf_y, acf_x)
                p = np.maximum(p_values(r, n_eff), p_values(rs, n_eff))   # both must be significant
                results.append(pd.DataFrame({
                    "feature_code": cols, "transform": tf, "lag_days": lag, "window_code": wcode,
                    "n_obs": n.values, "n_eff": n_eff.values, "pearson_r": r.values, "spearman_r": rs.values,
                    "p_value": p.values}))
        log.info("correlate: transform %-5s done (%d features)", tf, len(cols))
    res = pd.concat(results, ignore_index=True).dropna(subset=["pearson_r"])
    res["q_value"] = by_fdr(res["p_value"].values)
    res["run_id"] = run_id
    res["target_series_id"] = series_id(target)
    res["feature_series_id"] = res["feature_code"].map(series_id)

    # ---- rolling correlation for the strongest stable predictors
    full = res[(res["window_code"] == "full") & (res["transform"] != "level") & (res["q_value"] < 0.05)]
    best = (full.assign(a=full["pearson_r"].abs()).sort_values("a", ascending=False)
                .drop_duplicates("feature_code").head(top_rolling))
    rolling = []
    for _, b in best.iterrows():
        y = transform(panel[target], b["transform"], meta[target]["daily"])
        x = transform(panel[b["feature_code"]], b["transform"], meta[b["feature_code"]]["daily"]).shift(int(b["lag_days"]))
        rc = y.rolling(365, min_periods=200).corr(x)
        try:
            rc = rc.resample("ME").last().dropna()
        except ValueError:          # pandas < 2.2
            rc = rc.resample("M").last().dropna()
        rolling.append(pd.DataFrame({"run_id": run_id, "feature_series_id": series_id(b["feature_code"]),
                                     "transform": b["transform"], "lag_days": int(b["lag_days"]),
                                     "window_days": 365, "obs_date": rc.index.date, "pearson_r": rc.values}))
    rolling = pd.concat(rolling, ignore_index=True) if rolling else pd.DataFrame()

    # ---- Granger tests with out-of-sample checks, every feature at its own frequency
    from . import granger as granger_mod
    granger = granger_mod.run(panel, meta, target, feats, run_id, transform)

    # ---- write outputs
    out_dir = cfg.reports_dir / "analysis" / run_uid
    out_dir.mkdir(parents=True, exist_ok=True)
    ccols = ["run_id", "target_series_id", "feature_series_id", "transform", "lag_days", "window_code",
             "n_obs", "n_eff", "pearson_r", "spearman_r", "p_value", "q_value"]
    res[ccols].to_parquet(out_dir / "correlation_result.parquet", index=False)
    if not rolling.empty:
        rolling.to_parquet(out_dir / "correlation_rolling.parquet", index=False)
    if granger is not None and not granger.empty:
        granger.drop(columns=["feature_code"]).to_parquet(out_dir / "granger_result.parquet", index=False)
    # human-readable summary
    names = {c: meta.get(c, {}).get("name", c) for c in feats}
    top = (res[(res["window_code"] == "full") & (res["q_value"] < 0.05)]
           .assign(abs_r=lambda d: d["pearson_r"].abs(), name=lambda d: d["feature_code"].map(names))
           .sort_values("abs_r", ascending=False))
    top.drop(columns=["run_id", "target_series_id", "feature_series_id"]).head(500).to_csv(
        out_dir / "top_correlations.csv", index=False)
    n_sig = int((res["q_value"] < 0.05).sum())
    summary = f"{len(feats)} features, {len(res)} correlation tests, {n_sig} significant at FDR 5% (Pearson and rank both). "
    if granger is not None and not granger.empty:
        pred = granger[granger["verdict"] == "predictive"].sort_values("oos_r2", ascending=False)
        ins = int((granger["verdict"] == "in-sample only").sum())
        unit = {"D": "d", "M": "mo"}
        summary += (f"Granger: {len(granger)} features tested, {len(pred)} predictive out of sample, {ins} in-sample only. "
                    + ("Predictive: " + "; ".join(
                        f"{names.get(r.feature_code, r.feature_code)} [{r.best_lag} {unit[r.freq]} lags, "
                        f"squared error -{100 * r.oos_r2:.1f}%]" for r in pred.head(6).itertuples())
                       if len(pred) else "No feature improves out-of-sample forecasts of the price."))
    else:
        summary += "Granger: no features could be tested."
    run_meta = {"id": run_id, "run_uid": run_uid, "kind": "correlation_scan", "target_series_id": series_id(target),
                "params_json": json.dumps({"target": target, "lags": lags, "windows": windows, "min_obs": min_obs,
                                           "n_features": len(feats), "method": "point-in-time, causal transforms, Granger+OOS v2"}),
                "started_at": started.strftime("%Y-%m-%d %H:%M:%S"),
                "finished_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "status": "ok", "summary": summary[:4000],
                "features": feats, "excluded": excluded}           # read by staleness.py, not synced
    (out_dir / "run.json").write_text(json.dumps(run_meta, indent=2), encoding="utf-8")
    st = lake.state()
    st.setdefault("pending_analysis", []).append(str(out_dir))
    lake.save_state(st)
    log.info("correlate: %s", summary)
    return out_dir
