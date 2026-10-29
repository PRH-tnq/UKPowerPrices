"""Derived daily series computed from series already in the lake."""
from __future__ import annotations

import pandas as pd

from ..runlog import log

THERM_TO_MWH = 0.0293071          # 1 therm = 29.3071 kWh
CCGT_EFF = 0.50
CO2_PER_MWH_E = 0.365             # tCO2 per MWh(e) for a 50% CCGT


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
    n = lake.write_daily(pd.concat(out, ignore_index=True))
    log.info("derived: %d rows", n)
    return n
