"""
Neon PostgreSQL access ledger — a timestamped audit trail of every command
and every panel-open event, so you always know who touched the system and when.
"""
import os
import psycopg2
from contextlib import contextmanager

DATABASE_URL = os.getenv("NEON_DATABASE_URL")

SCHEMA = """
CREATE TABLE IF NOT EXISTS access_log (
    id SERIAL PRIMARY KEY,
    occurred_at TIMESTAMPTZ DEFAULT now(),
    source TEXT,
    event TEXT,
    client_ip_hash TEXT,
    verified BOOLEAN,
    detail TEXT
);
"""


@contextmanager
def _conn():
    conn = psycopg2.connect(DATABASE_URL, connect_timeout=5)   # never hang a command on a sleeping or wrong database
    try:
        yield conn
    finally:
        conn.close()


def init_schema():
    if not DATABASE_URL:
        return
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA)
            conn.commit()
    except Exception as e:      # a wrong or unreachable database must not stop Jarvis from starting
        print("WARNING: could not reach the Neon database, audit log is off until it works:", str(e)[:200])


import time as _time
from collections import deque as _deque

_errors = _deque(maxlen=50)   # (timestamp, message) — shown by "Neon alerts"


def _note_error(e):
    _errors.append((_time.time(), str(e)[:200]))


def log_event(source: str, event: str, client_ip_hash: str = "", verified: bool = False, detail: str = ""):
    if not DATABASE_URL:
        return
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO access_log (source, event, client_ip_hash, verified, detail) VALUES (%s,%s,%s,%s,%s)",
                (source, event, client_ip_hash, verified, detail),
            )
            conn.commit()
    except Exception as e:  # noqa: BLE001  (an unreachable database must not break a command)
        _note_error(e)


def recent_events(limit: int = 10):
    if not DATABASE_URL:
        return []
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT occurred_at, source, event, verified FROM access_log ORDER BY occurred_at DESC LIMIT %s",
            (limit,),
        )
        return cur.fetchall()


def purge_logs_older_than(days: int = 90) -> int:
    if not DATABASE_URL:
        return 0
    with _conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM access_log WHERE occurred_at < now() - interval '%s days'", (days,))
        deleted = cur.rowcount
        conn.commit()
        return deleted


def start_auto_purge_scheduler(retention_days: int = 365):
    """
    The access ledger had no automatic cleanup at all before this — every
    command you ever gave would sit in Neon forever unless you manually
    said "purge access logs". Over a year or two of daily use that adds up.
    This runs the same nightly-cleanup pattern memory.py already uses for
    ChromaDB, applied to the ledger too.
    """
    from apscheduler.schedulers.background import BackgroundScheduler

    scheduler = BackgroundScheduler()
    scheduler.add_job(lambda: purge_logs_older_than(retention_days), "cron", hour=0, minute=30)
    scheduler.start()
    return scheduler


# ======================================================================
# Added for the command audit
# ======================================================================
def _query(sql, params=()):
    if not DATABASE_URL:
        return []
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    except Exception as e:  # noqa: BLE001
        _note_error(e)
        return []


def events_since(hours: float = 24, limit: int = 20, only_failed: bool = False, only_ok: bool = False):
    cond = ""
    if only_failed:
        cond = " AND verified = false AND event NOT LIKE 'socket%%'"
    if only_ok:
        cond = " AND verified = true"
    return _query(
        "SELECT occurred_at, source, event, verified, detail FROM access_log "
        "WHERE occurred_at > now() - (%s || ' hours')::interval" + cond + " ORDER BY occurred_at DESC LIMIT %s",
        (str(hours), limit),
    )


def last_verified():
    rows = _query("SELECT occurred_at, source, event FROM access_log WHERE verified = true ORDER BY occurred_at DESC LIMIT 1")
    return rows[0] if rows else None


def count_verified_today() -> int:
    rows = _query("SELECT count(*) FROM access_log WHERE verified = true AND occurred_at::date = now()::date")
    return int(rows[0][0]) if rows else 0


def failure_clusters(min_count: int = 2, hours: float = 24 * 7):
    """Sources/IP-hashes with repeated failures — the 'suspicious' list."""
    return _query(
        "SELECT client_ip_hash, source, count(*) AS n, max(occurred_at) FROM access_log "
        "WHERE verified = false AND client_ip_hash <> '' AND occurred_at > now() - (%s || ' hours')::interval "
        "GROUP BY client_ip_hash, source HAVING count(*) >= %s ORDER BY n DESC LIMIT 10",
        (str(hours), min_count),
    )


def geo_summary(days: int = 7):
    """Locations stored in the `detail` column as 'geo=IN/Pune' by the web portal."""
    return _query(
        "SELECT substring(detail from 'geo=([^ ;]+)') AS geo, count(*), max(occurred_at) FROM access_log "
        "WHERE detail LIKE '%%geo=%%' AND occurred_at > now() - (%s || ' days')::interval GROUP BY geo ORDER BY 2 DESC LIMIT 10",
        (str(days),),
    )


def clear_all() -> int:
    if not DATABASE_URL:
        return 0
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM access_log")
            n = cur.rowcount
            conn.commit()
            return n
    except Exception as e:  # noqa: BLE001
        _note_error(e)
        return 0


def export_text(limit: int = 1000) -> str:
    rows = _query("SELECT occurred_at, source, event, verified, detail FROM access_log ORDER BY occurred_at DESC LIMIT %s", (limit,))
    lines = ["time | source | event | verified | detail"]
    for t, src, ev, ok, det in rows:
        lines.append(f"{t:%Y-%m-%d %H:%M:%S} | {src} | {ev} | {'yes' if ok else 'no'} | {det or ''}")
    return "\n".join(lines)


def db_status() -> dict:
    """Round-trip time to Neon, connection count, and recent errors."""
    if not DATABASE_URL:
        return {"configured": False}
    t0 = _time.time()
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM pg_stat_activity")
            conns = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM access_log")
            rows = cur.fetchone()[0]
        return {"configured": True, "ok": True, "ms": (_time.time() - t0) * 1000, "connections": conns, "rows": rows,
                "recent_errors": [(t, m) for t, m in list(_errors) if t > _time.time() - 86400]}
    except Exception as e:  # noqa: BLE001
        _note_error(e)
        return {"configured": True, "ok": False, "ms": (_time.time() - t0) * 1000, "error": str(e)[:160],
                "recent_errors": list(_errors)}
