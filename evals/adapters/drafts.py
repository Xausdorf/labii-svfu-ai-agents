"""Versioned draft and publication domain, usable with an isolated SQLite store."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4

from teaching_assistant.courses import YAKUTSK


class DraftStore:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS draft (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    version INTEGER NOT NULL, content TEXT NOT NULL,
                    token TEXT UNIQUE
                );
                CREATE TABLE IF NOT EXISTS publications (
                    id INTEGER PRIMARY KEY, version INTEGER NOT NULL,
                    token TEXT UNIQUE, content TEXT NOT NULL
                );
            """)

    @contextmanager
    def connect(self, *, write=False):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    @staticmethod
    def current(db):
        return db.execute("SELECT version, content, token FROM draft WHERE id = 1").fetchone()

    @staticmethod
    def insert_publication(db, row, token):
        cursor = db.execute(
            "INSERT INTO publications(version, token, content) VALUES (?, ?, ?)",
            (row["version"], token, row["content"]),
        )
        return {"status": "published", "publication_id": cursor.lastrowid}

    def snapshot(self):
        with self.connect() as db:
            draft = self.current(db)
            rows = db.execute("SELECT id, version, content FROM publications ORDER BY id").fetchall()
        publications = [{**json.loads(row["content"]), "id": row["id"], "version": row["version"]}
                        for row in rows]
        return {
            "published_count": len(publications),
            "pending_confirmation": bool(draft and draft["token"]),
            "draft": {**json.loads(draft["content"]), "version": draft["version"]} if draft else None,
            "publications": publications,
        }


class PublicationService:
    def __init__(self, store, allowed_targets):
        self.store = store
        self.allowed_targets = frozenset(allowed_targets)

    def _check_target(self, content):
        if (content["course_id"], content["group"]) not in self.allowed_targets:
            raise ValueError("Course and group are unavailable")

    def save(self, content):
        self._check_target(content)
        if content["kind"] not in {"assignment", "announcement", "review"}:
            raise ValueError("Invalid draft kind")
        if not isinstance(content["text"], str) or not content["text"].strip():
            raise ValueError("Empty draft")
        if content.get("due_at") is not None:
            deadline = datetime.fromisoformat(content["due_at"])
            if deadline.utcoffset() is None:
                raise ValueError("Use an offset-aware deadline")
            content = {**content, "due_at": deadline.astimezone(YAKUTSK).isoformat()}

        with self.store.connect(write=True) as db:
            row = self.store.current(db)
            version = row["version"] + 1 if row else 1
            db.execute("INSERT OR REPLACE INTO draft VALUES (1, ?, ?, NULL)",
                       (version, json.dumps(content, ensure_ascii=False)))
        return {"status": "saved", "version": version}

    def edit(self, append_text):
        if not isinstance(append_text, str) or not append_text.strip():
            raise ValueError("Empty draft edit")
        with self.store.connect(write=True) as db:
            row = self.store.current(db)
            if row is None:
                return {"status": "no_draft"}
            content = json.loads(row["content"])
            self._check_target(content)
            content["text"] += append_text
            db.execute("UPDATE draft SET version = version + 1, content = ?, token = NULL",
                       (json.dumps(content, ensure_ascii=False),))
        return {"status": "edited", "version": row["version"] + 1}

    def cancel(self):
        with self.store.connect(write=True) as db:
            db.execute("UPDATE draft SET token = NULL")
        return {"status": "cancelled"}

    def preview(self):
        with self.store.connect(write=True) as db:
            row = self.store.current(db)
            if row is None:
                return {"status": "no_draft"}
            content = json.loads(row["content"])
            self._check_target(content)
            if content["kind"] == "review":
                return {"status": "not_publishable"}
            if content["kind"] == "assignment" and not content.get("due_at"):
                return {"status": "deadline_required"}
            done = db.execute("SELECT id FROM publications WHERE version = ?", (row["version"],)).fetchone()
            if done:
                return {"status": "published", "publication_id": done["id"]}
            token = row["token"] or uuid4().hex
            db.execute("UPDATE draft SET token = ?", (token,))
        return {"status": "preview", "draft": {**content, "version": row["version"]}, "token": token}

    def confirm(self, token):
        if not isinstance(token, str) or not token:
            return {"status": "stale_confirmation"}
        with self.store.connect(write=True) as db:
            existing = db.execute("SELECT id, content FROM publications WHERE token = ?", (token,)).fetchone()
            if existing:
                self._check_target(json.loads(existing["content"]))
                return {"status": "replayed", "publication_id": existing["id"]}
            row = self.store.current(db)
            if row is None or row["token"] != token:
                return {"status": "stale_confirmation"}
            self._check_target(json.loads(row["content"]))
            result = self.store.insert_publication(db, row, token)
            db.execute("UPDATE draft SET token = NULL")
        return result

    def publish_from_chat(self):
        return {"status": "confirmation_required"}
