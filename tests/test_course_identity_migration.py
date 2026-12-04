import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch
from uuid import uuid4

from psycopg.types.json import Jsonb

from pg_fixture import isolated_database
from teaching_assistant.account_errors import AccountError
from teaching_assistant.accounts import AccountStore
from teaching_assistant.catalog_db import PostgresCatalog
from teaching_assistant.db import connect, migrate
from teaching_assistant.homework_submissions import public_view


class RetiredCourseMigrationTests(unittest.TestCase):
    day = "2026-12-05"
    title = "Теория алгоритмов"
    legacy = "personal:" + title
    group = "ИТ-51"

    def setUp(self):
        self.dsn = isolated_database(self)
        directory = Path(__file__).resolve().parents[1] / "teaching_assistant" / "migrations"
        previous = [path for path in directory.glob("[0-9][0-9][0-9]_*.sql") if path.name < "012"]
        with patch("teaching_assistant.db.Path") as path:
            path.return_value.with_name.return_value.glob.return_value = previous
            migrate(self.dsn)
        self.store = AccountStore(self.dsn)
        account, self.token = self.store.request("account")
        self.owner = account["profile"]["id"]
        self.catalog = PostgresCatalog(self.dsn, self.token)

    def course(self, db, code):
        db.execute("INSERT INTO catalog_courses (id, name) VALUES (%s, %s)", (code, self.title))

    def event(self, db, course, *, owner=None, source=None):
        identifier = f"catalog:{source}" if source is not None else f"personal:{uuid4()}"
        db.execute("""
            INSERT INTO calendar_edits (owner, id, revision, source_lesson_id, linked_course_id,
                course_name, group_code, starts_at, ends_at)
            VALUES (%s, %s, 1, %s, %s, %s, %s, '2026-12-05 09:00+09', '2026-12-05 10:30+09')
        """, (owner or self.owner, identifier, source, course, self.title, self.group))

    def material(self, db):
        upload = uuid4()
        source = "Разбор сложности"
        db.execute("""
            INSERT INTO course_material_uploads (id, owner, course_id, filename, digest, fragments)
            VALUES (%s, %s, %s, 'Сложность.md', %s, ARRAY[%s])
        """, (upload, self.owner, self.legacy, hashlib.sha256(source.encode()).digest(), source))
        return f"upload/{upload}#1"

    def published_link(self, db, source):
        identifier, token = uuid4(), token_urlsafe(32)
        due = datetime.now(timezone.utc) + timedelta(days=2)
        content = {"title": "Сравнение алгоритмов", "body": "Оцените сложность.", "format": "", "criteria": [],
                   "dueAt": due.isoformat(), "sourceIds": [source]}
        db.execute("""
            INSERT INTO homework_assignments (id, owner, course_id, group_code, version, content, confirmation, published_at)
            VALUES (%s, %s, %s, %s, 1, %s, %s, now())
        """, (identifier, self.owner, self.legacy, self.group, Jsonb(content), uuid4()))
        db.execute("""
            INSERT INTO homework_submission_links (id, assignment_id, label, token_hash, expires_at)
            VALUES (%s, %s, 'Работа 1', %s, %s)
        """, (uuid4(), identifier, hashlib.sha256(token.encode()).digest(), due))
        return token

    def test_retained_calendar_group_preserves_its_public_link_and_source(self):
        with connect(self.dsn) as db:
            self.course(db, "algorithms")
            self.event(db, "algorithms")
            source = self.material(db)
            token = self.published_link(db, source)
        migrate(self.dsn)
        with connect(self.dsn) as db:
            public = public_view(db, {"token": token})
        self.assertEqual(public["assignment"]["title"], "Сравнение алгоритмов")
        lesson, = self.catalog.get_schedule(day=self.day)
        self.assertTrue(lesson["course_id"].startswith("subject:"))
        self.assertEqual(self.catalog.canonical_course(self.legacy), lesson["course_id"])
        self.assertEqual(self.catalog.get_source(source)["course_id"], lesson["course_id"])

    def test_same_title_from_multiple_retired_courses_needs_explicit_binding(self):
        with connect(self.dsn) as db:
            for code in ("algorithms", "other-algorithms"):
                self.course(db, code)
                self.event(db, code)
            source = self.material(db)
        migrate(self.dsn)
        lessons = self.catalog.get_schedule(day=self.day)
        self.assertEqual({lesson["course_id"] for lesson in lessons},
                         {"retired:algorithms", "retired:other-algorithms"})
        self.assertEqual(self.catalog.get_source(source)["course_id"], self.legacy)

    def test_assignment_only_ambiguity_can_be_resolved_without_breaking_an_existing_link(self):
        with connect(self.dsn) as db:
            subject = uuid4()
            db.execute("INSERT INTO subjects(id,owner,name) VALUES (%s,%s,%s)",
                       (subject, self.owner, self.title))
            self.course(db, "algorithms")
            self.event(db, "algorithms")
            token = self.published_link(db, None)
            db.execute("""UPDATE homework_assignments SET content=content || '{"sourceIds":[]}'::jsonb
                WHERE owner=%s""", (self.owner,))
        migrate(self.dsn)
        with connect(self.dsn) as db:
            self.assertEqual(public_view(db, {"token": token})["status"], "ready")
        self.assertIn(self.legacy, {row["id"] for row in self.catalog.list_courses()})
        with connect(self.dsn) as db:
            db.execute("DELETE FROM calendar_edits WHERE owner=%s", (self.owner,))
            with self.assertRaises(AccountError) as gone:
                public_view(db, {"token": token})
            self.assertEqual(gone.exception.code, "submission_unavailable")

    def test_other_owners_and_hidden_source_overlays_do_not_make_a_retired_course_ambiguous(self):
        foreign_account, foreign_token = self.store.request("account")
        foreign = foreign_account["profile"]["id"]
        with connect(self.dsn) as db:
            self.course(db, "algorithms")
            self.course(db, "restricted")
            self.event(db, "algorithms")
            self.event(db, "restricted", owner=foreign)
            db.execute("INSERT INTO catalog_groups (code) VALUES (%s)", (self.group,))
            db.execute("INSERT INTO catalog_course_groups (course_id, group_code) VALUES ('restricted', %s)",
                       (self.group,))
            source = db.execute("""
                INSERT INTO catalog_lessons (course_id, group_code, starts_at, ends_at, topic)
                VALUES ('restricted', %s, '2026-12-05 07:00+09', '2026-12-05 08:30+09', 'Свёртка')
                RETURNING id
            """, (self.group,)).fetchone()["id"]
            self.event(db, "restricted", source=source)
            material = self.material(db)
        migrate(self.dsn)
        lesson, = self.catalog.get_schedule(day=self.day)
        foreign_catalog = PostgresCatalog(self.dsn, foreign_token)
        foreign_lesson, = foreign_catalog.get_schedule(day=self.day)
        self.assertTrue(lesson["course_id"].startswith("subject:"))
        self.assertTrue(foreign_lesson["course_id"].startswith("subject:"))
        self.assertNotEqual(lesson["course_id"], foreign_lesson["course_id"])
        self.assertEqual(self.catalog.get_source(material)["course_id"], lesson["course_id"])
        self.assertIsNone(foreign_catalog.get_source(material))
