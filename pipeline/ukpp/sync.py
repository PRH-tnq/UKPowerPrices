"""Push the local lake to the hosted MySQL database.

Two interchangeable sinks:
  DirectSink — PyMySQL straight to the server (cPanel Remote MySQL, fixed IP)
  HttpsSink  — gzip JSON batches to the site's ingest endpoint (any IP)

Only what changed since the last successful sync is sent (lake state
'touched'); `--full` resends everything.
"""
from __future__ import annotations

import gzip
import json
import math
from datetime import date, datetime

import numpy as np
import pandas as pd

from . import db, registry
from .ids import series_id
from .projects.normalise import PROJECT_COLS, region_rows
from .runlog import log


def _jsonable(v):
    if v is None:
        return None
    if isinstance(v, (float, np.floating)):
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (pd.Timestamp, datetime)):
        return None if pd.isna(v) else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, date):
        return v.isoformat()
    if v is pd.NaT:
        return None
    return v


class DirectSink:
    def __init__(self, target):
        self.conn = db.connect(target)
        ran = db.migrate(self.conn)
        if ran:
            log.info("remote migrations applied: %s", ran)

    def _alive(self):
        # the merge of ~250,000 projects runs for minutes between queries; the server closes connections idle that
        # long ("Lost connection to MySQL server"), so check and reconnect before each write
        self.conn.ping(reconnect=True)

    def upsert(self, table, cols, rows, keys):
        self._alive()
        return db.upsert(self.conn, table, [dict(zip(cols, r)) for r in rows], cols, keys)

    def delete_in(self, table, col, values):
        self._alive()
        return db.delete_in(self.conn, table, col, values)

    def close(self):
        self.conn.close()


class HttpsSink:
    def __init__(self, endpoint: str, token: str, batch_rows: int = 2000, verify: bool = True):
        from .http import make_session
        if not token:
            raise SystemExit("sync.https.token is empty in config.toml")
        self.endpoint, self.batch, self.verify = endpoint, batch_rows, verify
        self.s = make_session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                               "Content-Encoding": "gzip"})
        st = self._post({"op": "status"})
        missing = st.get("missing_migrations") or []
        if missing:
            raise SystemExit(f"Server is missing migrations {missing}. Run cli/migrate.php on the server first.")
        log.info("server ok: db=%s, migrations=%s", st.get("db"), st.get("applied"))

    def _post(self, payload: dict) -> dict:
        body = gzip.compress(json.dumps(payload, default=_jsonable, allow_nan=False).encode("utf-8"))
        r = self.s.post(self.endpoint, data=body, timeout=180, verify=self.verify)
        try:
            js = r.json()
        except ValueError:
            raise RuntimeError(f"ingest HTTP {r.status_code}: {r.text[:300]}")
        if r.status_code != 200 or not js.get("ok"):
            raise RuntimeError(f"ingest error {r.status_code}: {js.get('error')}")
        return js

    def upsert(self, table, cols, rows, keys):
        n = 0
        for i in range(0, len(rows), self.batch):
            chunk = [[_jsonable(v) for v in r] for r in rows[i:i + self.batch]]
            n += int(self._post({"op": "upsert", "table": table, "cols": cols, "keys": keys,
                                 "rows": chunk}).get("rows", 0))
        return n

    def delete_in(self, table, col, values):
        n = 0
        vals = [_jsonable(v) for v in values]
        for i in range(0, len(vals), 1000):
            n += int(self._post({"op": "delete_in", "table": table, "col": col,
                                 "values": vals[i:i + 1000]}).get("rows", 0))
        return n

    def close(self):
        self.s.close()


def make_sink(cfg):
    mode = cfg.get("sync", "mode", default="https")
    if mode == "direct":
        from .config import db_target
        return DirectSink(db_target(cfg))
    h = cfg.get("sync", "https", default={})
    return HttpsSink(h.get("endpoint"), h.get("token"), int(h.get("batch_rows", 2000)), bool(h.get("verify_tls", True)))


def _rows(df: pd.DataFrame, cols: list[str]) -> list[list]:
    df = df.reindex(columns=cols)
    df = df.astype(object).where(pd.notna(df), None)
    return df.values.tolist()


# ---------------------------------------------------------------------- main
def run(cfg, lake, full: bool = False, analysis_dir=None) -> dict:
    lake.restore_registry()
    defs = lake.save_series_defs()
    st = lake.state()
    touched = st.get("touched", {})
    sink = make_sink(cfg)
    stats = {}
    new_offset = int(st.get("log_offset", 0))
    try:
        # reference data
        srcs = pd.DataFrame(registry.SOURCES)
        stats["source"] = sink.upsert("source", ["id", "code", "name", "publisher", "url", "licence", "attribution",
                                                 "access_kind", "notes"],
                                      _rows(srcs, ["id", "code", "name", "publisher", "url", "licence",
                                                   "attribution", "access_kind", "notes"]), ["id"])
        regions = pd.DataFrame(region_rows())
        projects, milestones, attributes = lake.read_projects()
        # corrections on top of the sources (projects/corrections.py): UK nation, net nuclear capacity
        from .projects import corrections
        if not projects.empty:
            projects, attributes = corrections.prepare(projects, attributes)
        if not projects.empty:
            subs = projects.dropna(subset=["subregion_code"]).drop_duplicates("subregion_code")
            if len(subs):
                sub_rows = pd.DataFrame({"code": subs["subregion_code"],
                                         "name": subs["subregion_code"].str.split(":").str[-1].str.replace("_", " ").str.title(),
                                         "level": "subregion", "parent_code": subs["region_code"], "iso2": None})
                regions = pd.concat([regions, sub_rows], ignore_index=True)
        rcols = ["code", "name", "level", "parent_code", "iso2"]
        stats["region"] = sink.upsert("region", rcols, _rows(regions.drop_duplicates("code"), rcols), ["code"])

        # series with coverage stats
        obs = lake.read_daily()
        cov = obs.groupby("series_code").agg(first_date=("obs_date", "min"), last_date=("obs_date", "max"),
                                             n_obs=("value", "size")).reset_index()
        defs = defs.merge(cov, left_on="code", right_on="series_code", how="left")
        for c in ("first_date", "last_date"):
            defs[c] = pd.to_datetime(defs[c]).dt.date
        scols = ["id", "code", "name", "category", "unit", "native_freq", "region_code", "source_id", "agg_method",
                 "fill_method", "is_target", "tags", "description", "first_date", "last_date", "n_obs"]
        stats["series"] = sink.upsert("series", scols, _rows(defs, scols), ["id"])

        # observations: changed rows only (or everything with --full)
        if full:
            send = obs
            replace_codes = list(obs["series_code"].unique())
        else:
            parts, replace_codes = [], []
            for code, since in touched.items():
                part = obs[obs["series_code"] == code]
                if since == "ALL":
                    replace_codes.append(code)
                else:
                    part = part[part["obs_date"] >= pd.Timestamp(since)]
                parts.append(part)
            send = pd.concat(parts, ignore_index=True) if parts else obs.iloc[0:0]
        if replace_codes:
            # step series rebuilt from scratch: remove stale change-points first
            stats["obs_deleted"] = sink.delete_in("observation_daily", "series_id",
                                                  [series_id(c) for c in replace_codes])
        send = send.assign(series_id=send["series_code"].map(series_id),
                           obs_date=send["obs_date"].dt.date, flag=send["flag"].fillna(0).astype(int))
        stats["observation_daily"] = sink.upsert("observation_daily", ["series_id", "obs_date", "value", "flag"],
                                                 _rows(send, ["series_id", "obs_date", "value", "flag"]),
                                                 ["series_id", "obs_date"])

        # half-hourly (optional — large)
        if cfg.get("sync", "sync_half_hourly", default=False):
            since = touched.get("UK.POWER.MID.BASE")
            if full or since:
                hh = lake.read_hh("UK.POWER.MID.HH")
                if not hh.empty:
                    if not full and since != "ALL":
                        hh = hh[pd.to_datetime(hh["settlement_date"]) >= pd.Timestamp(since)]
                    hh["series_id"] = series_id("UK.POWER.MID.HH")
                    hcols = ["series_id", "settlement_date", "settlement_period", "start_time_utc", "value"]
                    stats["observation_hh"] = sink.upsert("observation_hh", hcols, _rows(hh, hcols),
                                                          hcols[:3])

        # projects: replace each touched source wholesale
        src_touched = list(projects["_src"].unique()) if (full and not projects.empty) else \
            (st.get("touched_projects") or [])
        if not projects.empty and st.get("project_corrections") != corrections.VERSION:
            # corrections changed since the last sync: resend every source with UK records
            src_touched = sorted(set(src_touched) | set(projects.loc[projects["country_iso3"] == "GBR", "_src"]))
        dedup_new = None
        old_path = lake.root / "projects" / "dedup_synced.parquet"
        if (src_touched or not old_path.exists()) and not projects.empty:
            # merge records that are the same project (dedup.py); resend every source on either side of a
            # merge that involves a touched source, or of a merge that has appeared or gone since the last sync
            from .projects import dedup
            dedup_new = dedup.find_duplicates(projects, milestones)
            dedup_old = pd.read_parquet(old_path) if old_path.exists() else pd.DataFrame(columns=dedup.MAP_COLS)
            src_touched = sorted(dedup.affected_sources(set(src_touched), dedup_new, dedup_old))
            projects, milestones, attributes = dedup.apply(projects, milestones, attributes, dedup_new, registry.SOURCE_ID)
            stats["project_merged"] = len(dedup_new)
            ids = [registry.SOURCE_ID[s] for s in src_touched if s in registry.SOURCE_ID]
            stats["project_deleted"] = sink.delete_in("project", "primary_source_id", ids)
            p = projects[projects["_src"].isin(src_touched)]
            pids = set(p["id"].astype("int64"))
            m = milestones[milestones["project_id"].astype("int64").isin(pids)] if not milestones.empty else milestones
            a = attributes[attributes["project_id"].astype("int64").isin(pids)] if not attributes.empty else attributes
            for c in ("latitude", "longitude"):
                p[c] = pd.to_numeric(p[c], errors="coerce")
            pcols = PROJECT_COLS + ["uk_nation"]
            stats["project"] = sink.upsert("project", pcols, _rows(p, pcols), ["id"])
            mcols = ["project_id", "milestone", "source_id", "event_date", "date_precision", "is_estimate", "note"]
            if not m.empty:
                m = m.assign(event_date=pd.to_datetime(m["event_date"]).dt.date)
                stats["project_milestone"] = sink.upsert("project_milestone", mcols, _rows(m, mcols), mcols[:3])
            acols = ["project_id", "attr_key", "source_id", "value_text", "value_num", "unit"]
            if not a.empty:
                stats["project_attribute"] = sink.upsert("project_attribute", acols, _rows(a, acols), acols[:3])

        # analysis results written by `ukpp correlate`
        pending = st.get("pending_analysis") or []
        if full:
            pending = sorted(str(p.parent) for p in (cfg.reports_dir / "analysis").glob("*/run.json"))
        if full:
            pending += sorted(str(p.parent) for p in (cfg.reports_dir / "forecast").glob("*/run.json"))
        for run_dir in pending:
            stats.update(_sync_analysis(sink, run_dir))
        stats.update(_prune_forecasts(cfg, sink, lake))

        # labelled news (relevant items only), new since the last sync
        stats.update(_sync_news(sink, lake, full))
        stats.update(_sync_outlook(sink, lake, full))
        stats.update(_sync_pestel(sink, lake))
        stats.update(_sync_ledger(sink, lake, full))
        stats.update(_sync_iea(sink, lake, full))

        # job log (every job from every run since the last sync)
        from . import runlog
        offset = 0 if full else int(st.get("log_offset", 0))
        ent, new_offset = runlog.unsynced_entries(offset)
        if not ent.empty:
            lcols = ["run_uid", "job", "source_id", "started_at", "finished_at", "status", "rows_written", "message"]
            ent = ent.drop_duplicates(["run_uid", "job"], keep="last")
            stats["ingest_log"] = sink.upsert("ingest_log", lcols, _rows(ent, lcols), ["run_uid", "job"])
    finally:
        sink.close()

    if dedup_new is not None:                       # the merges the database now reflects
        dedup_new.to_parquet(lake.root / "projects" / "dedup_synced.parquet", index=False)
    st = lake.state()
    if dedup_new is not None:
        from .projects import corrections
        st["project_corrections"] = corrections.VERSION
    st["touched"] = {}
    st["touched_projects"] = []
    st["pending_analysis"] = []
    st["last_sync"] = datetime.utcnow().isoformat(timespec="seconds")
    st["log_offset"] = new_offset
    lake.save_state(st)
    return stats


def _sync_analysis(sink, run_dir) -> dict:
    from pathlib import Path
    d = Path(run_dir)
    out = {}
    if not (d / "run.json").exists():
        return out
    meta = json.loads((d / "run.json").read_text(encoding="utf-8"))
    rcols = ["id", "run_uid", "kind", "target_series_id", "params_json", "started_at", "finished_at", "status", "summary"]
    sink.upsert("analysis_run", rcols, [[meta.get(c) for c in rcols]], ["id"])
    for table, keys in (("correlation_result", ["run_id", "feature_series_id", "transform", "lag_days", "window_code"]),
                        ("correlation_rolling", ["run_id", "feature_series_id", "transform", "lag_days", "obs_date"]),
                        ("granger_result", ["run_id", "feature_series_id"]),
                        ("forecast_point", ["run_id", "scenario", "target_date"]),
                        ("forecast_skill", ["run_id", "model", "horizon_days"]),
                        ("forecast_driver", ["run_id", "scenario", "month"]),
                        ("forecast_hindcast", ["run_id", "model", "h", "target_date"])):
        f = d / f"{table}.parquet"
        if f.exists():
            df = pd.read_parquet(f)
            for c in ("obs_date", "target_date", "month"):
                if c in df:
                    df[c] = pd.to_datetime(df[c]).dt.date
            out[table] = sink.upsert(table, list(df.columns), _rows(df, list(df.columns)), keys)
    return out


KEEP_FORECAST_RUNS = 10


def _prune_forecasts(cfg, sink, lake) -> dict:
    """Keep the newest forecast runs in the database (each holds ~17,000 daily points); older ones are deleted
    there (their rows cascade) but stay on disk under reports/forecast."""
    runs = []
    for p in (cfg.reports_dir / "forecast").glob("*/run.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
            runs.append((m.get("started_at", ""), int(m["id"])))
        except Exception:
            continue
    old = [rid for _, rid in sorted(runs)[:-KEEP_FORECAST_RUNS]]
    if not old:
        return {}
    return {"forecast_runs_pruned": sink.delete_in("analysis_run", "id", old)}


def _sync_ledger(sink, lake, full: bool) -> dict:
    """The forecast ledger (forecast/ledger.py): small, so resent whole whenever it was rebuilt."""
    st = lake.state()
    path = lake.root / "ledger" / "forecast_ledger.parquet"
    if not path.exists() or not (full or st.get("ledger_pending")):
        return {}
    d = pd.read_parquet(path)
    out = {}
    if len(d):
        cols = ["run_id", "as_of", "scenario", "bucket", "bucket_order", "n", "mae", "bias", "coverage", "mae_naive"]
        d = d.assign(as_of=pd.to_datetime(d["as_of"]).dt.date)
        out["forecast_ledger"] = sink.upsert("forecast_ledger", cols, _rows(d, cols), ["run_id", "scenario", "bucket"])
    hp = lake.root / "ledger" / "forecast_hit.parquet"
    if hp.exists():
        hd = pd.read_parquet(hp)
        if len(hd):
            hcols = ["run_id", "as_of", "h", "target_date", "p10", "p50", "p90", "actual", "naive"]
            hd = hd.assign(as_of=pd.to_datetime(hd["as_of"]).dt.date, target_date=pd.to_datetime(hd["target_date"]).dt.date)
            out["forecast_hit"] = sink.upsert("forecast_hit", hcols, _rows(hd, hcols), ["run_id", "h"])
    ap = lake.root / "outlook" / "accuracy.parquet"
    if ap.exists():
        ad = pd.read_parquet(ap)
        if len(ad):
            acols = ["provider", "vintage", "period_start", "granularity", "months_ahead", "forecast", "ukpp", "actual",
                     "ref_year"]
            ad = ad.assign(vintage=pd.to_datetime(ad["vintage"]).dt.date, period_start=pd.to_datetime(ad["period_start"]).dt.date)
            ad = ad.astype(object).where(ad.notna(), None)
            out["outlook_accuracy"] = sink.upsert("outlook_accuracy", acols, _rows(ad, acols),
                                                  ["provider", "vintage", "period_start", "granularity"])
    st = lake.state()
    st["ledger_pending"] = False
    lake.save_state(st)
    return out


def _sync_news(sink, lake, full: bool) -> dict:
    from .news.store import NewsStore
    store = NewsStore(lake.root)
    if not store.l_path.exists():
        return {}
    df = store.labelled()
    df = df[df["relevance"].astype(int) >= 1]
    st = lake.state()
    since = st.get("news_synced_at")
    if since and not full:
        df = df[pd.to_datetime(df["labelled_at"]) > pd.Timestamp(since)]
    if df.empty:
        return {}
    df = df.assign(pub_date=pd.to_datetime(df["pub_date"]).dt.date, title=df["title"].str.slice(0, 500),
                   url=df["url"].fillna("").str.slice(0, 1000), source=df["source"].fillna("").str.slice(0, 120),
                   reasoning=df["reasoning"].fillna("").str.slice(0, 400))
    cols = ["uid", "pub_date", "title", "source", "url", "category", "direction", "magnitude", "confidence",
            "relevance", "horizon", "reasoning"]
    n = sink.upsert("news_item", cols, _rows(df, cols), ["uid"])
    st = lake.state()
    st["news_synced_at"] = str(pd.to_datetime(df["labelled_at"]).max())
    lake.save_state(st)
    return {"news_item": n}


def _sync_outlook(sink, lake, full: bool) -> dict:
    """Replace the outlook tables with the latest `ukpp outlook` results (a few thousand rows)."""
    from pathlib import Path
    st = lake.state()
    d = Path(lake.root) / "outlook"
    if not (st.get("outlook_pending") or full) or not (d / "meta.json").exists():
        return {}
    out = {}
    models = pd.read_parquet(d / "models.parquet")
    for c in ("vintage",):
        models[c] = pd.to_datetime(models[c]).dt.date
    models = models.astype(object).where(models.notna(), None)
    old = [c for c in st.get("outlook_synced_codes", []) if c not in set(models["code"])]
    if old:
        out["outlook_value_deleted"] = sink.delete_in("outlook_value", "model_code", old)
        sink.delete_in("outlook_model", "code", old)
    mcols = ["code", "name", "kind", "provider", "vintage", "basis", "in_synthesis", "latest", "stale", "source_file", "notes"]
    for c in mcols:
        if c not in models:
            models[c] = 0 if c in ("stale",) else None
    out["outlook_model"] = sink.upsert("outlook_model", mcols, _rows(models, mcols), ["code"])
    v = pd.read_parquet(d / "values.parquet")
    v["period_start"] = pd.to_datetime(v["period_start"]).dt.date
    sink.delete_in("outlook_value", "model_code", models["code"].tolist())
    vcols = ["model_code", "scenario", "period_start", "granularity", "value_raw", "value_real"]
    out["outlook_value"] = sink.upsert("outlook_value", vcols, _rows(v, vcols),
                                       ["model_code", "scenario", "period_start", "granularity"])
    syn = pd.read_parquet(d / "synthesis.parquet")
    scols = ["year", "synthesis", "low", "high", "n_models", "ukpp", "median_others", "deviation", "diverges", "actual_to_date"]
    for c in scols:
        if c not in syn:
            syn[c] = None
    syn["diverges"] = syn["diverges"].astype(int)
    sink.delete_in("outlook_synthesis", "year", list(range(2000, 2101)))
    out["outlook_synthesis"] = sink.upsert("outlook_synthesis", scols, _rows(syn, scols), ["year"])
    meta = (d / "meta.json").read_text(encoding="utf-8")
    sink.upsert("outlook_meta", ["k", "v"], [["latest", meta]], ["k"])
    for name, keys in (("pestel_factor", ["category", "factor_no", "year"]), ("pestel_effect", ["year", "category"])):
        f = d / f"{name}.parquet"
        if not f.exists():          # the workbook's standalone view was retired (6 Dec 2026): clear its old rows
            out[name + "_cleared"] = sink.delete_in(name, "category", ["Political", "Economic", "Social", "Technological",
                                                                        "Environmental", "Legal"])
        else:
            df = pd.read_parquet(f)
            cols = [c for c in df.columns if c in {"pestel_factor": ["category", "factor_no", "year", "factor", "trend", "lower",
                    "likely", "upper", "weight", "captured_by"], "pestel_effect": ["year", "category", "effect", "share"]}[name]]
            sink.delete_in(name, "category", sorted(df["category"].unique()))
            out[name] = sink.upsert(name, cols, _rows(df, cols), keys)
    st = lake.state()
    st["outlook_pending"] = False
    st["outlook_synced_codes"] = models["code"].tolist()
    lake.save_state(st)
    return out


KEEP_PESTEL_RUNS = 10


def _sync_iea(sink, lake, full: bool) -> dict:
    """Replace the IEA World Energy Outlook table when a new file was imported (about 400 rows)."""
    from .fetchers import iea_weo
    st = lake.state()
    t = iea_weo.read(lake)
    if t.empty or not (st.get("iea_weo_pending") or full):
        return {}
    cols = iea_weo.COLUMNS
    sink.delete_in("iea_weo", "scenario", ["CPS", "STEPS", "NZE"])
    n = sink.upsert("iea_weo", cols, _rows(t, cols), ["scenario", "item", "year"])
    st = lake.state()
    st["iea_weo_pending"] = False
    lake.save_state(st)
    return {"iea_weo": n}


def _sync_pestel(sink, lake) -> dict:
    """Send each new PESTEL run (ukpp pestel) and keep the newest KEEP_PESTEL_RUNS in the database."""
    from pathlib import Path
    from .ids import series_id
    st = lake.state()
    pend = st.get("pestel_pending", [])
    out = {}
    for run_dir in pend:
        d = Path(run_dir)
        if not (d / "run.json").exists():
            continue
        meta = json.loads((d / "run.json").read_text(encoding="utf-8"))
        rid = series_id(meta["run_uid"])
        sink.upsert("pestel_run", ["id", "run_uid", "created_at", "as_of", "method", "n_selected", "n_articles", "summary", "meta_json"],
                    [[rid, meta["run_uid"], meta["created_at"], meta["as_of"], meta["method"], meta["n_selected"],
                      meta["n_articles"], meta["summary"][:1000], json.dumps(meta, default=str)]], ["id"])
        items = pd.read_parquet(d / "items.parquet").rename(columns={"key": "item_key"})
        items["kind"] = items["kind_scored"].where(items["kind_scored"].notna() & (items["selected"] == 1), items["kind"])
        items = items.assign(run_id=rid, rationale=items["rationale"].fillna("").str.slice(0, 600),
                             covers=items["covers"].astype(object).where(items["covers"].notna(), None))
        icols = ["run_id", "item_key", "category", "name", "kind", "origin", "covers", "selected", "rank_no", "weight",
                 "credibility", "loudness", "n_articles", "net_effect", "share", "n_items", "confidence", "scored_by",
                 "rationale", "top_news"]
        items = items.astype(object).where(items.notna(), None)
        out["pestel_item"] = out.get("pestel_item", 0) + sink.upsert("pestel_item", icols, _rows(items, icols), ["run_id", "item_key"])
        for table, f, cols, keys in (
                ("pestel_score", "scores", ["run_id", "item_key", "year", "lower", "likely", "upper"], ["run_id", "item_key", "year"]),
                ("pestel_cat_year", "cat_year", ["run_id", "category", "year", "lower", "likely", "upper", "n_items", "share"],
                 ["run_id", "category", "year"]),
                ("pestel_total", "totals", ["run_id", "year", "adj", "band_up", "band_down"], ["run_id", "year"])):
            df = pd.read_parquet(d / f"{f}.parquet").rename(columns={"key": "item_key"}).assign(run_id=rid)
            out[table] = out.get(table, 0) + sink.upsert(table, cols, _rows(df, cols), keys)
    runs = []
    for p in (Path(lake.root) / "pestel" / "runs").glob("*/run.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
            runs.append((m["created_at"], series_id(m["run_uid"])))
        except Exception:
            continue
    old = [rid for _, rid in sorted(runs)[:-KEEP_PESTEL_RUNS]]
    if old:
        out["pestel_run_deleted"] = sink.delete_in("pestel_run", "id", old)
    st = lake.state()
    st["pestel_pending"] = []
    lake.save_state(st)
    return out
