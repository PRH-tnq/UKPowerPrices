"""Things only you can do, shown on the Overview and Forecast pages until they are done.

Each Update (in `ukpp outlook`) works out the list and stores it with the outlook metadata, so the portal shows it:

    worldbank_cmo     a new World Bank Commodity Markets Outlook is due (from 28 April and 28 October) and not loaded
    consultants       an Aurora / Cornwall Insight edition is older than outlook.max_age_months and no longer used
    forwards          the newest forward curve is older than forecast.forward_max_age_days, so it does not anchor gas
    api_keys          a free key that would add an input is missing (ENTSO-E, GIE)

A reminder clears itself when the condition is met; nothing has to be ticked off.
"""
from __future__ import annotations

from datetime import date

import pandas as pd


def collect(cfg, lake, today: date | None = None) -> list[dict]:
    from .fetchers import worldbank_cmo
    from .outlook.third_party import Store
    today = today or date.today()
    out = []
    r = worldbank_cmo.reminder(lake, today)
    if r:
        out.append({**r, "level": "action"})
    tp = Store(lake.root).read()
    if len(tp):
        tp = tp.assign(vintage=pd.to_datetime(tp["vintage"]))
        latest = tp.groupby("provider")["vintage"].max()
        max_age = float(cfg.get("outlook", "max_age_months", default=12))
        for prov in ("Aurora", "Cornwall Insight"):
            if prov in latest.index:
                age = (pd.Timestamp(today) - latest[prov]).days / 30.44
                if age > max_age:
                    out.append({"key": f"consultants:{prov}", "level": "info",
                                "title": f"{prov}: newer edition needed",
                                "message": f"The {prov} edition loaded is from {latest[prov]:%B %Y} ({age:.0f} months old), "
                                           f"so it no longer counts in the Synthesis or the gas path. Save the latest "
                                           f"edition in your Third Party folder and click Update all data."})
        fwd = latest[[p for p in latest.index if "forward" in p.lower()]]
        days = int(cfg.get("forecast", "forward_max_age_days", default=45))
        if len(fwd) and (pd.Timestamp(today) - fwd.max()).days > days:
            out.append({"key": "forwards", "level": "info", "title": "Forward prices out of date",
                        "message": f"The newest forward curve is from {fwd.max():%d %B %Y}, older than {days} days, so the "
                                   "gas path uses the forecasters' views instead. A fresh Bloomberg export in the Third "
                                   "Party folder would anchor it to the market."})
    keys = {"entsoe": "European day-ahead power prices (ENTSO-E token)", "gie": "EU gas storage (GIE AGSI+ key)"}
    for k, what in keys.items():
        if not cfg.get("api_keys", k, default=""):
            out.append({"key": f"api_keys:{k}", "level": "info", "title": f"Missing input: {what}",
                        "message": f"Add `{k} = \"...\"` under [api_keys] in pipeline\\config.toml (free; see docs/DATA_SOURCES.md)."})
    return out
