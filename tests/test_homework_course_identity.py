import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from uuid import uuid4

from psycopg.types.json import Jsonb

from pg_fixture import isolated_database
from teaching_assistant.account_errors import AccountError
from teaching_assistant.db import connect, migrate
from teaching_assistant.homework_store import (
    chat_review_assignment, chat_review_candidates, confirm, detail, draft_targets, list_assignments,
    preview_from_chat, review_context, save,
)
from teaching_assistant.homework_submissions import get_submission, public_submit, public_view


class HomeworkCourseIdentityTests(unittest.TestCase):
    legacy = "personal:Методы анализа"
    group = "ПИ-22"

    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)
        self.subject = str(uuid4())
        self.other_subject = str(uuid4())
        self.foreign_subject = str(uuid4())
        self.course = "subject:" + self.subject
        self.upload = uuid4()
        self.citation = f"upload/{self.upload}#1"
        with connect(self.dsn) as db:
            db.execute("INSERT INTO profiles(id, display_name) VALUES ('alice', 'Alice'), ('bob', 'Bob')")
            db.execute("""
                INSERT INTO subjects(id, owner, name)
                VALUES (%s, 'alice', 'Прикладной анализ'), (%s, 'alice', 'Графы'), (%s, 'bob', 'Чужой анализ')
            """, (self.subject, self.other_subject, self.foreign_subject))
            for owner, subject in (("alice", self.subject), ("bob", self.foreign_subject)):
                db.execute("INSERT INTO personal_course_aliases(owner, legacy_id, subject_id) VALUES (%s, %s, %s)",
                           (owner, self.legacy, subject))
                db.execute("""
                    INSERT INTO calendar_edits (owner, id, revision, course_name, group_code, starts_at, ends_at,
                                                subject_id)
                    VALUES (%s, %s, 1, 'Методы анализа', %s, now(), now() + interval '1 hour', %s)
                """, (owner, f"personal:{uuid4()}", self.group, subject))
            db.execute("""
                INSERT INTO course_material_uploads (id, owner, course_id, filename, digest, fragments)
                VALUES (%s, 'alice', %s, 'Практика.md', %s, ARRAY['# Диаграммы'])
            """, (self.upload, self.legacy, hashlib.sha256(b"# diagrams").digest()))

    def stored_homework(self, db, *, subject=None, token=None):
        record = {"id": str(uuid4()), "version": 1}
        due = datetime.now(timezone.utc) + timedelta(days=2)
        content = {"title": "Сравнение графов", "body": "Постройте два графа.", "format": "Markdown",
                   "dueAt": due.isoformat(), "criteria": [{"title": "Сравнение", "max": 5}],
                   "sourceIds": [self.citation]}
        db.execute("""
            INSERT INTO homework_assignments (id, owner, subject_id, course_id, group_code,
                                              version, content, confirmation, published_at)
            VALUES (%s, 'alice', %s, %s, %s, 1, %s, %s, %s)
        """, (record["id"], subject, self.legacy, self.group, Jsonb(content),
              uuid4() if token else None, datetime.now(timezone.utc) if token else None))
        if token:
            link = uuid4()
            db.execute("""
                INSERT INTO homework_submission_links (id, assignment_id, label, token_hash, expires_at)
                VALUES (%s, %s, 'Работа 1', %s, %s)
            """, (link, record["id"], hashlib.sha256(token.encode("ascii")).digest(), due))
            record["linkId"] = str(link)
        return record

    def test_legacy_record_uses_course_identity_instead_of_stale_subject(self):
        with connect(self.dsn) as db:
            record = self.stored_homework(db, subject=self.other_subject)
            result = detail(db, "alice", record)
            assignment = result["assignment"]
            self.assertEqual((assignment["courseId"], assignment["course"], assignment["subjectId"]),
                             (self.course, "Прикладной анализ", self.subject))
            self.assertEqual(result["sources"],
                             [{"id": self.citation, "document": "Практика.md", "section": "Диаграммы"}])
            listed = list_assignments(db, "alice", {
                "subjectId": self.subject,
            })["assignments"]
            self.assertEqual([(item["id"], item["courseId"]) for item in listed], [(record["id"], self.course)])
            self.assertEqual(list_assignments(db, "alice", {"subjectId": self.other_subject})["assignments"], [])
            self.assertEqual(list_assignments(db, "bob", {})["assignments"], [])
            db.execute("UPDATE calendar_edits SET deleted=true WHERE owner='alice'")
            self.assertEqual(detail(db, "alice", record)["assignment"]["course"], "Прикладной анализ")
            with self.assertRaises(AccountError) as denied:
                review_context(db, "alice", record)
            self.assertEqual(denied.exception.code, "homework_unavailable")

    def test_deadline_and_review_search_find_legacy_drafts_after_rename(self):
        with connect(self.dsn) as db:
            record = self.stored_homework(db)
            scope = {"subjectId": self.subject, "sourceIds": [self.citation], "groups": [self.group],
                     "lesson": "", "topicWords": [], "kind": "assignment"}
            for course in (self.course, self.legacy):
                result = draft_targets(db, "alice", {**scope, "courseIds": [course]})
                self.assertEqual([item["id"] for item in result.get("drafts", [])], [record["id"]])
            candidates = chat_review_candidates(db, "alice", {"course": "Прикладной анализ"})
            self.assertEqual([item["id"] for item in candidates["assignments"]], [record["id"]])
            self.assertEqual(review_context(db, "alice", record)["assignment"]["subjectId"], self.subject)

    def test_edit_accepts_the_legacy_course_reference(self):
        with connect(self.dsn) as db:
            record = self.stored_homework(db)
            draft = detail(db, "alice", record)["assignment"]
            edited = save(db, "alice", {**draft, "courseId": self.legacy, "title": "Сопоставление графов"})["assignment"]
            self.assertEqual((edited["id"], edited["courseId"], edited["version"]),
                             (record["id"], self.course, 2))

    def test_attachment_review_cannot_select_an_assignment_from_another_course(self):
        with connect(self.dsn) as db:
            record = self.stored_homework(db)
            other_course = "subject:" + self.other_subject
            self.assertEqual(chat_review_candidates(db, "alice", {"courseId": other_course})["assignments"], [])
            with self.assertRaises(AccountError) as denied:
                chat_review_assignment(db, "alice", {**record, "courseId": other_course})
            self.assertEqual(denied.exception.code, "homework_unavailable")
            correct = chat_review_assignment(db, "alice", {**record, "courseId": self.course})
            self.assertEqual(correct["assignment"]["id"], record["id"])

    def test_publishing_a_legacy_draft_keeps_its_original_reference(self):
        with connect(self.dsn) as db:
            record = self.stored_homework(db)
            due = "2099-12-10T12:00:00+09:00"
            prepared = preview_from_chat(db, "alice", {**record, "groups": (self.group,), "dueAt": due})
            self.assertEqual(prepared["assignment"]["dueAt"], due)
            published = confirm(db, "alice", {
                "id": record["id"], "version": prepared["assignment"]["version"], "token": prepared["token"],
            })["assignment"]
            self.assertEqual(published["publicationId"], record["id"])
            self.assertEqual(published["courseId"], self.course)
            stored = db.execute("SELECT course_id FROM homework_assignments WHERE id=%s", (record["id"],)).fetchone()
            self.assertEqual(stored["course_id"], self.legacy)

    def test_new_private_homework_and_announcements_derive_their_subject(self):
        with connect(self.dsn) as db:
            for kind, subject, course in (("assignment", None, self.course),
                                          ("announcement", self.other_subject, self.legacy)):
                draft = save(db, "alice", {"id": str(uuid4()), "version": 0, "title": "Новая запись", "kind": kind,
                                           "courseId": course, "group": self.group, "subjectId": subject})
                stored = db.execute("SELECT course_id, subject_id::text FROM homework_assignments WHERE id=%s",
                                    (draft["assignment"]["id"],)).fetchone()
                self.assertEqual(stored, {"course_id": self.course, "subject_id": self.subject})
            with self.assertRaises(AccountError) as denied:
                save(db, "alice", {"id": str(uuid4()), "version": 0, "title": "Чужая запись",
                                   "courseId": "subject:" + self.foreign_subject, "group": self.group})
            self.assertEqual(denied.exception.code, "recipient_unavailable")

    def test_existing_submission_link_checks_the_current_group_of_its_original_owner(self):
        with connect(self.dsn) as db:
            token = token_urlsafe(32)
            record = self.stored_homework(db, token=token)
            public = public_view(db, {"token": token})
            self.assertEqual(public["status"], "ready")
            self.assertEqual(set(public["assignment"]), {"title", "body", "format", "dueAt", "criteria"})
            self.assertEqual(public_submit(db, {"token": token, "text": "Результат"}), {"status": "submitted"})
            self.assertEqual(get_submission(db, "alice", record)["submission"]["text"], "Результат")
            db.execute("UPDATE calendar_edits SET deleted=true WHERE owner='alice'")
            with self.assertRaises(AccountError) as denied:
                public_view(db, {"token": token})
            self.assertEqual(denied.exception.code, "submission_unavailable")
