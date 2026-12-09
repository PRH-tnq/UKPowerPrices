"""Command line entry point:  python -m ukpp <command> [options]

Typical first run (on the PC):
    python -m ukpp init                 # create folders, check config
    python -m ukpp probe                # confirm every API answers
    python -m ukpp fetch                # full price history (first run takes a few hours)
    python -m ukpp import-files         # manual CSVs (SAP, carbon, TTF, Ofgem cap)
    python -m ukpp load-projects        # REPD, GEM, EIA-860 files from data/inbox
    python -m ukpp dedup-projects       # list projects recorded twice (sync merges them)
    python -m ukpp rollup               # daily capacity series
    python -m ukpp derive               # derived series (Brent in GBP, spark spread)
    python -m ukpp correlate            # correlation scan vs UK power
    python -m ukpp sync                 # push to the Krystal database

Scheduled daily:  python -m ukpp daily   (see run_daily.bat)
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from datetime import date, timedelta

from . import registry, runlog
from .config import PROJECT_DIR, load_config
from .http import Http
from .lake import Lake

INBOX_README = {
    "repd": "Renewable Energy Planning Database CSV/XLSX from\nhttps://www.gov.uk/government/publications/renewable-energy-planning-database-quarterly-extract\n",
    "gem": "Global Energy Monitor tracker workbooks (.xlsx). Keep the tracker name in the filename\n(e.g. Global-Solar-Power-Tracker-July-2026.xlsx). Download pages: https://globalenergymonitor.org/\n",
    "eia860": "EIA-860 annual zip (or extracted 3_1_Generator_Y*.xlsx, 3_4_Energy_Storage_Y*.xlsx, 2___Plant_Y*.xlsx)\nhttps://www.eia.gov/electricity/data/eia860/\n",
    "reserves": "Country proved reserves CSV: country,year,oil_bn_bbl,gas_tcm[,source]. See _template.csv.\n",
    "ons": "ONS 'System Average Price (SAP) of gas' workbook(s):\nhttps://www.ons.gov.uk/economy/economicoutputandproductivity/output/datasets/systemaveragepricesapofgas\n",
    "manual": "Daily price CSVs described by [[manual_series]] blocks in config.toml\n(e.g. sap_history.csv, eua.csv, uka.csv, ttf.csv, ofgem_cap.csv).\n",
}


def _ctx(args):
    cfg = load_config(args.config)
    runlog.setup(cfg.reports_dir / "logs", verbose=args.verbose)
    lake = Lake(cfg.data_dir)
    lake.restore_registry()
    return cfg, lake, Http(cfg.cache_dir)


def cmd_init(args):
    cfg = load_config(args.config)
    for sub, text in INBOX_README.items():
        d = cfg.inbox_dir / sub
        d.mkdir(parents=True, exist_ok=True)
        (d / "README.txt").write_text(text, encoding="utf-8")
    print(f"data lake : {cfg.data_dir}\ninbox     : {cfg.inbox_dir}\nreports   : {cfg.reports_dir}")
    print(f"sync mode : {cfg.get('sync', 'mode')}")
    print(f"series    : {len(registry.registered())} defined; sources: {len(registry.SOURCES)}")
    print("OK — next: python -m ukpp probe")


def cmd_samples(args):
    from . import samples
    cfg = load_config(args.config)
    out = Path(cfg.data_dir).parent / "cache" / "samples"
    for line in samples.run(out):
        print(line)
    print(f"saved in {out}")


def cmd_probe(args):
    cfg, lake, http = _ctx(args)
    from .fetchers import elexon
    print("Elexon Insights:")
    for name, status, detail in elexon.probe(http, lake):
        print(f"  [{status:5}] {name}: {detail[:160]}")
    from .fetchers import agsi, desnz_eep, ec_generation, ecb, eia, elexon_fc, entsoe, lccc, nationalgas, neso, smart_energy, worldbank
    from .news import sources as news_sources
    for label, fn in (("EIA", lambda: eia.probe(http, cfg.get("api_keys", "eia", default=""))),
                      ("ECB FX", lambda: ecb.probe(http)),
                      ("World Bank", lambda: worldbank.probe(http, cfg)),
                      ("National Gas", lambda: nationalgas.probe(http, cfg)),
                      ("NESO demand", lambda: neso.probe(http)),
                      ("LCCC quarter-ahead", lambda: lccc.probe(http)),
                      ("Elexon forecasts", lambda: elexon_fc.probe(http)),
                      ("France nuclear (Energy-Charts)", lambda: ec_generation.probe(http)),
                      ("Smart Energy forwards", lambda: smart_energy.probe(http)),
                      ("DESNZ EEP", lambda: desnz_eep.probe(http)),
                      ("ENTSO-E", lambda: entsoe.probe(http, cfg.get("api_keys", "entsoe", default=""))),
                      ("GIE AGSI+", lambda: agsi.probe(http, cfg.get("api_keys", "gie", default=""))),
                      ("News web pages", lambda: news_sources.probe_web(http)),
                      ("GDELT news", lambda: news_sources.probe_gdelt(http))):
        try:
            status, detail = fn()
        except Exception as e:
            status, detail = "error", f"{type(e).__name__}: {str(e)[:200]}"
        print(f"{label}: [{status:5}] {detail}")
    try:
        js = http.get("https://archive-api.open-meteo.com/v1/archive",
                      params={"latitude": 51.5, "longitude": -0.1, "start_date": (date.today() - timedelta(days=30)).isoformat(),
                              "end_date": (date.today() - timedelta(days=29)).isoformat(), "hourly": "temperature_2m"})
        print(f"Open-Meteo: [ok   ] {len(js.get('hourly', {}).get('time', []))} hours")
    except Exception as e:
        print(f"Open-Meteo: [error] {e}")
    if cfg.get("sync", "mode") == "direct":
        try:
            from . import db
            from .config import db_target
            conn = db.connect(db_target(cfg))
            with conn.cursor() as cur:
                cur.execute("SELECT VERSION()")
                ver = cur.fetchone()[0]
            done = sorted(db.applied_versions(conn))
            conn.close()
            print(f"Database: [ok   ] MySQL/MariaDB {ver}; migrations applied: {', '.join(done) or 'none (run ukpp-local migrate)'}")
        except BaseException as e:
            print(f"Database: [error] {e}")
    if cfg.get("sync", "mode") == "https":
        try:
            from .sync import HttpsSink
            h = cfg.get("sync", "https", default={})
            HttpsSink(h.get("endpoint"), h.get("token"), verify=h.get("verify_tls", True)).close()
            print("Ingest endpoint: [ok   ]")
        except BaseException as e:
            print(f"Ingest endpoint: [error] {e}")


def cmd_fetch(args):
    cfg, lake, http = _ctx(args)
    from .fetchers import (agsi, desnz, ecb, eia, elexon, entsoe, fes, elexon_fc, fred, lccc, nationalgas, neso, ons, openmeteo,
                           openmeteo_fc, smart_energy, desnz_eep, worldbank, ec_generation)
    start = date.fromisoformat(args.since) if args.since else cfg.start_date
    end = date.today() - timedelta(days=1)
    pstart = max(start, cfg.uk_power_start)
    only = set(args.only.split(",")) if args.only else None
    key = cfg.get("api_keys", "eia", default="")

    def oil_gas():
        n = eia.fetch_benchmarks(http, lake, key, start)
        if n >= 0:
            return n
        runlog.log.info("EIA: no api key configured; trying FRED for Brent/WTI/Henry Hub")
        return fred.fetch(http, lake, start)

    jobs = [
        ("eia_benchmarks", registry.SOURCE_ID["EIA"], oil_gas),
        ("ecb_fx", registry.SOURCE_ID["ECB"], lambda: ecb.fetch(http, lake, start)),
        ("worldbank_monthly", registry.SOURCE_ID["WB_PINK"], lambda: worldbank.fetch(http, lake, cfg, start)),
        ("elexon_mid", 1, lambda: elexon.fetch_mid(http, lake, pstart, end)),
        ("elexon_fuelhh", 1, lambda: elexon.fetch_fuelhh(http, lake, max(pstart, date(2008, 11, 1)), end)),
        ("elexon_demand_temp", 1, lambda: elexon.fetch_demand_temp(http, lake, max(pstart, date(2009, 1, 1)), end)),
        ("elexon_system_prices", 1, lambda: elexon.fetch_system_prices(http, lake, pstart, end)),
        ("openmeteo", registry.SOURCE_ID["OPENMETEO"], lambda: openmeteo.fetch(http, lake, cfg, start, end)),
        ("openmeteo_forecast", registry.SOURCE_ID["OPENMETEO"], lambda: openmeteo_fc.fetch_forecast(http, lake, cfg)),
        ("openmeteo_leads", registry.SOURCE_ID["OPENMETEO"], lambda: openmeteo_fc.fetch_leads(http, lake, cfg)),
        ("eia_products", registry.SOURCE_ID["EIA"], lambda: eia.fetch_spot(http, lake, key, start)),
        ("nationalgas", registry.SOURCE_ID["NGT"], lambda: nationalgas.fetch(http, lake, cfg, start, end)),
        ("neso_demand", registry.SOURCE_ID["NESO"], lambda: neso.fetch(http, lake, start)),
        ("entsoe_prices", registry.SOURCE_ID["ENTSOE"],
         lambda: entsoe.fetch(http, lake, cfg.get("api_keys", "entsoe", default=""), start, date.today() + timedelta(days=1),
                              float(getattr(args, "eu_minutes", None) or cfg.get("energy_charts", "minutes", default=entsoe.EC_MINUTES)))),
        ("ons_cpi", registry.SOURCE_ID["ONS"], lambda: ons.fetch(http, lake)),
        ("desnz_solar", registry.SOURCE_ID["DESNZ"], lambda: desnz.fetch(http, lake)),
        ("neso_fes", registry.SOURCE_ID["NESO_FES"], lambda: fes.fetch(http, lake)),
        ("gie_storage", registry.SOURCE_ID["GIE_AGSI"],
         lambda: agsi.fetch(http, lake, cfg.get("api_keys", "gie", default=""), start, end)),
        ("lccc_forwards", registry.SOURCE_ID["LCCC"], lambda: lccc.fetch(http, lake)),
        ("elexon_forecasts", 1, lambda: elexon_fc.fetch(http, lake, end,
                                                        float(getattr(args, "elexon_fc_minutes", None) or
                                                              cfg.get("elexon", "forecast_minutes", default=elexon_fc.MINUTES)))),
        ("energy_charts_generation", registry.SOURCE_ID["ENERGY_CHARTS"],
         lambda: ec_generation.fetch(http, lake, end, float(cfg.get("energy_charts", "minutes", default=ec_generation.MINUTES)))),
        ("smart_energy", registry.SOURCE_ID["SMART_ENERGY"], lambda: smart_energy.fetch(http, lake, cfg)),
        ("desnz_eep", registry.SOURCE_ID["DESNZ_EEP"], lambda: desnz_eep.fetch(http, lake, cfg)),
    ]
    for name, sid, fn in jobs:
        if only and not any(name.startswith(o) for o in only):
            continue
        with runlog.job(name, sid) as j:
            j["rows"] += fn() or 0
    lake.save_series_defs()


def cmd_backfill_hh(args):
    """One-off: build the half-hourly history the long-term hourly model needs (Elexon wind / nuclear from 2018,
    NESO demand and embedded wind / solar). About 15-30 minutes; later daily fetches keep it up to date."""
    cfg, lake, http = _ctx(args)
    from .fetchers import elexon, neso
    since = date.fromisoformat(args.since) if args.since else elexon.HH_FROM
    end = date.today() - timedelta(days=1)
    with runlog.job("backfill_hh_elexon", 1) as j:
        j["rows"] += elexon.fetch_fuelhh(http, lake, since, end, force_since=since)
    with runlog.job("backfill_hh_neso", registry.SOURCE_ID["NESO"]) as j:
        j["rows"] += neso.fetch(http, lake, since)
    lake.save_series_defs()
    for code in ("UK.GEN.WIND.HH", "UK.GEN.NUCLEAR.HH", "UK.NESO.ND.HH", "UK.NESO.EMB_WIND.HH", "UK.NESO.EMB_SOLAR.HH"):
        d = lake.read_hh(code)
        print(f"{code:24s} {len(d):8d} half-hours" + (f"  {d['settlement_date'].min()} -> {d['settlement_date'].max()}" if len(d) else ""))


def cmd_import_files(args):
    cfg, lake, _ = _ctx(args)
    from .fetchers import files
    with runlog.job("import_manual", registry.SOURCE_ID["MANUAL"]) as j:
        j["rows"] += files.import_manual(lake, cfg)
    with runlog.job("import_ons_sap", registry.SOURCE_ID["NGT_SAP"]) as j:
        j["rows"] += files.import_ons_sap(lake, cfg)
    from .fetchers import worldbank_cmo
    with runlog.job("import_worldbank_cmo", registry.SOURCE_ID["WB_PINK"]) as j:
        j["rows"] += worldbank_cmo.import_inbox(lake, cfg)
    from .projects import dukes
    with runlog.job("import_dukes_5_11", registry.SOURCE_ID["DUKES"]) as j:
        j["rows"] += dukes.import_inbox(lake, cfg)
    from .fetchers import iea_weo
    with runlog.job("import_iea_weo", registry.SOURCE_ID["IEA_WEO"]) as j:
        j["rows"] += iea_weo.import_inbox(lake, cfg)
    lake.save_series_defs()


def cmd_load_projects(args):
    cfg, lake, _ = _ctx(args)
    from .projects import eia860, gem, repd
    only = set(args.only.split(",")) if args.only else None
    for name, mod, sid in (("repd", repd, registry.SOURCE_ID["REPD"]), ("gem", gem, None),
                           ("eia860", eia860, registry.SOURCE_ID["EIA860"])):
        if only and name not in only:
            continue
        with runlog.job(f"projects_{name}", sid) as j:
            j["rows"] += mod.load(lake, cfg) or 0


def cmd_dedup_projects(args):
    cfg, lake, _ = _ctx(args)
    from .projects import dedup
    with runlog.job("projects_dedup", registry.SOURCE_ID["DERIVED"]) as j:
        mp = dedup.run(lake, getattr(args, "report", None))
        j["rows"] += len(mp)
    if len(mp):
        print(f"{len(mp)} duplicate records fold into {mp['keep_id'].nunique()} projects; applied at the next sync")
        print(mp.groupby(["dup_src", "keep_src"]).size().sort_values(ascending=False).head(12).to_string())


def cmd_reserves(args):
    cfg, lake, _ = _ctx(args)
    from .projects import reserves
    with runlog.job("reserves", registry.SOURCE_ID["EI_SR"]) as j:
        j["rows"] += reserves.load(lake, cfg)
    lake.save_series_defs()


def cmd_rollup(args):
    cfg, lake, _ = _ctx(args)
    from .projects import rollup
    with runlog.job("capacity_rollup", registry.SOURCE_ID["DERIVED"]) as j:
        j["rows"] += rollup.build(lake, cfg)
    lake.save_series_defs()


def cmd_derive(args):
    cfg, lake, _ = _ctx(args)
    from .fetchers import derived
    with runlog.job("derived", registry.SOURCE_ID["DERIVED"]) as j:
        j["rows"] += derived.build(lake)
    lake.save_series_defs()


def cmd_correlate(args):
    cfg, lake, _ = _ctx(args)
    from .analysis import correlate
    with runlog.job("correlate", registry.SOURCE_ID["DERIVED"]) as j:
        out = correlate.run(cfg, lake, target=args.target, max_features=args.max_features)
        print(f"results: {out / 'top_correlations.csv'}")


def cmd_news(args):
    """Collect news (OilForecast archive, RSS, web pages, Guardian, GDELT), label it with the UKPP model, build daily features."""
    cfg, lake, http = _ctx(args)
    from .news import features, label, sources
    from .news.store import NewsStore
    store = NewsStore(lake.root)
    sid = registry.SOURCE_ID["NEWS"]
    g_since = None
    with runlog.job("news_collect", sid) as j:
        j["rows"] += sources.import_oilforecast(cfg, store)
        n, status = sources.fetch_rss(http, store)
        j["rows"] += n
        n_w, w_status, w_since = sources.fetch_web_pages(http, store)
        j["rows"] += n_w
        status.update(w_status)
        n_g, g_since = sources.fetch_guardian(http, cfg, store)
        j["rows"] += n_g
        try:                                          # a GDELT outage must not stop the rest of the news job
            n_d, d_since = sources.fetch_gdelt(http, store, minutes=getattr(args, "gdelt_minutes", 3.0))
            j["rows"] += n_d
            if d_since is not None:
                g_since = min(g_since, d_since) if g_since is not None else d_since
        except Exception as e:
            runlog.log.warning("news: GDELT failed: %s", str(e)[:200])
        if args.verbose:
            for k, v in status.items():
                runlog.log.info("  %-28s %s", k, v)
    if args.dry_run:
        label.label(cfg, store, limit=args.limit, dry_run=True)
        return
    has_key = bool(label.api_key(cfg))
    if not has_key:
        runlog.log.info("news: no Anthropic key found, so new articles are not labelled (see docs/FORECAST.md)")
    else:
        with runlog.job("news_label", sid) as j:
            since = None if args.label_all else (date.today() - timedelta(days=45))
            for first in (g_since, w_since):     # label a Guardian / GDELT backfill and older web-page articles too
                if since is not None and first is not None:
                    since = min(since, first)
            j["rows"] += label.label(cfg, store, limit=args.limit, since=since)
            if getattr(args, "relabel", False):
                j["rows"] += label.relabel(cfg, store, limit=args.limit)
    with runlog.job("news_features", sid) as j:
        j["rows"] += features.build(lake)
    lake.save_series_defs()


def cmd_forecast(args):
    cfg, lake, _ = _ctx(args)
    from .forecast import run as frun
    end = date.fromisoformat(args.to) if args.to else None
    out, fp = None, None
    with runlog.job("forecast", registry.SOURCE_ID["DERIVED"]) as j:
        out, fp = frun.run(cfg, lake, end=end, demand_growth=args.demand_growth)
        j["rows"] += len(fp)
    if fp is None:                                  # the failure is already in the log
        return
    from .forecast import ledger
    with runlog.job("forecast_ledger", registry.SOURCE_ID["DERIVED"]) as j:
        j["rows"] += len(ledger.build(cfg, lake))
    import pandas as pd
    to = pd.Timestamp(args.to) if args.to else pd.Timestamp.today() + pd.DateOffset(years=2)
    c = fp[(fp["scenario"] == "central") & (pd.to_datetime(fp["target_date"]) <= to)].copy()
    c["month"] = pd.to_datetime(c["target_date"]).dt.to_period("M")
    tab = c.groupby("month")[["p10", "p50", "p90"]].mean().round(0)
    print(f"\nCentral scenario, monthly average GBP/MWh (10% / median / 90%) to {to.date()}:")
    print(tab.to_string())
    print(f"\nAll scenarios and daily values: {out}")


def cmd_outlook(args):
    """Import new consultants' editions and the PESTEL workbook, compare every model, write the synthesis."""
    cfg, lake, _ = _ctx(args)
    from .outlook import run as orun
    with runlog.job("outlook", registry.SOURCE_ID["OUTLOOK"]) as j:
        out = orun.run(cfg, lake, force=getattr(args, "force", False))
        j["rows"] += len(out["synthesis"])
    m = out["meta"]
    for msg in m["messages"]:
        print("  " + msg)
    print(f"\nAll prices in real GBP of {m['ref_year']} (ONS CPI to {m['cpi_to'] or 'n/a'}, then {m['future_inflation']:.0%} a year).")
    c = out["central"].copy()
    names = dict(zip(out["models"]["code"], out["models"]["name"]))
    c.columns = [names.get(x, x).split(" (")[0][:18] for x in c.columns]
    syn = out["synthesis"].set_index("year")
    c["Synthesis"] = syn["synthesis"]
    c["UKPP vs others"] = (syn["deviation"] * 100).round(0).map(lambda v: f"{v:+.0f}%" if v == v else "")
    print(c.round(1).to_string())
    print("\n" + m["status"])


def cmd_pestel(args):
    """Map the news to PESTEL factors, re-weight them and re-score where the news has moved (before the forecast)."""
    cfg, lake, _ = _ctx(args)
    from .pestel import engine
    with runlog.job("pestel", registry.SOURCE_ID["NEWS"]) as j:
        out = engine.run(cfg, lake, force=getattr(args, "force", False))
        j["rows"] += int(out["meta"]["n_selected"])
    m = out["meta"]
    for msg in m["messages"]:
        print("  " + msg)
    print(m["summary"])
    t = out["items"]
    print(t[t["selected"] == 1].groupby("category")["name"].apply(lambda s: "; ".join(s.head(4))).to_string())


REFRESH_STEPS = [("fetch", "Downloading prices, weather, gas and grid data"),
                 ("import-files", "Importing files from the inbox"),
                 ("derive", "Calculating derived series"),
                 ("news", "Collecting and labelling news"),
                 ("pestel", "Updating the PESTEL analysis from the news"),
                 ("forecast", "Updating the forecast"),
                 ("outlook", "Comparing with consultants and the PESTEL model"),
                 ("sync", "Sending everything to the database")]


def _refresh_status_path(cfg):
    p = cfg.reports_dir.parent / "run" / "refresh_status.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def cmd_refresh(args):
    """Every data feed, news, forecast and sync in one go (the portal's Update button runs this).
    Progress is written to data/run/refresh_status.json for the portal to show."""
    import json
    import time as _t
    from datetime import datetime as _dt
    cfg = load_config(args.config)
    path = _refresh_status_path(cfg)
    now = lambda: int(_t.time())               # epoch seconds: the portal and the pipeline agree on these
    st = {"state": "running", "started_ts": now(), "updated_ts": now(), "finished_ts": None, "message": "",
          "steps": [{"name": n, "label": l, "status": "pending", "seconds": None} for n, l in REFRESH_STEPS]}
    if args.with_correlate:
        st["steps"].insert(4, {"name": "correlate", "label": "Re-running correlations and forecasting tests",
                               "status": "pending", "seconds": None})

    def save():
        st["updated_ts"] = now()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
        tmp.replace(path)

    save()
    args.only, args.since, args.full = None, None, False
    args.dry_run, args.label_all, args.limit = False, False, None
    args.to, args.demand_growth, args.force = None, None, False
    args.target, args.max_features = "UK.POWER.MID.BASE", None
    fns = {"fetch": cmd_fetch, "import-files": cmd_import_files, "derive": cmd_derive, "news": cmd_news,
           "correlate": cmd_correlate, "forecast": cmd_forecast, "outlook": cmd_outlook, "pestel": cmd_pestel, "sync": cmd_sync}
    failed = []
    for step in st["steps"]:
        step["status"] = "running"
        save()
        t0 = _t.time()
        n_jobs = len(runlog.entries())
        try:
            fns[step["name"]](args)
            # jobs record their own failures and carry on, so look at what this step's jobs reported
            done = runlog.entries().iloc[n_jobs:] if len(runlog.entries()) > n_jobs else None
            bad = done[done["status"] == "error"] if done is not None else None
            if bad is not None and len(bad):
                step["status"] = "warn"
                step["error"] = "; ".join(f"{r.job}: {str(r.message)[:160]}" for r in bad.itertuples())[:600]
            else:
                step["status"] = "ok"
        except BaseException as e:                 # keep going: one feed failing must not stop the rest
            step["status"] = "error"
            step["error"] = f"{type(e).__name__}: {str(e)[:300]}"
            failed.append(step["name"])
            runlog.log.exception("refresh: %s failed", step["name"])
        step["seconds"] = round(_t.time() - t0, 1)
        save()
    st["state"] = "error" if failed else "ok"
    st["finished_ts"] = now()
    warned = [x["name"] for x in st["steps"] if x["status"] == "warn"]
    st["message"] = (f"Finished with errors in: {', '.join(failed)} (details in data/reports/logs/pipeline.log)"
                     if failed else f"Updated; some jobs failed in: {', '.join(warned)}" if warned else "All feeds updated")
    try:                                           # a plain Update leaves the correlations as they were: say when they are due
        from .analysis import staleness
        due = staleness.check(cfg, Lake(cfg.data_dir))
        if due:
            note = f"Correlations out of date ({'; '.join(due['reasons'])}). Run: {staleness.COMMAND}"
            runlog.log.warning(note)
            print("\n*** " + note + "\n")
            st["message"] += ". Correlations out of date: run " + staleness.COMMAND
    except Exception as e:
        runlog.log.warning("refresh: correlation check failed: %s", e)
    save()
    if failed:
        sys.exit(1)


def cmd_sync(args):
    cfg, lake, _ = _ctx(args)
    from . import sync
    with runlog.job("sync", None) as j:
        stats = sync.run(cfg, lake, full=args.full)
        j["rows"] += sum(v for v in stats.values() if isinstance(v, int))
        for k, v in stats.items():
            runlog.log.info("  %-22s %s", k, v)


def cmd_migrate(args):
    cfg, _, _ = _ctx(args)
    from . import db
    from .config import db_target
    conn = db.connect(db_target(cfg))
    print("applied:", db.migrate(conn) or "nothing to do")


def cmd_export_reference(args):
    """Write db/seed/reference.sql (sources + regions) for phpMyAdmin import."""
    from .projects.normalise import region_rows
    def q(v):
        if v is None:
            return "NULL"
        if isinstance(v, (int, float)):
            return str(v)
        return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"
    lines = ["-- Generated by `python -m ukpp export-reference`. Safe to re-run.", "SET NAMES utf8mb4;"]
    cols = ["id", "code", "name", "publisher", "url", "licence", "attribution", "access_kind", "notes"]
    for s in registry.SOURCES:
        lines.append(f"REPLACE INTO source ({','.join(cols)}) VALUES ({','.join(q(s.get(c)) for c in cols)});")
    rcols = ["code", "name", "level", "parent_code", "iso2"]
    for r in region_rows():
        lines.append(f"REPLACE INTO region ({','.join(rcols)}) VALUES ({','.join(q(r.get(c)) for c in rcols)});")
    out = PROJECT_DIR / "db" / "seed" / "reference.sql"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out}")


def cmd_daily(args):
    """Daily schedule: prices -> files -> derived -> sync. Projects/correlation weekly (Mondays)."""
    args.only, args.since, args.full = None, None, False
    cmd_fetch(args)
    cmd_import_files(args)
    cmd_derive(args)
    args.dry_run, args.label_all, args.limit = False, False, None
    cmd_news(args)
    args.to, args.demand_growth = None, None
    try:
        args.force = False
        cmd_pestel(args)
    except Exception:                               # PESTEL must never stop the daily forecast
        runlog.log.exception("daily: pestel failed")
    cmd_forecast(args)
    try:
        args.force = False
        cmd_outlook(args)
    except Exception:                               # the outlook must never stop the daily run
        runlog.log.exception("daily: outlook failed")
    if date.today().weekday() == 0 or args.weekly:
        cmd_load_projects(args)
        cmd_reserves(args)
        cmd_rollup(args)
        args.target, args.max_features = "UK.POWER.MID.BASE", None
        cmd_correlate(args)
    cmd_sync(args)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ukpp", description="UK Power Prices data pipeline")
    ap.add_argument("--config", help="path to config.toml")
    ap.add_argument("-v", "--verbose", action="store_true")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("init").set_defaults(fn=cmd_init)
    sp.add_parser("probe").set_defaults(fn=cmd_probe)
    sp.add_parser("samples", help="save one copy of each new public source page to data/cache/samples").set_defaults(fn=cmd_samples)
    p = sp.add_parser("fetch"); p.add_argument("--only", help="comma list of job prefixes: eia,ecb,worldbank,elexon,elexon_mid,openmeteo")
    p.add_argument("--elexon-fc-minutes", type=float, default=None,
                   help="time budget for loading the history of Elexon's wind, demand and availability forecasts; default 10")
    p.add_argument("--eu-minutes", type=float, default=None,
                   help="time budget for European day-ahead prices from Energy-Charts (no ENTSO-E token); default 10")
    p.add_argument("--since", help="YYYY-MM-DD"); p.set_defaults(fn=cmd_fetch)
    sp.add_parser("import-files").set_defaults(fn=cmd_import_files)
    p = sp.add_parser("load-projects"); p.add_argument("--only", help="repd,gem,eia860"); p.set_defaults(fn=cmd_load_projects)
    p = sp.add_parser("dedup-projects", help="find projects recorded twice (merged at the next sync)")
    p.add_argument("--report", help="also write the merges to this CSV"); p.set_defaults(fn=cmd_dedup_projects)
    p = sp.add_parser("backfill-hh", help="one-off: half-hourly wind, nuclear, demand and solar history (hourly model)")
    p.add_argument("--since", help="YYYY-MM-DD (default 2018-01-01)"); p.set_defaults(fn=cmd_backfill_hh)
    sp.add_parser("reserves").set_defaults(fn=cmd_reserves)
    sp.add_parser("rollup").set_defaults(fn=cmd_rollup)
    sp.add_parser("derive").set_defaults(fn=cmd_derive)
    p = sp.add_parser("correlate"); p.add_argument("--target", default="UK.POWER.MID.BASE")
    p.add_argument("--max-features", type=int, default=None); p.set_defaults(fn=cmd_correlate)
    p = sp.add_parser("sync"); p.add_argument("--full", action="store_true"); p.set_defaults(fn=cmd_sync)
    p = sp.add_parser("news", help="collect news, label it with the UKPP model, build daily news features")
    p.add_argument("--gdelt-minutes", type=float, default=3.0,
                   help="time allowed for GDELT this run (default 3; 0 skips it; 90 to finish its backfill in one go)")
    p.add_argument("--label-all", action="store_true", help="label every unlabelled article (first run)")
    p.add_argument("--limit", type=int, help="label at most this many articles")
    p.add_argument("--dry-run", action="store_true", help="collect and show the labelling cost; no API calls")
    p.add_argument("--relabel", action="store_true",
                   help="relabel every article labelled by another model than [news] label_model (after a model change)")
    p.set_defaults(fn=cmd_news)
    p = sp.add_parser("refresh", help="update every feed, news and the forecast, then sync (the portal button)")
    p.add_argument("--with-correlate", action="store_true", help="also re-run the correlation scan (about 4 minutes)")
    p.set_defaults(fn=cmd_refresh)
    p = sp.add_parser("forecast", help="forecast GB baseload prices (hybrid model, five scenarios)")
    p.add_argument("--to", help="print the forecast to this date (YYYY-MM-DD); it always runs 10 years ahead")
    p.add_argument("--demand-growth", type=float, help="electricity demand growth per year (default 0.01)")
    p.set_defaults(fn=cmd_forecast)
    p = sp.add_parser("pestel", help="update the PESTEL analysis from the news (weights, factors, scores)")
    p.add_argument("--force", action="store_true", help="re-score every category now")
    p.set_defaults(fn=cmd_pestel)
    p = sp.add_parser("outlook", help="import consultants' forecasts and the PESTEL workbook; compare and synthesise")
    p.add_argument("--force", action="store_true", help="re-import every third-party file, changed or not")
    p.set_defaults(fn=cmd_outlook)
    sp.add_parser("migrate").set_defaults(fn=cmd_migrate)
    sp.add_parser("export-reference").set_defaults(fn=cmd_export_reference)
    p = sp.add_parser("daily"); p.add_argument("--weekly", action="store_true", help="force weekly jobs"); p.set_defaults(fn=cmd_daily)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
