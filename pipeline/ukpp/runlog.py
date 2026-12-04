"""Job logging: console + rotating file + rows destined for the ingest_log table."""
from __future__ import annotations

import json
import re
import logging
import sys
import traceback
import uuid
from contextlib import contextmanager
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pandas as pd

log = logging.getLogger("ukpp")
RUN_UID = str(uuid.uuid4())
_ENTRIES: list[dict] = []
_JSONL: Path | None = None   # every finished job is appended here and synced later


class _RedactingFormatter(logging.Formatter):
    def format(self, record):
        return redact(super().format(record))


def setup(log_dir: Path, verbose: bool = False) -> None:
    global _JSONL
    log_dir.mkdir(parents=True, exist_ok=True)
    _JSONL = log_dir / "ingest_log.jsonl"
    # Windows consoles default to cp1252: never let a stray character crash a run.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    if log.handlers:
        return
    fmt = _RedactingFormatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    fh = RotatingFileHandler(log_dir / "pipeline.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(ch)
    log.addHandler(fh)


_SECRET = re.compile(r"(?i)\b(securityToken|api[_-]?key|apikey|token|x-key|key)=([^&\s'\"]+)")


def redact(text: str) -> str:
    """Hide API keys that request URLs carry (ENTSO-E securityToken, EIA api_key ...) before anything is logged
    or synced: an HTTP error message quotes the full URL."""
    return _SECRET.sub(lambda m: f"{m.group(1)}=***", text or "")


@contextmanager
def job(name: str, source_id: int | None = None):
    """with job('fred') as j: ...; j['rows'] += n; j['warn'] = 'text' """
    entry = {"run_uid": RUN_UID, "job": name, "source_id": source_id,
             "started_at": datetime.utcnow().replace(microsecond=0), "finished_at": None,
             "status": "running", "rows_written": 0, "message": None}
    ctx = {"rows": 0, "warn": None}
    log.info(">> %s", name)
    try:
        yield ctx
        entry["status"] = "warn" if ctx["warn"] else "ok"
        entry["message"] = ctx["warn"]
    except Exception as e:  # keep the pipeline going; record the failure
        entry["status"] = "error"
        entry["message"] = redact(f"{type(e).__name__}: {e}")[:2000]
        log.error("!! %s failed: %s\n%s", name, redact(str(e)), redact(traceback.format_exc()))
    finally:
        entry["rows_written"] = int(ctx["rows"])
        entry["finished_at"] = datetime.utcnow().replace(microsecond=0)
        _ENTRIES.append(entry)
        if _JSONL is not None:
            with open(_JSONL, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, default=str) + "\n")
        log.info("-- %s: %s, %s rows", name, entry["status"], entry["rows_written"])


def entries() -> pd.DataFrame:
    return pd.DataFrame(_ENTRIES)


def unsynced_entries(offset: int) -> tuple[pd.DataFrame, int]:
    """Job log lines appended since byte `offset` of ingest_log.jsonl."""
    if _JSONL is None or not _JSONL.exists():
        return pd.DataFrame(), offset
    with open(_JSONL, "rb") as f:
        f.seek(offset)
        data = f.read()
    rows = [json.loads(l) for l in data.decode("utf-8").splitlines() if l.strip()]
    return pd.DataFrame(rows), offset + len(data)
