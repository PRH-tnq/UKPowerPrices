"""Is the correlation scan due a re-run?

`ukpp correlate` (correlations and forecasting tests) is not part of a plain Update, so its results age. It is due when:

    age          the last run is STALE_DAYS old or more (a few months of new data can shift the results)
    new series   series with enough data to be tested have arrived since it ran (a new source, such as
                 ENTSO-E, is never tested until the scan runs again)
    never run    there is no run at all

`reminder()` feeds the To-do box on the Overview and Forecast pages (reminders.py); `cmd_refresh` prints it too.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd

STALE_DAYS = 90
COMMAND = "python -m ukpp refresh --with-correlate"
MIN_OBS = 250                     # correlate.py's min_obs: series with less data are never tested
SHOW_NAMES = 4


def latest_run(cfg) -> tuple[Path, dict] | None:
    """The newest successful correlation scan written on this PC."""
    best = None
    for p in (cfg.reports_dir / "analysis").glob("*/run.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if m.get("kind") != "correlation_scan" or m.get("status") != "ok" or not m.get("started_at"):
            continue
        if best is None or m["started_at"] > best[1]["started_at"]:
            best = (p.parent, m)
    return best


def _considered(run_dir: Path, meta: dict) -> set[str] | None:
    """Codes the run tested or deliberately left out; None if that cannot be told."""
    if "features" in meta:                               # runs from 9 Dec 2026 list them
        return set(meta["features"]) | set(meta.get("excluded", []))
    p = run_dir / "correlation_result.parquet"            # older runs: what was tested, by series id
    if not p.exists():
        return None
    ids = set(pd.read_parquet(p, columns=["feature_series_id"])["feature_series_id"].unique())
    return {"__ids__"} | {str(i) for i in ids}


def new_series(lake, run_dir: Path, meta: dict, target: str) -> list[str]:
    """Series with at least MIN_OBS values that the run neither tested nor left out on purpose."""
    from .correlate import EXCLUDE_PREFIXES
    from ..ids import series_id
    seen = _considered(run_dir, meta)
    if seen is None:
        return []
    counts: dict[str, int] = {}
    for path in sorted((lake.root / "daily").glob("*.parquet")):
        vc = pd.read_parquet(path, columns=["series_code"])["series_code"].value_counts()
        for code, n in vc.items():
            counts[code] = counts.get(code, 0) + int(n)
    by_ids = "__ids__" in seen
    out = []
    for code, n in counts.items():
        if n < MIN_OBS or code == target or code.startswith(EXCLUDE_PREFIXES):
            continue
        key = str(series_id(code)) if by_ids else code
        if key not in seen:
            out.append(code)
    return sorted(out)


def check(cfg, lake, today: date | None = None, target: str = "UK.POWER.MID.BASE") -> dict | None:
    """None when the scan is up to date; otherwise {'age_days', 'new', 'reasons'}."""
    today = today or date.today()
    found = latest_run(cfg)
    if found is None:
        return {"age_days": None, "new": [], "reasons": ["no correlation scan has been run on this PC yet"]}
    run_dir, meta = found
    age = (today - datetime.strptime(meta["started_at"][:10], "%Y-%m-%d").date()).days
    reasons = []
    if age >= STALE_DAYS:
        reasons.append(f"the last scan is {age} days old (re-run at least every {STALE_DAYS} days)")
    new = new_series(lake, run_dir, meta, target)
    if new:
        lake.restore_registry()
        from .. import registry
        names = [(registry.get(c).name if registry.get(c) else c) for c in new]
        more = f" and {len(new) - SHOW_NAMES} more" if len(new) > SHOW_NAMES else ""
        reasons.append(f"{len(new)} series added since it ran {'has' if len(new) == 1 else 'have'} not been tested: "
                       + ", ".join(names[:SHOW_NAMES]) + more)
    if not reasons:
        return None
    return {"age_days": age, "new": new, "reasons": reasons}


def reminder(cfg, lake, today: date | None = None) -> dict | None:
    st = check(cfg, lake, today)
    if st is None:
        return None
    return {"key": "correlate", "level": "action", "title": "Re-run the correlations",
            "message": "The Drivers results and forecasting verdicts are out of date: " + "; ".join(st["reasons"])
                       + ". Update all data does not re-run them. In the pipeline folder, run:",
            "command": COMMAND}
