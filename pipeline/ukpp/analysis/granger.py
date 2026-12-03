"""Granger tests with out-of-sample confirmation.

Question asked of every feature: does its past improve a forecast of the UK power price beyond what
the price's own past already gives?

How each feature is tested:

1. **Every feature is tested**, not just the ones the correlation scan ranked highest. Picking the top
   correlations first and then testing them on the same data overstates their significance.
2. **At the feature's own frequency.** Daily series against the daily price; monthly prices, capacity
   and reserves against the monthly mean price. Every feature is dated by when it was known
   (timing.py). A monthly value tested at daily frequency changes on one day a month and gives the
   test almost nothing to work with.
3. **On stationary changes.** Daily: day-on-day changes with the weekday pattern removed (weekday
   dummies are also in the regression). Monthly: month-on-month changes. An augmented Dickey-Fuller
   check is recorded; non-stationary inputs are flagged and never counted as "predictive".
4. **One lag order, chosen by BIC on the first 70% of the sample**, then a single joint test of all
   the feature's lags. This replaces "best of seven lags", which picked the lag with the smallest
   p-value and so understated it.
5. **Heteroskedasticity-robust (HC3) Wald F-test with a wild-bootstrap size correction.** Power prices
   are far more volatile in some years (2021-22) than others. In simulations an ordinary F-test called
   77% of unrelated but equally volatile series significant at 5%; HC3 alone 10%; with the bootstrap
   correction about 5%.
6. **False discovery rate** (Benjamini-Yekutieli) across all features tested in the run.
7. **Out-of-sample check** on the last 30% of the sample: both models are refitted on an expanding
   window using only data available at the time (monthly refits for daily data) and forecast one
   step ahead. `oos_r2` is the fraction of the price-only model's squared forecast error removed
   by adding the feature; the Clark-West test (built for nested models) gives `oos_p`.

Verdict:
    predictive      in-sample q < 0.05 AND an out-of-sample gain (oos_r2 > 0) with oos_p below
                    0.05 divided by the number of features that passed the in-sample stage
    in-sample only  in-sample q < 0.05 but no significant out-of-sample gain: overfitted or unstable
    short history   in-sample q < 0.05 but too little data for the out-of-sample check
    none            no significant in-sample information
    non-stationary  inputs failed the stationarity check; not interpretable
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from scipy import stats

from ..ids import series_id
from ..runlog import log

SETTINGS = {
    "D": {"max_lag": 14, "min_obs": 730, "refit_every": 30, "min_oos": 365, "nw_lags": 7, "min_changes": 100},
    "M": {"max_lag": 6, "min_obs": 72, "refit_every": 1, "min_oos": 24, "nw_lags": 3, "min_changes": 12},
}
TRAIN_FRACTION = 0.7


# ---------------------------------------------------------------------- design matrices
def _design(y: pd.Series, x: pd.Series, p: int, max_lag: int, weekday: bool):
    """Rows usable for every lag order up to max_lag, so BIC compares models on the same sample."""
    cols = {"y": y}
    for k in range(1, max_lag + 1):
        cols[f"y{k}"] = y.shift(k)
        cols[f"x{k}"] = x.shift(k)
    d = pd.DataFrame(cols).dropna()
    yv = d["y"].values
    base = [np.ones(len(d))]
    if weekday:
        dow = d.index.dayofweek
        base += [(dow == j).astype(float) for j in range(1, 7)]
    Z = np.column_stack(base + [d[f"y{k}"].values for k in range(1, p + 1)])
    X = np.column_stack([d[f"x{k}"].values for k in range(1, p + 1)])
    return d.index, yv, Z, X


def _bic(yv, M):
    beta, *_ = np.linalg.lstsq(M, yv, rcond=None)
    rss = float(np.sum((yv - M @ beta) ** 2))
    n, k = M.shape
    return n * np.log(max(rss, 1e-300) / n) + k * np.log(n)


def _select_lag(y, x, max_lag, weekday) -> int:
    best, best_bic = 1, np.inf
    for p in range(1, max_lag + 1):
        idx, yv, Z, X = _design(y, x, p, max_lag, weekday)
        n_train = int(len(yv) * TRAIN_FRACTION)
        if n_train < 3 * (Z.shape[1] + X.shape[1]):
            break
        b = _bic(yv[:n_train], np.column_stack([Z[:n_train], X[:n_train]]))
        if b < best_bic:
            best, best_bic = p, b
    return best


def _hc3_wald(yv, Z, X, n_boot: int = 199, rng=None):
    """Joint test that all feature-lag coefficients are zero.

    HC3 robust covariance, then a wild-bootstrap size correction: the restricted model (price lags only)
    is resampled with Rademacher-signed residuals (Goncalves & Kilian 2004), the robust F is recomputed
    under that null, and the observed F is scaled so the bootstrap's 95th percentile matches the F distribution's before reading the p-value off
    the F distribution. In simulations with heavy-tailed errors and a shared volatile spell this brings
    a 10% false-rejection rate back to about 5% while keeping p-values continuous for the FDR step.
    """
    rng = rng or np.random.default_rng(12345)
    M = np.column_stack([Z, X])
    n, k = M.shape
    q = X.shape[1]
    MtM_inv = np.linalg.pinv(M.T @ M)
    A = MtM_inv @ M.T                       # beta = A @ y
    A_q = A[-q:]
    h = np.einsum("ij,ji->i", M, A)
    lev = np.clip(1 - h, 1e-6, None) ** 2

    def wald(Y):
        B = A @ Y
        E = Y - M @ B
        W = E ** 2 / lev[:, None]
        out = np.empty(Y.shape[1])
        for j in range(Y.shape[1]):
            Vb = (A_q * W[:, j]) @ A_q.T
            b = B[-q:, j]
            try:
                out[j] = b @ np.linalg.solve(Vb, b) / q
            except np.linalg.LinAlgError:
                out[j] = np.nan
        return out

    F = float(wald(yv[:, None])[0])
    if not np.isfinite(F):
        return None
    coef_sum = float((A_q @ yv).sum())
    br, *_ = np.linalg.lstsq(Z, yv, rcond=None)
    fit_r, e_r = Z @ br, yv - Z @ br
    signs = rng.choice([-1.0, 1.0], size=(n, n_boot))
    Fb = wald(fit_r[:, None] + e_r[:, None] * signs)
    # match the bootstrap's 95th percentile to the F distribution's; never more lenient than asymptotic
    scale = max(float(np.nanquantile(Fb, 0.95)) / float(stats.f.ppf(0.95, q, n - k)), 1.0)
    p = float(stats.f.sf(F / scale, q, n - k))
    return F, p, coef_sum


def _newey_west_se(f: np.ndarray, lags: int) -> float:
    f = f - f.mean()
    n = len(f)
    s = float(f @ f) / n
    for L in range(1, min(lags, n - 1) + 1):
        s += 2 * (1 - L / (lags + 1)) * float(f[L:] @ f[:-L]) / n
    return np.sqrt(max(s, 1e-300) / n)


def _out_of_sample(yv, Z, X, cfg):
    """Expanding-window one-step forecasts over the last 30%; returns (n, oos_r2, Clark-West p)."""
    n = len(yv)
    start = int(n * TRAIN_FRACTION)
    if n - start < cfg["min_oos"]:
        return None
    M = np.column_stack([Z, X])
    er, eu, fr, fu = [], [], [], []
    t = start
    while t < n:
        end = min(n, t + cfg["refit_every"])
        br, *_ = np.linalg.lstsq(Z[:t], yv[:t], rcond=None)
        bu, *_ = np.linalg.lstsq(M[:t], yv[:t], rcond=None)
        pr = Z[t:end] @ br
        pu = M[t:end] @ bu
        er.append(yv[t:end] - pr); eu.append(yv[t:end] - pu)
        fr.append(pr); fu.append(pu)
        t = end
    er, eu, fr, fu = map(np.concatenate, (er, eu, fr, fu))
    mse_r, mse_u = float(np.mean(er ** 2)), float(np.mean(eu ** 2))
    r2 = 1 - mse_u / mse_r if mse_r > 0 else np.nan
    adj = er ** 2 - (eu ** 2 - (fr - fu) ** 2)           # Clark & West (2007)
    se = _newey_west_se(adj, cfg["nw_lags"])
    tstat = adj.mean() / se if se > 0 else 0.0
    return len(yv) - start, r2, float(stats.norm.sf(tstat))


def _stationary(*series, max_lag: int) -> bool:
    from statsmodels.tsa.stattools import adfuller
    for s in series:
        v = s.dropna().values
        try:
            try:          # statsmodels >= 0.15 can return a result object; ask for the tuple
                res = adfuller(v, maxlag=max_lag, autolag=None, result_object=False)
            except TypeError:
                res = adfuller(v, maxlag=max_lag, autolag=None)
            if res[1] > 0.05:
                return False
        except Exception:
            return False
    return True


def test_one(y: pd.Series, x: pd.Series, freq: str) -> dict | None:
    cfg = SETTINGS[freq]
    weekday = freq == "D"
    both = pd.concat([y, x], axis=1).dropna()
    if len(both) < cfg["min_obs"]:
        return None
    if int((both.iloc[:, 1].abs() > 1e-12).sum()) < cfg["min_changes"]:
        return None                                  # a step series that hardly ever changes
    # restrict both to their overlap so the lags never reach outside it
    lo, hi = both.index.min(), both.index.max()
    y, x = y.loc[lo:hi], x.loc[lo:hi]
    p = _select_lag(y, x, cfg["max_lag"], weekday)
    idx, yv, Z, X = _design(y, x, p, cfg["max_lag"], weekday)
    if len(yv) < cfg["min_obs"]:
        return None
    w = _hc3_wald(yv, Z, X)
    if w is None:
        return None
    F, pval, coef_sum = w
    oos = _out_of_sample(yv, Z, X, cfg)
    return {"freq": freq, "max_lag": cfg["max_lag"], "best_lag": p, "n_obs": len(yv), "f_stat": F,
            "p_value": pval, "coef_sum": coef_sum,
            "stationary": int(_stationary(both.iloc[:, 0], both.iloc[:, 1], max_lag=cfg["max_lag"])),
            "oos_n": oos[0] if oos else None, "oos_r2": oos[1] if oos else None, "oos_p": oos[2] if oos else None}


def verdicts(out: pd.DataFrame) -> pd.Series:
    """Two-stage: in-sample q < 0.05, then an out-of-sample gain significant after a Bonferroni correction
    across the features that passed the first stage."""
    passed = (out["stationary"] == 1) & (out["q_value"] < 0.05)
    alpha = 0.05 / max(int(passed.sum()), 1)
    v = pd.Series("none", index=out.index)
    v[passed & out["oos_p"].isna()] = "short history"
    v[passed & out["oos_p"].notna()] = "in-sample only"
    v[passed & (out["oos_p"] < alpha) & (out["oos_r2"] > 0)] = "predictive"
    v[out["stationary"] != 1] = "non-stationary"
    return v


# ---------------------------------------------------------------------- run
def monthly_target(s: pd.Series, min_days: int = 20) -> pd.Series:
    """Calendar-month mean of the daily price, blank for months with fewer than min_days prices."""
    g = s.resample("MS")
    m = g.mean()
    return m.where(g.count() >= min_days)


def run(panel: pd.DataFrame, meta: dict, target: str, feats: list[str], run_id: int, transform) -> pd.DataFrame:
    from .correlate import by_fdr
    y_daily = transform(panel[target], "diff", True)
    y_month = monthly_target(panel[target]).diff()
    rows, skipped = [], 0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for f in feats:
            if meta[f]["daily"]:
                res = test_one(y_daily, transform(panel[f], "diff", True), "D")
            else:
                # panel values are already point-in-time, so the month's last value was known by month end
                res = test_one(y_month, panel[f].resample("MS").last().diff(), "M")
            if res is None:
                skipped += 1
                continue
            res.update(run_id=run_id, feature_series_id=series_id(f), feature_code=f)
            rows.append(res)
    if not rows:
        return pd.DataFrame()
    out = pd.DataFrame(rows)
    out["q_value"] = by_fdr(out["p_value"].values)
    out["verdict"] = verdicts(out)
    counts = out["verdict"].value_counts().to_dict()
    log.info("granger: %d features tested (%d daily, %d monthly), %d skipped (too short or hardly changing); %s",
             len(out), int((out["freq"] == "D").sum()), int((out["freq"] == "M").sum()), skipped,
             ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return out
