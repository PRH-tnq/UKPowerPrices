"""Read-only progress check for a running sync, safe to run in a second window.

    python -m ukpp.watch          # one snapshot
    python -m ukpp.watch 30       # repeat every 30 seconds (Ctrl+C stops the watcher, not the sync)

Shows what the sync connection is doing right now and how many rows each table holds. A sync commits once
per table, so a table's count jumps when that table finishes; the "in progress" line shows rows written so
far in the open transaction where the server allows it.
"""
from __future__ import annotations

import sys
import time

from . import db
from .config import db_target, load_config

TABLES = ["source", "region", "series", "observation_daily", "observation_hh", "project", "project_milestone",
          "project_attribute", "ingest_log"]


def snapshot(conn) -> None:
    print(time.strftime("%H:%M:%S"))
    with conn.cursor() as cur:
        cur.execute("SELECT CONNECTION_ID()")
        me = cur.fetchone()[0]
        cur.execute("SELECT ID, COMMAND, TIME, STATE, LEFT(INFO, 90) FROM information_schema.PROCESSLIST "
                    "WHERE USER = SUBSTRING_INDEX(CURRENT_USER(), '@', 1) AND ID <> %s", [me])
        procs = cur.fetchall()
        if not procs:
            print("  no other connection from the pipeline: the sync has finished (or is not connected)")
        for pid, cmd, t, state, info in procs:
            what = (info or "").replace("\n", " ")
            table = what.split("`")[1] if what.startswith(("INSERT", "DELETE")) and "`" in what else None
            if not what:
                what = f"idle {t}s (Python is preparing the next table)" if cmd == "Sleep" else cmd
            print(f"  sync connection {pid}: {('writing ' + table) if table else what}")
        try:
            cur.execute("SELECT trx_rows_modified, TIMESTAMPDIFF(SECOND, trx_started, NOW()) "
                        "FROM information_schema.INNODB_TRX WHERE trx_mysql_thread_id <> %s", [me])
            for rows, secs in cur.fetchall():
                print(f"  in progress: {rows:,} rows written in the open transaction ({secs // 60} min)")
        except Exception:
            pass
        for t in TABLES:
            try:
                cur.execute(f"SELECT COUNT(*) FROM `{t}`")
                print(f"  {t:<20}{cur.fetchone()[0]:>12,}")
            except Exception:
                pass
    conn.rollback()


def main() -> None:
    every = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    conn = db.connect(db_target(load_config()))
    try:
        while True:
            snapshot(conn)
            if not every:
                break
            time.sleep(every)
            print()
    except KeyboardInterrupt:
        pass
    finally:
        conn.close()


if __name__ == "__main__":
    main()
