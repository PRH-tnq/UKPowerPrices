"""Local parquet data lake — the pipeline's working store on the PC.

Layout (under paths.data_dir):
  daily/<category>.parquet     long format: series_code, obs_date, value, flag
  hh/<SERIES_CODE>/<year>.parquet  settlement_date, settlement_period, start_time_utc, value
  series.parquet               series definitions (merged across runs)
  projects/project.parquet, milestone.parquet, attribute.parquet
  state.json                   watermarks + list of series touched since last sync
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from . import registry

DAILY_COLS = ["series_code", "obs_date", "value", "flag"]


class Lake:
    def __init__(self, root: Path):
        self.root = Path(root)
        for sub in ("daily", "hh", "projects"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self._state_path = self.root / "state.json"

    # ---------------------------------------------------------------- state
    def state(self) -> dict:
        if self._state_path.exists():
            return json.loads(self._state_path.read_text(encoding="utf-8"))
        return {"touched": {}, "touched_projects": [], "watermarks": {}}

    def save_state(self, st: dict) -> None:
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=2, default=str), encoding="utf-8")
        tmp.replace(self._state_path)

    def watermark(self, key: str) -> date | None:
        v = self.state()["watermarks"].get(key)
        return date.fromisoformat(v) if v else None

    def set_watermark(self, key: str, d: date) -> None:
        st = self.state()
        st["watermarks"][key] = d.isoformat()
        self.save_state(st)

    def _touch(self, df: pd.DataFrame, replace: bool) -> None:
        """Record, per series, the earliest changed date (or full replacement)
        so `sync` sends only what changed."""
        st = self.state()
        touched = st.get("touched", {})
        mins = df.groupby("series_code")["obs_date"].min()
        for code, d in mins.items():
            prev = touched.get(code)
            if replace or (prev == "ALL"):
                touched[code] = "ALL"
            else:
                d = str(d)
                touched[code] = min(prev, d) if prev else d
        st["touched"] = touched
        self.save_state(st)

    def clear_touched(self) -> None:
        st = self.state()
        st["touched"] = {}
        st["touched_projects"] = []
        self.save_state(st)

    # ---------------------------------------------------------------- daily
    def write_daily(self, df: pd.DataFrame, replace_series: bool = False) -> int:
        """Upsert long-format rows. df needs series_code, obs_date, value [, flag].

        replace_series=True drops all existing rows of the series present in df
        first (used for step series that are rebuilt from scratch, e.g. capacity).
        """
        if df is None or df.empty:
            return 0
        df = df.copy()
        if "flag" not in df:
            df["flag"] = 0
        df["series_code"] = df["series_code"].str.upper()
        df["obs_date"] = pd.to_datetime(df["obs_date"]).dt.date
        df = df.dropna(subset=["value"])
        df = df[DAILY_COLS]
        written = 0
        for code in df["series_code"].unique():
            sd = registry.get(code)
            if sd is None:
                raise KeyError(f"series {code} written before define_series()")
        cats = {c: registry.get(c).category for c in df["series_code"].unique()}
        df["_cat"] = df["series_code"].map(cats)
        for cat, part in df.groupby("_cat"):
            part = part.drop(columns="_cat")
            path = self.root / "daily" / f"{cat}.parquet"
            if path.exists():
                old = pd.read_parquet(path)
                old["obs_date"] = pd.to_datetime(old["obs_date"]).dt.date
                if replace_series:
                    old = old[~old["series_code"].isin(part["series_code"].unique())]
                merged = pd.concat([old, part], ignore_index=True)
                merged = merged.drop_duplicates(["series_code", "obs_date"], keep="last")
            else:
                merged = part
            merged = merged.sort_values(["series_code", "obs_date"]).reset_index(drop=True)
            merged.to_parquet(path, index=False)
            written += len(part)
        self._touch(df, replace_series)
        return written

    def read_daily(self, codes=None, categories=None) -> pd.DataFrame:
        frames = []
        for path in sorted((self.root / "daily").glob("*.parquet")):
            if categories and path.stem not in categories:
                continue
            d = pd.read_parquet(path)
            if codes is not None:
                d = d[d["series_code"].isin([c.upper() for c in codes])]
            frames.append(d)
        if not frames:
            return pd.DataFrame(columns=DAILY_COLS)
        out = pd.concat(frames, ignore_index=True)
        out["obs_date"] = pd.to_datetime(out["obs_date"])
        return out

    def last_date(self, code: str) -> date | None:
        sd = registry.get(code)
        if sd is None:
            return None
        path = self.root / "daily" / f"{sd.category}.parquet"
        if not path.exists():
            return None
        d = pd.read_parquet(path, columns=["series_code", "obs_date"])
        d = d[d["series_code"] == sd.code]
        return None if d.empty else pd.to_datetime(d["obs_date"]).max().date()

    # ---------------------------------------------------------------- half-hourly
    def write_hh(self, code: str, df: pd.DataFrame) -> int:
        if df.empty:
            return 0
        df = df.copy()
        df["settlement_date"] = pd.to_datetime(df["settlement_date"]).dt.date
        df["year"] = pd.to_datetime(df["settlement_date"]).dt.year
        folder = self.root / "hh" / code.upper()
        folder.mkdir(parents=True, exist_ok=True)
        n = 0
        for year, part in df.groupby("year"):
            part = part.drop(columns="year")
            path = folder / f"{year}.parquet"
            if path.exists():
                old = pd.read_parquet(path)
                old["settlement_date"] = pd.to_datetime(old["settlement_date"]).dt.date
                part = pd.concat([old, part]).drop_duplicates(
                    ["settlement_date", "settlement_period"], keep="last")
            part.sort_values(["settlement_date", "settlement_period"]).to_parquet(path, index=False)
            n += len(part)
        return n

    def read_hh(self, code: str, years=None) -> pd.DataFrame:
        folder = self.root / "hh" / code.upper()
        if not folder.exists():
            return pd.DataFrame()
        files = sorted(folder.glob("*.parquet"))
        if years:
            files = [f for f in files if int(f.stem) in set(years)]
        if not files:
            return pd.DataFrame()
        return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)

    # ---------------------------------------------------------------- series defs
    def save_series_defs(self) -> pd.DataFrame:
        path = self.root / "series.parquet"
        new = pd.DataFrame([s.row() for s in registry.registered()])
        if path.exists():
            old = pd.read_parquet(path)
            new = pd.concat([old, new]).drop_duplicates("code", keep="last")
        new = new.reset_index(drop=True)
        new.to_parquet(path, index=False)
        return new

    def load_series_defs(self) -> pd.DataFrame:
        path = self.root / "series.parquet"
        return pd.read_parquet(path) if path.exists() else pd.DataFrame()

    def restore_registry(self) -> None:
        """Re-register series defined in earlier runs (e.g. capacity series)."""
        defs = self.load_series_defs()
        known = {s.code for s in registry.registered()}
        id_to_src = {v: k for k, v in registry.SOURCE_ID.items()}
        for r in defs.to_dict("records"):
            if r["code"] in known:
                continue
            registry.define_series(
                r["code"], r["name"], r["category"], r["unit"], id_to_src[int(r["source_id"])],
                native_freq=r.get("native_freq", "D"), region_code=r.get("region_code"),
                agg_method=r.get("agg_method", "mean"), fill_method=r.get("fill_method", "none"),
                is_target=int(r.get("is_target", 0) or 0), tags=r.get("tags"), description=r.get("description"))

    # ---------------------------------------------------------------- projects
    def write_projects(self, projects: pd.DataFrame, milestones: pd.DataFrame,
                       attributes: pd.DataFrame, source_code: str) -> None:
        """Replace all rows belonging to one source with a fresh load."""
        base = self.root / "projects"
        for name, df in (("project", projects), ("milestone", milestones), ("attribute", attributes)):
            path = base / f"{name}.parquet"
            df = df.copy()
            df["_src"] = source_code
            if path.exists():
                old = pd.read_parquet(path)
                old = old[old["_src"] != source_code]
                df = pd.concat([old, df], ignore_index=True)
            # parquet needs consistent types in object columns
            for c in df.columns:
                if df[c].dtype == object:
                    df[c] = df[c].where(df[c].isna(), df[c].astype(str))
            df.to_parquet(path, index=False)
        st = self.state()
        tp = set(st.get("touched_projects") or [])
        tp.add(source_code)
        st["touched_projects"] = sorted(tp)
        self.save_state(st)

    def read_projects(self):
        base = self.root / "projects"
        out = []
        for name in ("project", "milestone", "attribute"):
            path = base / f"{name}.parquet"
            out.append(pd.read_parquet(path) if path.exists() else pd.DataFrame())
        return tuple(out)
