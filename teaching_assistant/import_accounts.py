"""Import a local SQLite account database into an empty, migrated PostgreSQL database."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from .db import connect, database_url


class ImportRefused(ValueError):
    pass


def import_accounts(path: Path, dsn: str, *, skip_sessions: bool = False) -> dict[str, int]:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as source, connect(dsn) as target:
        source.row_factory = sqlite3.Row
        source.execute("PRAGMA query_only=ON")
        source.execute("BEGIN")
        tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"profiles", "sessions", "chats"}.issubset(tables):
            raise ImportRefused("В исходном файле не найдена база учётных записей приложения.")
        target.execute("LOCK TABLE profiles IN SHARE ROW EXCLUSIVE MODE")
        if target.execute("SELECT 1 FROM profiles LIMIT 1").fetchone():
            raise ImportRefused("Целевая база уже содержит профили. Для импорта требуется пустая база аккаунтов.")

        counts = dict.fromkeys(("profiles", "subjects", "chats", "deleted_chats", "sessions"), 0)
        for row in source.execute("SELECT * FROM profiles"):
            hashed = None
            if row["login"] is not None:
                if not row["salt"] or not row["digest"] or len(row["digest"]) != 32:
                    raise ImportRefused("В источнике обнаружена неполная запись пароля.")
                hashed = "pbkdf2_sha256$" + row["salt"].hex() + "$" + row["digest"].hex()
            target.execute("INSERT INTO profiles (id, login, display_name, password_hash) VALUES (%s, %s, %s, %s)",
                           (row["id"], row["login"], row["display_name"], hashed))
            counts["profiles"] += 1
        if "subjects" in tables:
            for row in source.execute("SELECT id, owner, name FROM subjects ORDER BY rowid"):
                target.execute("INSERT INTO subjects (id, owner, name) VALUES (%s, %s, %s)", tuple(row))
                counts["subjects"] += 1
        for row in source.execute("SELECT * FROM chats"):
            subject = row["subject_id"] if "subject_id" in row.keys() else None
            target.execute("""INSERT INTO chats (id, owner, title, model_id, messages, updated_at, revision, subject_id)
                              VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                           (row["id"], row["owner"], row["title"], row["model_id"], Jsonb(json.loads(row["messages"])),
                            row["updated_at"], row["revision"], subject))
            counts["chats"] += 1
        if "deleted_chats" in tables:
            for row in source.execute("SELECT owner, id FROM deleted_chats"):
                target.execute("INSERT INTO deleted_chats (owner, id) VALUES (%s, %s)", tuple(row))
                counts["deleted_chats"] += 1
        if not skip_sessions:
            for row in source.execute("SELECT * FROM sessions"):
                guest = row["guest_owner"] if "guest_owner" in row.keys() else None
                target.execute("INSERT INTO sessions (token_hash, owner, guest_owner, expires) VALUES (%s, %s, %s, to_timestamp(%s))",
                               (row["token_hash"], row["owner"], guest, row["expires"]))
                counts["sessions"] += 1
        return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="существующий файл accounts.sqlite3 (только чтение)")
    parser.add_argument("--skip-sessions", action="store_true", help="перенести аккаунты и историю без авторизации браузеров")
    args = parser.parse_args()
    try:
        counts = import_accounts(args.source, database_url(), skip_sessions=args.skip_sessions)
    except ImportRefused as error:
        sys.exit(str(error))
    except (sqlite3.Error, psycopg.Error, OSError, ValueError):
        sys.exit("Импорт не завершён. Проверьте базы, миграции, права подключения и целостность источника.")
    print("Импортировано " + ", ".join(f"{table}={count}" for table, count in counts.items()))


if __name__ == "__main__":
    main()
