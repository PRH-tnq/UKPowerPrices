"""How much weight market forward prices deserve against the model's own path, learned from the LCCC record.

The Low Carbon Contracts Company (LCCC) publishes, for every quarter since late 2020, the baseload forward price it
used to set Contracts for Difference (CfD) payments, fixed about 6 to 7 months before the quarter. For each such
quarter whose outturn is known, the long-term model is refitted on the months known on that date (no market input,
gas from its own mean reversion) and both forecasts are compared with what the quarter actually averaged.

The weight on the market is the one that would have given the smallest average error over those quarters, pulled
towards an even split while the record is short (shrinkage: with n quarters the evidence counts n / (n + 12)). With
fewer than 8 quarters the market keeps full weight, as before.

How it is used: when the gas path is anchored to market forwards (anchors.gas_forward kind "market"), the forward
curve is replaced by w x forward + (1 - w) x the model's long-run gas level (in logs) for the next 12 months; the
weight then returns to the market in a straight line over months 12 to 24, and the market curve stands beyond that
(`forecast.market_weight_full_months`, `forecast.market_weight_fade_months`). Forecasters' gas paths are not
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


FULL_MONTHS = 12            # the learned weight applies in full for this many months ahead
FADE_MONTHS = 12            # then hands back to the market curve over this many months


def month_weights(index: pd.DatetimeIndex, w: float, start: pd.Timestamp,
                  full: int = FULL_MONTHS, fade: int = FADE_MONTHS) -> np.ndarray:
    """Market weight by month: w for the first `full` months after `start`, rising in a straight line to 1 over the
    next `fade` months, then 1. The LCCC evidence is about 6 to 7 months ahead, so the learned weight is used only
    near that range; further out the market curve stands (Phil's choice of 6 Dec 2026)."""
    k = np.array([(t.year - start.year) * 12 + (t.month - start.month) for t in index], dtype=float)
    ramp = np.clip((k - full) / max(fade, 1), 0, 1)
    return w + (1 - w) * ramp


def blend(fwd: dict | None, w: float, mu_g: float, start: pd.Timestamp | None = None,
          full: int = FULL_MONTHS, fade: int = FADE_MONTHS, phi: float = 0.0) -> dict | None:
    """Forward gas curves blended with the model's own gas path, month by month, in logs.

    The gas simulation (fundamentals.simulate) starts from today's price and closes the gap to its central path at
    the fitted speed phi. So the expected log gas price in month t is c[t] + phi^(t+1) (log today - c[0]). Mixing the
    market's path (c = forward) and the model's (c = long-run level mu) with weight w_t gives the central path
        c[t] = w_t f[t] + (1 - w_t) mu + phi^(t+1) (w_0 - w_t) (f[0] - mu)
    where the last term stops the gap opened in the first months from carrying the model's view into months where
    the market has full weight. With a constant weight it is zero."""
    if not fwd or w >= 1.0:
        return fwd
    out = {}
    for k, v in fwd.items():
        if v is None:
            out[k] = v
            continue
        lf = np.log(v.clip(lower=1).values)
        if start is None:
            out[k] = pd.Series(np.exp(w * lf + (1 - w) * mu_g), index=v.index)
            continue
        wt = month_weights(v.index, w, start, full, fade)
        t = np.array([(x.year - start.year) * 12 + (x.month - start.month) for x in v.index], dtype=float)
        f0 = lf[np.isfinite(lf)][0] if np.isfinite(lf).any() else mu_g
        corr = (phi ** (t + 1)) * (wt[0] - wt) * (f0 - mu_g)
        out[k] = pd.Series(np.exp(wt * lf + (1 - wt) * mu_g + corr), index=v.index)
    return out
