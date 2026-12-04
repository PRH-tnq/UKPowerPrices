"""Compare every model's annual GB baseload price, test whether UKPP diverges, and average them.

Input: one row per (model, year) of central values in real GBP of one year, plus which models count.
Divergence: in a year, UKPP's central differs from the median of the other models by more than `threshold`
(default 20%). The synthesis is the weighted average of the included models' centrals (run.py weights editions by
age; config weights multiply), with the
lowest and highest central as its range. UKPP's own forecast is not changed by any of this.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

OWN = "UKPP"


def synthesise(central: pd.DataFrame, include: list[str], threshold: float = 0.20,
               weights: dict | None = None) -> pd.DataFrame:
    """central: index = year, columns = model codes (NaN where a model has no value).

    Returns per year: synthesis, low, high (range of included centrals), n_models, ukpp, median_others,
    deviation (UKPP / median of the others - 1), diverges."""
    cols = [c for c in include if c in central.columns]
    w = pd.Series({c: float((weights or {}).get(c, 1.0)) for c in cols})
    rows = []
    for y, r in central[cols].iterrows():
        v = r.dropna()
        if v.empty:
            continue
        ww = w[v.index]
        others = v.drop(OWN, errors="ignore")
        ukpp = v.get(OWN, np.nan)
        med = float(others.median()) if len(others) else np.nan
        dev = ukpp / med - 1 if np.isfinite(ukpp) and np.isfinite(med) and med else np.nan
        rows.append({"year": int(y), "synthesis": float((v * ww).sum() / ww.sum()), "low": float(v.min()),
                     "high": float(v.max()), "n_models": int(len(v)), "ukpp": ukpp, "median_others": med,
                     "deviation": dev, "diverges": bool(np.isfinite(dev) and abs(dev) > threshold and len(others) >= 2)})
    return pd.DataFrame(rows).set_index("year") if rows else pd.DataFrame(
        columns=["synthesis", "low", "high", "n_models", "ukpp", "median_others", "deviation", "diverges"])


def status(syn: pd.DataFrame, threshold: float) -> str:
    """One sentence for the page and the command line."""
    if syn.empty:
        return "No years with more than one model to compare."
    if not (syn["n_models"] > 1).any():
        return "Only UKPP is current, so there is nothing to compare it with; the synthesis equals UKPP."
    d = syn[syn["diverges"]]
    if d.empty:
        lo, hi = syn["deviation"].min(), syn["deviation"].max()
        return (f"UKPP stays within {threshold:.0%} of the other models' median in every year "
                f"({lo:+.0%} to {hi:+.0%}); the synthesis is shown for reference.")
    yrs = d.index.tolist()
    spans, start = [], yrs[0]
    for a, b in zip(yrs, yrs[1:] + [None]):
        if b != a + 1:
            spans.append(f"{start}" if start == a else f"{start}–{a}")
            start = b
    side = "above" if d["deviation"].mean() > 0 else "below"
    return (f"UKPP differs from the other models' median by more than {threshold:.0%} in {', '.join(spans)} "
            f"(up to {d['deviation'].abs().max():.0%}, mostly {side}); use the synthesis for those years.")
