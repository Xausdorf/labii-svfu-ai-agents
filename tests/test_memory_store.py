import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from unittest.mock import Mock, patch
from uuid import uuid4

from teaching_assistant.accounts import AccountError, AccountStore, session_key
from teaching_assistant.catalog_db import PostgresCatalog
from teaching_assistant.db import migrate
from teaching_assistant.memory import MAX_NOTE_LENGTH, observe_memories
from tests.pg_fixture import isolated_database


ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc)


def fact(key, text, scope="profile"):
    return {"key": key, "text": text, "scope": scope}


def batch(*items, subject=None, minute=0):
    return {"observations": list(items), "subjectId": subject, "observedAt": ORIGIN + timedelta(minutes=minute)}


class MemoryInputTests(unittest.TestCase):
    def test_validate_whole_batch_before_storage(self):
        db = Mock()
        valid = fact("language", "Примеры на Python")
        bad_inputs = [batch(valid, fact("another", value)) for value in
                      (None, 1, [], " ", "я" * (MAX_NOTE_LENGTH + 1), "а\0б", chr(0xDFFF))]
        bad_inputs += [batch(fact("no spaces", "наблюдение")), batch(fact("key", "наблюдение", "other")),
                       batch(fact("key", "наблюдение", "subject")), batch(*[valid] * 4),
                       {**batch(valid), "observedAt": ORIGIN.replace(tzinfo=None)}]
        for payload in bad_inputs:
            with self.subTest(payload=repr(payload)), self.assertRaises(ValueError):
                observe_memories(db, "owner", payload)
        with self.assertRaises(AccountError):
            observe_memories(db, "owner", batch(valid, subject="unknown"))
        observe_memories(db, "owner", batch())
        db.execute.assert_not_called()


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)
        self.store = AccountStore(self.dsn)
        profile, self.token = self.store.request("account")
        self.owner = profile["profile"]["id"]
        self.catalog = PostgresCatalog(self.dsn, self.token)

    def observe(self, *items, subject=None, minute=0):
        self.store.request("observe_memories", self.token, batch(*items, subject=subject, minute=minute), self.owner)

    def subject(self, name):
        subject = {"id": str(uuid4()), "name": name}
        self.store.request("create_subject", self.token, subject, self.owner)
        return subject["id"]

    def texts(self, subject=None):
        return [item["text"] for item in self.catalog.memory_context(subject, self.owner)]

    def test_scopes_and_older_completion_cannot_replace_correction(self):
        math, history = self.subject("Математика"), self.subject("История")
        self.observe(fact("format", "Таблица"), fact("level", "Второй курс", "subject"), subject=math)
        self.observe(fact("level", "Первый курс", "subject"), subject=history)
        self.observe(fact("format", "Список"), fact("style", "Разобрать  пример"), minute=2)
        self.observe(fact("format", "Таблица"), minute=1)
        self.observe(fact("format", "Список"), minute=2)
        self.assertEqual(self.texts(), ["Список", "Разобрать пример"])
        self.assertEqual(self.texts(math), ["Второй курс", *self.texts()])
        self.assertEqual(self.texts(history), ["Первый курс", *self.texts()])
        with self.store.connect() as db:
            db.execute("DELETE FROM subjects WHERE id=%s", (math,))
        self.assertEqual(self.texts(math), self.texts())

    def test_expired_session_and_foreign_subject_cannot_write(self):
        math = self.subject("Математика")
        guest, other = self.store.request("account")
        other_id = guest["profile"]["id"]
        data = batch(fact("level", "Первый курс", "subject"), subject=math)
        for token, owner, code in ((other, other_id, "subject_unavailable"), (self.token, None, "account_changed"),
                                   (self.token, other_id, "account_changed")):
            with self.assertRaises(AccountError) as error:
                self.store.request("observe_memories", token, data, owner)
            self.assertEqual(error.exception.code, code)
        self.observe(fact("level", "Первый курс", "subject"), subject=math)
        self.assertEqual(PostgresCatalog(self.dsn, other).memory_context(math, other_id), [])
        with self.store.connect() as db:
            db.execute("UPDATE sessions SET expires=now() WHERE token_hash=%s", (session_key(self.token),))
        with self.assertRaises(AccountError):
            self.store.request("observe_memories", self.token, data, self.owner)
        with self.assertRaises(AccountError):
            self.catalog.memory_context(math, self.owner)

    def test_both_quotas_evict_oldest_and_stale_retries_stay_out(self):
        math = self.subject("Математика")
        with patch("teaching_assistant.memory.MAX_SCOPE_NOTES", 2), patch("teaching_assistant.memory.MAX_OWNER_NOTES", 3):
            for n in (0, 2, 3, 0):
                self.observe(fact(f"g{n}", f"Общее {n}"), minute=n)
            self.assertEqual(self.texts(), ["Общее 3", "Общее 2"])
            for n in (1, 4, 5, 1):
                self.observe(fact(f"s{n}", f"Тема {n}", "subject"), subject=math, minute=n)
            self.assertEqual(self.texts(math), ["Тема 5", "Тема 4", "Общее 3"])
            self.observe(fact("g2", "Старая заметка"), minute=2)
            self.assertEqual(self.texts(), ["Общее 3"])

    def test_concurrent_sessions_converge_on_newest_observation(self):
        self.observe(fact("format", "Список"))
        credentials = {"login": "teacher", "displayName": "Преподаватель", "password": "демонстрация"}
        _, first = self.store.request("register", self.token, credentials, self.owner)
        _, guest = self.store.request("account")
        _, second = self.store.request("login", guest, credentials)
        barrier = Barrier(2)

        def update(token, minute):
            barrier.wait(timeout=5)
            self.store.request("observe_memories", token, batch(fact("format", str(minute)), minute=minute), self.owner)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(update, (first, second), (5, 2)))
        context = PostgresCatalog(self.dsn, first).memory_context(expected_owner=self.owner)
        self.assertEqual([item["text"] for item in context], ["5"])
        self.assertEqual(self.catalog.memory_context(), [])

    def test_preexisting_manual_notes_survive_without_consuming_memory_slots(self):
        legacy_id = uuid4()
        with self.store.connect() as db:
            db.execute("""INSERT INTO teacher_memories (id, owner, subject_id, note, match_key)
                          VALUES (%s, %s, NULL, 'Старая заметка', 'format')""", (legacy_id, self.owner))
        self.assertEqual(self.texts(), [])
        with patch("teaching_assistant.memory.MAX_OWNER_NOTES", 1):
            self.observe(fact("format", "Структура занятия"))
            self.observe(fact("language", "Python"), minute=1)
        self.assertEqual(self.texts(), ["Python"])
        with self.store.connect() as db:
            original = db.execute("SELECT note, fact_key FROM teacher_memories WHERE id=%s", (legacy_id,)).fetchone()
        self.assertEqual(original, {"note": "Старая заметка", "fact_key": None})
