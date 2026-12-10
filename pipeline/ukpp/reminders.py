"""Things only you can do, shown on the Overview and Forecast pages until they are done.

Each Update (in `ukpp outlook`) works out the list and stores it with the outlook metadata, so the portal shows it:

    worldbank_cmo     a new World Bank Commodity Markets Outlook is due (from 28 April and 28 October) and not loaded
    dukes_5_11        a new DUKES power station list is due (from 1 August) and not loaded
    iea_weo           a new IEA World Energy Outlook dataset is due (from 15 November), once one has been loaded
    consultants       an Aurora / Cornwall Insight edition is older than outlook.max_age_months and no longer used
    forwards          the newest forward curve is older than forecast.forward_max_age_days, so it does not anchor gas
    synthesis_outside the Synthesis has no current outside forecast (all older than outlook.max_age_months)
    api_keys          a free key that would add an input is missing (ENTSO-E, GIE)
    correlate         the correlation scan is 90+ days old or new series have not been tested (analysis/staleness.py);
                      carries a `command` to run, which the portal shows

A reminder clears itself when the condition is met; nothing has to be ticked off.
"""
from __future__ import annotations

from datetime import date

import pandas as pd


def collect(cfg, lake, today: date | None = None, synthesis_included: list | None = None) -> list[dict]:
    from .fetchers import worldbank_cmo
    from .outlook.third_party import Store
    today = today or date.today()
    out = []
    from .analysis import staleness
    try:                                          # a broken check must not hide the other reminders
        r = staleness.reminder(cfg, lake, today) if hasattr(cfg, "reports_dir") else None
    except Exception as e:
        from .runlog import log
        log.warning("reminders: correlation check failed: %s", e)
        r = None
    if r:
        out.append(r)
    r = worldbank_cmo.reminder(lake, today)
    if r:
        out.append({**r, "level": "action"})
    from .projects import dukes
    r = dukes.reminder(lake, today)
    if r:
        out.append({**r, "level": "action"})
    from .fetchers import iea_weo
    r = iea_weo.reminder(lake, today)
    if r:
        out.append({**r, "level": "info"})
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
                                           f"edition in data\\inbox\\third_party and click Update all data."})
        fwd = latest[[p for p in latest.index if "forward" in p.lower()]]
        days = int(cfg.get("forecast", "forward_max_age_days", default=45))
        if len(fwd) and (pd.Timestamp(today) - fwd.max()).days > days:
            out.append({"key": "forwards", "level": "info", "title": "Forward prices out of date",
                        "message": f"The newest forward curve is from {fwd.max():%d-%m-%Y}, older than {days} days, so the "
                                   "gas path uses the forecasters' views instead. The Smart Energy market desk is read "
                                   "every update; check its line in python -m ukpp probe, or save a fresh Bloomberg "
                                   "export in data\\inbox\\third_party."})
    if synthesis_included is not None and not [c for c in synthesis_included if not str(c).startswith("UKPP")]:
        mx = cfg.get("outlook", "max_age_months", default=12)
        out.append({"key": "synthesis_outside", "level": "action", "title": "No outside forecasts in the Synthesis",
                    "message": f"Every outside forecast is more than {mx} months old, so the Synthesis would be UKPP "
                               "alone and is not drawn. Save newer Aurora, Cornwall Insight or Bloomberg files in "
                               "data\\inbox\\third_party and click Update all data (the DESNZ, LCCC and Smart Energy "
                               "views are fetched automatically)."})
    keys = {"entsoe": "European day-ahead power prices (ENTSO-E token)", "gie": "EU gas storage (GIE AGSI+ key)"}
    for k, what in keys.items():
        if not cfg.get("api_keys", k, default=""):
            out.append({"key": f"api_keys:{k}", "level": "info", "title": f"Missing input: {what}",
                        "message": f"Add `{k} = \"...\"` under [api_keys] in pipeline\\config.toml (free; see docs/DATA_SOURCES.md)."})
    return out
