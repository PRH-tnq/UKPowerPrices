"""How outside forecasters' editions have done against outturn prices, beside UKPP's model on the same date.

For every edition in the third-party store (Aurora, Cornwall Insight, Bloomberg forwards, DESNZ...), each forecast
period that started after the edition came out and has since finished is scored: monthly values once the month is
over, quarterly and annual values once the whole quarter or year is over. Beside it is what UKPP's long-term model
would have forecast for the same period on the same date: refitted on the months known then (the last complete
month before the edition), with gas from its own reversion and no market input, as in forecast/market_blend.py.
Everything is in real GBP of the current year (the provider's basis converted with CPI; actual prices deflated).

Output: data/lake/outlook/accuracy.parquet, synced to the database table outlook_accuracy, for the Forecast page's
"How accurate has it been?" chart (one option per provider with scored periods).
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from ..runlog import log

COLUMNS = ["provider", "vintage", "period_start", "granularity", "months_ahead", "forecast", "ukpp", "actual",
           "ref_year"]
SKIP = ("gas", "carbon", "nbp", "lccc", "smart energy")       # fuel paths, and curves kept as the latest edition only
SCENARIO_ORDER = ("central", "base", "forward", "reference", "mid")
SPAN = {"M": 1, "Q": 3, "S": 6, "A": 12}


def _central(g: pd.DataFrame) -> pd.DataFrame:
    sc = g["scenario"].astype(str).str.lower()
    for s in SCENARIO_ORDER:
        if (sc == s).any():
            return g[sc == s]
    return g[sc == sc.iloc[0]]


def build(lake, tp: pd.DataFrame, defl, ref_year: int | None = None) -> pd.DataFrame:
    from ..forecast import fundamentals as F
    ref_year = ref_year or date.today().year
    if tp is None or tp.empty:
        return pd.DataFrame(columns=COLUMNS)
    tp = tp[~tp["provider"].astype(str).str.lower().str.contains("|".join(SKIP))]
    nominal = F.monthly_inputs(lake)
    real = F.monthly_inputs(lake, real_year=ref_year)
    price = nominal["price"].dropna()
    # complete months only: the latest month counts once it has ended
    last_full = (pd.Timestamp.today().to_period("M") - 1).to_timestamp()
    price = price[price.index <= last_full]
    if price.empty:
        return pd.DataFrame(columns=COLUMNS)
    actual_real = pd.Series(defl.to_real(price.values, price.index, "nominal", ref_year).values, index=price.index)
    rows, cache = [], {}
    for (prov, vin), g in tp.groupby(["provider", "vintage"]):
        v0 = pd.Timestamp(vin).to_period("M").to_timestamp()
        g = _central(g)
        scored = []
        for _, r in g.iterrows():
            gran = str(r["granularity"])
            ps = pd.Timestamp(r["period_start"]).to_period("M").to_timestamp()
            months = pd.date_range(ps, periods=SPAN.get(gran, 12), freq="MS")
            if ps <= v0 or months[-1] > price.index.max() or not months.isin(price.index).all():
                continue                                       # under way when published, or not finished yet
            fc = float(defl.to_real([r["value"]], [ps], str(r["basis"]), ref_year).iloc[0])
            scored.append((ps, gran, months, fc))
        if not scored:
            continue
        T = v0 - pd.offsets.MonthBegin(1)                     # the last complete month when it was published
        if T not in cache:
            cache[T] = _ukpp_path(F, real, T, max(m[-1] for _, _, m, _ in scored))
        path = cache[T]
        for ps, gran, months, fc in scored:
            uk = float(path.reindex(months).mean()) if path is not None and path.reindex(months).notna().all() else np.nan
            rows.append({"provider": prov, "vintage": pd.Timestamp(vin).date(), "period_start": ps.date(),
                         "granularity": gran, "months_ahead": int((months[-1].to_period("M") - v0.to_period("M")).n),
                         "forecast": fc, "ukpp": uk, "actual": float(actual_real.reindex(months).mean()),
                         "ref_year": ref_year})
    out = pd.DataFrame(rows, columns=COLUMNS)
    if len(out):
        s = out.groupby("provider").apply(lambda d: pd.Series({
            "n": len(d), "provider": (d.forecast - d.actual).abs().mean(), "ukpp": (d.ukpp - d.actual).abs().mean()}))
        log.info("outlook accuracy (mean absolute error, real %d GBP/MWh):\n%s", ref_year, s.round(1).to_string())
    return out


def _ukpp_path(F, real: pd.DataFrame, T: pd.Timestamp, end: pd.Timestamp) -> pd.Series | None:
    """UKPP's monthly model as it would have forecast from month T (median, real GBP), to `end`."""
    hist = real[real.index <= T]
    try:
        mdl = F.fit(hist)
    except Exception as e:
        log.warning("outlook accuracy: model could not be fitted at %s: %s", T.date(), str(e)[:120])
        return None
    months = pd.date_range(T + pd.offsets.MonthBegin(1), end, freq="MS")
    rec = hist[hist.index > T - pd.DateOffset(years=3)]
    lcs = pd.Series(rec["lowcarbon"].groupby(rec.index.month).mean().reindex(months.month).values, index=months)
    if lcs.isna().any():
        return None
    sims, _ = F.simulate(mdl, months, lcs, n=400, seed=1)
    return pd.Series(np.percentile(sims, 50, axis=0), index=months)


def write(lake, df: pd.DataFrame) -> Path:
    p = Path(lake.root) / "outlook" / "accuracy.parquet"
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    return p
