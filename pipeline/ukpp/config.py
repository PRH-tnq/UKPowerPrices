"""Configuration loading. config.toml lives beside this package's parent folder."""
from __future__ import annotations

import json
import os
import socket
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
    env = (os.environ.get("UKPP_CONFIG") or "").strip()       # an empty value means "not set"
    cfg_path = Path(path) if path else (Path(env) if env else PIPELINE_DIR / "config.toml")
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


# ---------------------------------------------------------------------- database target
def local_settings() -> dict | None:
    """local.settings.json in the project root (git-ignored): SSH tunnel + database login."""
    p = PROJECT_DIR / "local.settings.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))   # tolerate a Notepad byte-order mark
    except json.JSONDecodeError as e:
        raise SystemExit(f"local.settings.json is not valid JSON: {e}. Use forward slashes in paths.")


def db_target(cfg: "Config"):
    """Where `sync --direct` and `migrate` connect.

    * sync.direct.url set to a real URL  -> use it (e.g. cPanel Remote MySQL)
    * url empty or "local"               -> the SSH tunnel described in local.settings.json
    Returns a URL string or a dict of PyMySQL connect() arguments.
    """
    url = (cfg.get("sync", "direct", "url", default="") or "").strip()
    if url and url.lower() != "local" and "USER:PASSWORD" not in url:
        return url
    s = local_settings()
    if not s:
        raise SystemExit("No database configured: set sync.direct.url in config.toml, or create "
                         "local.settings.json in the project root (see docs/LOCAL_PORTAL.md).")
    port = int((s.get("tunnel") or {}).get("local_port", 3307))
    d = s.get("database") or {}
    with socket.socket() as sk:
        sk.settimeout(2)
        if sk.connect_ex(("127.0.0.1", port)) != 0:
            raise SystemExit(f"No SSH tunnel on 127.0.0.1:{port}. Open it first:  ukpp-local tunnel up")
    return {"host": "127.0.0.1", "port": port, "user": d.get("user", ""), "password": d.get("password", ""),
            "database": d.get("name", "")}
