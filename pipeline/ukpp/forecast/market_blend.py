"""How much weight market forward prices deserve against the model's own path, learned from the LCCC record.

The Low Carbon Contracts Company (LCCC) publishes, for every quarter since late 2020, the baseload forward price it
used to set Contracts for Difference (CfD) payments, fixed about 6 to 7 months before the quarter. For each such
quarter whose outturn is known, the long-term model is refitted on the months known on that date (no market input,
gas from its own mean reversion) and both forecasts are compared with what the quarter actually averaged.

The weight on the market is the one that would have given the smallest average error over those quarters, pulled
towards an even split while the record is short (shrinkage: with n quarters the evidence counts n / (n + 12)). With
fewer than 8 quarters the market keeps full weight, as before.

How it is used: when the gas path is anchored to market forwards (anchors.gas_forward kind "market"), the forward
curve is replaced by w x forward + (1 - w) x the model's long-run gas level (in logs). Forecasters' gas paths are not
affected. `forecast.market_weight` = a number from 0 to 1 overrides the learned weight; "auto" (default) learns it.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..runlog import log
from . import fundamentals as F

MIN_QUARTERS = 8
PRIOR_QUARTERS = 12          # shrinkage towards 0.5: the record counts n / (n + 12)


def compare(lake, real: pd.DataFrame, nominal: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    """One row per LCCC quarter complete before `as_of`: actual, market and model (GBP/MWh, nominal)."""
    from ..fetchers import lccc
    lc = lccc.read(lake)
    rows = []
    for _, r in lc.iterrows():
        q = pd.date_range(pd.Timestamp(r["quarter"]), periods=3, freq="MS")
        if q[-1] + pd.offsets.MonthBegin(1) > as_of:              # outturn not yet complete
            continue
        if not all(m in nominal.index and pd.notna(nominal.loc[m, "price"]) and pd.notna(real.loc[m, "price"])
                   for m in q):
            continue
        T = (pd.Timestamp(r["market_date"]).to_period("M") - 1).to_timestamp()   # last complete month then
        hist = real[real.index <= T]
        try:
            mdl = F.fit(hist)
        except Exception:
            continue
        months = pd.date_range(T + pd.offsets.MonthBegin(1), q[-1], freq="MS")
        rec = hist[hist.index > T - pd.DateOffset(years=3)]
        lcs = pd.Series(rec["lowcarbon"].groupby(rec.index.month).mean().reindex(months.month).values, index=months)
        if lcs.isna().any():
            continue
        sims, _ = F.simulate(mdl, months, lcs, n=400, seed=1)
        p50 = pd.Series(np.percentile(sims, 50, axis=0), index=months)
        model = float((p50[q] * nominal.loc[q, "price"] / real.loc[q, "price"]).mean())
        rows.append({"quarter": q[0].date(), "fixed": pd.Timestamp(r["market_date"]).date(), "months_ahead": len(months) - 1,
                     "actual": float(nominal.loc[q, "price"].mean()), "market": float(r["price"]), "model": model})
    return pd.DataFrame(rows)


def weight(d: pd.DataFrame) -> tuple[float, dict]:
    """Market weight from a `compare` table (1.0 when the record is too short)."""
    n = len(d)
    if n < MIN_QUARTERS:
        return 1.0, {"quarters": n, "note": f"fewer than {MIN_QUARTERS} LCCC quarters with outturns; market kept at full weight"}
    ws = np.round(np.arange(0, 1.0001, 0.05), 2)
    mae = [float((w * d["market"] + (1 - w) * d["model"] - d["actual"]).abs().mean()) for w in ws]
    best = float(ws[int(np.argmin(mae))])
    w = 0.5 + (best - 0.5) * n / (n + PRIOR_QUARTERS)
    return round(w, 2), {"quarters": n, "best_fit": best, "weight": round(w, 2),
                         "mae_market": round(float((d["market"] - d["actual"]).abs().mean()), 1),
                         "mae_model": round(float((d["model"] - d["actual"]).abs().mean()), 1),
                         **({"from": str(d["quarter"].min()), "to": str(d["quarter"].max())} if "quarter" in d else {})}


def learn(cfg, lake, real: pd.DataFrame, as_of: pd.Timestamp) -> tuple[float, dict]:
    setting = cfg.get("forecast", "market_weight", default="auto")
    if str(setting).lower() != "auto":
        w = float(np.clip(float(setting), 0, 1))
        return w, {"weight": w, "note": "set by forecast.market_weight"}
    try:
        d = compare(lake, real, F.monthly_inputs(lake), as_of)
    except Exception as e:                                         # never stop a forecast over this
        log.warning("market weight: %s; market kept at full weight", str(e)[:160])
        return 1.0, {"note": f"not learned ({str(e)[:80]})"}
    w, note = weight(d)
    log.info("market weight %.2f (%s)", w, ", ".join(f"{k} {v}" for k, v in note.items()))
    return w, note


def blend(fwd: dict | None, w: float, mu_g: float) -> dict | None:
    """Forward gas curves pulled towards the long-run level: exp(w log f + (1 - w) mu)."""
    if not fwd or w >= 1.0:
        return fwd
    return {k: (np.exp(w * np.log(v.clip(lower=1)) + (1 - w) * mu_g) if v is not None else v) for k, v in fwd.items()}
