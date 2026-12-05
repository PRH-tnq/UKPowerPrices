"""Derived daily series computed from series already in the lake."""
from __future__ import annotations

import pandas as pd

from ..runlog import log

THERM_TO_MWH = 0.0293071          # 1 therm = 29.3071 kWh
CCGT_EFF = 0.50
CO2_PER_MWH_E = 0.365             # tCO2 per MWh(e) for a 50% CCGT
# The series each derived series is built from. Also used by analysis/timing.py: a derived series is known only
# once its slowest input has been published (the gas SAP the day after the gas day), never earlier.
INPUTS = {"OIL.BRENT.GBP": ["OIL.BRENT", "FX.GBPUSD"], "UK.GAS.SAP.GBPMWH": ["UK.GAS.SAP"],
          "UK.POWER.SPARK.CLEAN": ["UK.POWER.MID.BASE", "UK.GAS.SAP", "UK.CARBON.UKA", "EU.CARBON.EUA",
                                   "FX.USDEUR", "FX.GBPUSD"]}


def _wide(lake, codes):
    d = lake.read_daily(codes=codes)
    if d.empty:
        return pd.DataFrame()
    w = d.pivot_table(index="obs_date", columns="series_code", values="value")
    full = pd.date_range(w.index.min(), w.index.max(), freq="D")
    return w.reindex(full).ffill(limit=5)   # markets closed at weekends


def build(lake) -> int:
    codes = ["OIL.BRENT", "FX.GBPUSD", "FX.USDEUR", "UK.GAS.SAP", "UK.POWER.MID.BASE",
             "UK.CARBON.UKA", "EU.CARBON.EUA"]
    w = _wide(lake, codes)
    if w.empty:
        return 0
    out = []
    if {"OIL.BRENT", "FX.GBPUSD"} <= set(w.columns):
        s = (w["OIL.BRENT"] / w["FX.GBPUSD"]).dropna()
        out.append(pd.DataFrame({"series_code": "OIL.BRENT.GBP", "obs_date": s.index, "value": s.values}))
    if "UK.GAS.SAP" in w.columns:
        gas = (w["UK.GAS.SAP"] / 100.0 / THERM_TO_MWH).dropna()      # p/therm -> GBP/MWh(th)
        out.append(pd.DataFrame({"series_code": "UK.GAS.SAP.GBPMWH", "obs_date": gas.index, "value": gas.values}))
        if "UK.POWER.MID.BASE" in w.columns:
            carbon = None
            if "UK.CARBON.UKA" in w.columns:
                carbon = w["UK.CARBON.UKA"]
            if "EU.CARBON.EUA" in w.columns and {"FX.USDEUR", "FX.GBPUSD"} <= set(w.columns):
                eua_gbp = w["EU.CARBON.EUA"] * w["FX.USDEUR"] / w["FX.GBPUSD"]
                carbon = eua_gbp if carbon is None else carbon.combine_first(eua_gbp)
            spark = w["UK.POWER.MID.BASE"] - (w["UK.GAS.SAP"] / 100.0 / THERM_TO_MWH) / CCGT_EFF
            if carbon is not None:
                spark = spark - CO2_PER_MWH_E * carbon
                spark = spark.dropna()
                out.append(pd.DataFrame({"series_code": "UK.POWER.SPARK.CLEAN", "obs_date": spark.index,
                                         "value": spark.values}))
    if not out:
        return 0
    # Never extend a derived series past the last real observation of its inputs: the 5-day
    # forward fill is for weekend gaps, not for running on after a source stops.
    last = lake.read_daily(codes=codes).groupby("series_code")["obs_date"].max()
    inputs = INPUTS
    trimmed = []
    for f in out:
        code = f["series_code"].iloc[0] if len(f) else None
        ends = [last[c] for c in inputs.get(code, []) if c in last.index]
        if ends:
            f = f[pd.to_datetime(f["obs_date"]) <= min(ends)]
        trimmed.append(f)
    n = lake.write_daily(pd.concat(trimmed, ignore_index=True), replace_series=True)
    log.info("derived: %d rows", n)
    return n
