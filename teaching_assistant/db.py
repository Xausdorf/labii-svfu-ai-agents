"""PostgreSQL connections and ordered transactional migrations."""

import hashlib
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


def database_url() -> str:
    return os.environ.get("TEACHING_ASSISTANT_DATABASE_URL") or os.environ.get("DATABASE_URL") or "postgresql:///teaching_assistant"


def connect(dsn: str):
    return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5)


def migrate(dsn: str) -> None:
    directory = Path(__file__).with_name("migrations")
    with connect(dsn) as db:
        # Both the ledger and all pending migrations belong to the same transaction.
        db.execute("SELECT pg_advisory_xact_lock(18753, 1)")
        db.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
            version integer PRIMARY KEY, name text NOT NULL, checksum text NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT now())""")
        applied = {row["version"]: row for row in db.execute("SELECT * FROM schema_migrations")}
        for path in sorted(directory.glob("[0-9][0-9][0-9]_*.sql")):
            version = int(path.name[:3])
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
            if version in applied:
                if (applied[version]["name"], applied[version]["checksum"]) != (path.name, checksum):
                    raise RuntimeError(f"Изменилась применённая миграция {path.name}.")
                continue
            db.execute(sql)
            db.execute("INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                       (version, path.name, checksum))


if __name__ == "__main__":
    from .provision_demo import PASSWORD_ENV, provision_demo

    dsn = database_url()
    migrate(dsn)
    if password := os.environ.get(PASSWORD_ENV):
        provision_demo(dsn, password)
