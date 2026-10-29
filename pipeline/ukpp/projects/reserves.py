"""Country proved reserves (annual) -> daily step series.

Proved reserves are published once a year, so the daily series holds each
year-end figure from 31 Dec until the next one (fill_method='ffill'). The
correlation engine therefore treats reserves as slow-moving context, which is
what they are.

Input: any CSV in data/inbox/reserves/ with columns
    country (name or ISO3), year, oil_bn_bbl, gas_tcm   [, source]
Templates: Energy Institute Statistical Review (country sheets to 2020),
OPEC Annual Statistical Bulletin, EIA International (api.eia.gov/v2/international).
A tidy template is written to data/inbox/reserves/_template.csv on first run.
"""
from __future__ import annotations

import glob
from datetime import date
from pathlib import Path

import pandas as pd

from .. import registry
from ..runlog import log
from .normalise import continent_of, country_iso3

TEMPLATE = "country,year,oil_bn_bbl,gas_tcm,source\nUnited Kingdom,2020,2.5,0.18,EI_SR\nNorway,2020,7.9,1.43,EI_SR\n"


def load(lake, cfg, focus_only: bool = False) -> int:
    folder = cfg.inbox_dir / "reserves"
    folder.mkdir(parents=True, exist_ok=True)
    tpl = folder / "_template.csv"
    if not tpl.exists():
        tpl.write_text(TEMPLATE, encoding="utf-8")
    files = [f for f in sorted(glob.glob(str(folder / "*.csv"))) if not Path(f).name.startswith("_")]
    if not files:
        log.info("reserves: no CSV in inbox/reserves (see _template.csv) — skipping")
        return 0
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    df["iso3"] = df["country"].map(country_iso3)
    unknown = df[df["iso3"].isna()]["country"].unique()
    if len(unknown):
        log.warning("reserves: unmatched country names: %s", ", ".join(map(str, unknown[:20])))
    df = df.dropna(subset=["iso3"])
    df["continent"] = df["iso3"].map(continent_of)
    df["obs_date"] = pd.to_datetime(df["year"].astype(int).astype(str) + "-12-31")
    out = []
    for fuel, colname, unit in (("OIL", "oil_bn_bbl", "bn bbl"), ("GAS", "gas_tcm", "tcm")):
        if colname not in df:
            continue
        d = df.dropna(subset=[colname])
        levels = [d.assign(region=d["iso3"]),
                  d.dropna(subset=["continent"]).assign(region=lambda x: x["continent"]),
                  d.assign(region="GLOBAL")]
        for lv in levels:
            g = lv.groupby(["region", "obs_date"])[colname].sum().reset_index()
            for region, part in g.groupby("region"):
                if region not in ("GLOBAL",) and len(region) == 3 and cfg.focus_countries and focus_only \
                        and region not in cfg.focus_countries:
                    continue
                code = f"RES.PROVED.{fuel}.{region}"
                registry.define_series(code, f"Proved {fuel.lower()} reserves — {region}", "reserves", unit,
                                       "EI_SR", native_freq="A", region_code=region, agg_method="last",
                                       fill_method="ffill",
                                       description="Annual year-end proved reserves held constant until the next year.")
                out.append(pd.DataFrame({"series_code": code, "obs_date": part["obs_date"], "value": part[colname]}))
    if not out:
        return 0
    n = lake.write_daily(pd.concat(out, ignore_index=True), replace_series=True)
    log.info("reserves: %d annual points", n)
    return n
