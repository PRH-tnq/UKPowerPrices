"""Configuration loading. config.toml lives beside this package's parent folder."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

try:  # Python 3.11+
    import tomllib  # type: ignore
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore

PIPELINE_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = PIPELINE_DIR.parent


@dataclass
class Config:
    raw: dict
    data_dir: Path
    inbox_dir: Path
    cache_dir: Path
    reports_dir: Path
    start_date: date
    uk_power_start: date
    focus_countries: list[str] = field(default_factory=list)
    baseline_date: date = date(1995, 1, 1)

    def get(self, *keys, default=None):
        node = self.raw
        for k in keys:
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node


def _resolve(p: str) -> Path:
    path = Path(p)
    if not path.is_absolute():
        path = (PIPELINE_DIR / path).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg_path = Path(path) if path else Path(os.environ.get("UKPP_CONFIG", PIPELINE_DIR / "config.toml"))
    if not cfg_path.exists():
        example = PIPELINE_DIR / "config.example.toml"
        raise SystemExit(
            f"Config not found at {cfg_path}.\nCopy {example.name} to config.toml and fill it in."
        )
    with open(cfg_path, "rb") as f:
        raw = tomllib.load(f)
    p = raw.get("paths", {})
    h = raw.get("history", {})
    pr = raw.get("projects", {})
    return Config(
        raw=raw,
        data_dir=_resolve(p.get("data_dir", "../data/lake")),
        inbox_dir=_resolve(p.get("inbox_dir", "../data/inbox")),
        cache_dir=_resolve(p.get("cache_dir", "../data/cache")),
        reports_dir=_resolve(p.get("reports_dir", "../data/reports")),
        start_date=date.fromisoformat(h.get("start_date", "1995-01-01")),
        uk_power_start=date.fromisoformat(h.get("uk_power_start", "2001-03-27")),
        focus_countries=[c.upper() for c in pr.get("focus_countries", [])],
        baseline_date=date.fromisoformat(pr.get("baseline_date", "1995-01-01")),
    )
