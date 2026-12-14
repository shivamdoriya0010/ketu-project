"""PostgreSQL access: a connection pool, plain SQL, and a tiny forward-only migration runner."""
import logging
import pathlib
import time
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

log = logging.getLogger("returndesk")
MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parent.parent / "migrations"
_MIGRATION_LOCK_ID = 727_001

pool: ConnectionPool | None = None


def init_pool() -> ConnectionPool:
    global pool
    pool = ConnectionPool(settings.database_url, min_size=2, max_size=30, timeout=15, open=False,
                          kwargs={"row_factory": dict_row, "autocommit": False})
    deadline = time.time() + 60
    while True:  # wait for Postgres (docker compose start-up race)
        try:
            pool.open(wait=True, timeout=5)
            return pool
        except Exception as exc:
            if time.time() > deadline:
                raise
            log.info("waiting for database: %s", exc)
            time.sleep(1.5)
            pool.close()
            pool = ConnectionPool(settings.database_url, min_size=2, max_size=30, timeout=15, open=False,
                                  kwargs={"row_factory": dict_row, "autocommit": False})


@contextmanager
def tx():
    """A connection inside a transaction: commit on success, roll back on any exception."""
    with pool.connection() as conn:  # psycopg_pool commits/rolls back on exit
        yield conn


def run_migrations() -> None:
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (_MIGRATION_LOCK_ID,))  # several containers may start at once
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
            for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
                if f.name in done:
                    continue
                log.info("applying migration %s", f.name)
                with conn.transaction():
                    conn.execute(f.read_text())
                    conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (f.name,))
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (_MIGRATION_LOCK_ID,))
