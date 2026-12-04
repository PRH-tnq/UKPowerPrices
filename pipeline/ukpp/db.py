"""MySQL/MariaDB access for the direct sync mode and for applying migrations."""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .config import PROJECT_DIR
from .runlog import log

MIGRATIONS_DIR = PROJECT_DIR / "db" / "migrations"


def connect(target):
    """PyMySQL connection from an SQLAlchemy-style URL or a dict of connect() arguments."""
    import pymysql
    if isinstance(target, dict):
        params = dict(target)
    else:
        from sqlalchemy.engine import make_url
        u = make_url(target)
        params = dict(host=u.host, port=u.port or 3306, user=u.username, password=u.password, database=u.database)
    return pymysql.connect(**params, charset="utf8mb4", autocommit=False, local_infile=False, connect_timeout=20)


def split_sql(sql: str) -> list[str]:
    sql = re.sub(r"(^|\s)--\s.*$", "", sql, flags=re.M)   # full-line and trailing comments
    return [s.strip() for s in sql.split(";") if s.strip()]


def applied_versions(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SHOW TABLES LIKE 'schema_migrations'")
        if not cur.fetchone():
            return set()
        cur.execute("SELECT version FROM schema_migrations")
        return {r[0] for r in cur.fetchall()}


def migrate(conn) -> list[str]:
    done = applied_versions(conn)
    ran = []
    for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
        version = f.stem
        if version in done:
            continue
        log.info("applying migration %s", f.name)
        with conn.cursor() as cur:
            for stmt in split_sql(f.read_text(encoding="utf-8")):
                cur.execute(stmt)
            # recorded here too, so a migration file without its own INSERT is not applied again on every sync
            cur.execute("INSERT IGNORE INTO schema_migrations (version) VALUES (%s)", (version,))
        conn.commit()
        ran.append(version)
    return ran


def _clean(v):
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, (np.floating,)):
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.to_pydatetime()
    if v is pd.NaT:
        return None
    return v


def upsert(conn, table: str, rows: list[dict], cols: list[str], key_cols: list[str], batch: int = 2000) -> int:
    if not rows:
        return 0
    upd = [c for c in cols if c not in key_cols] or key_cols[:1]
    sql = (f"INSERT INTO `{table}` (" + ",".join(f"`{c}`" for c in cols) + ") VALUES (" +
           ",".join(["%s"] * len(cols)) + ") ON DUPLICATE KEY UPDATE " +
           ",".join(f"`{c}`=VALUES(`{c}`)" for c in upd))
    n = 0
    with conn.cursor() as cur:
        for i in range(0, len(rows), batch):
            chunk = [tuple(_clean(r.get(c)) for c in cols) for r in rows[i:i + batch]]
            cur.executemany(sql, chunk)
            n += len(chunk)
            if (i // batch) % 10 == 9:
                conn.commit()                   # commit as it goes: one huge transaction can outlast the server
    conn.commit()
    return n


def delete_in(conn, table: str, col: str, values: list, chunk: int = 5000) -> int:
    """Delete the rows whose `col` is in `values`, `chunk` rows at a time, committing each: removing a whole
    source's projects at once (with their dates and attributes, by cascade) can run past the server's time limit
    and drop the connection."""
    if not values:
        return 0
    n = 0
    with conn.cursor() as cur:
        for i in range(0, len(values), 500):
            part = values[i:i + 500]
            sql = f"DELETE FROM `{table}` WHERE `{col}` IN (" + ",".join(["%s"] * len(part)) + f") LIMIT {int(chunk)}"
            while True:
                cur.execute(sql, part)
                conn.commit()
                n += cur.rowcount
                if cur.rowcount < chunk:
                    break
    return n
