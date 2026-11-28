import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

from teaching_assistant.accounts import AccountError, AccountStore, session_key
from teaching_assistant.catalog_db import PostgresCatalog
from teaching_assistant.db import migrate
from teaching_assistant.memory import MAX_NOTE_LENGTH, MAX_OWNER_NOTES, MAX_SCOPE_NOTES, save_memory
from tests.pg_fixture import isolated_database


class MemoryInputTests(unittest.TestCase):
    def test_invalid_notes_are_rejected_before_querying_storage(self):
        db = Mock()
        for invalid in (None, 17, [], " ", "а" * (MAX_NOTE_LENGTH + 1), "а\0б", chr(0xDFFF)):
            with self.subTest(invalid=repr(invalid)), self.assertRaises(AccountError):
                save_memory(db, "owner", {"text": invalid})
        with self.assertRaises(AccountError):
            save_memory(db, "owner", {"text": "Моя заметка", "subjectId": "чужой предмет"})
        db.execute.assert_not_called()


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)
        self.store = AccountStore(self.dsn)
        guest, self.token = self.store.request("account")
        self.owner = guest["profile"]["id"]
        self.catalog = PostgresCatalog(self.dsn, self.token)

    def request(self, action, **data):
        return self.store.request(action, self.token, data, self.owner)[0]

    def subject(self, name):
        return self.request("create_subject", id=str(uuid4()), name=name)["subject"]["id"]

    def test_scopes_recall_order_normalization_and_forgetting(self):
        math = self.subject("Математика")
        history = self.subject("История")
        scoped = self.request("save_memory", text=" Сначала\n пример ", subjectId=math)["memory"]
        latest = self.request("save_memory", text="Использовать обозначение x", subjectId=math)["memory"]
        general = self.request("save_memory", text="Сначала пример")["memory"]
        hidden = self.request("save_memory", text="Другой период", subjectId=history)["memory"]
        self.assertEqual(scoped["text"], "Сначала пример")
        self.assertEqual(self.request("save_memory", text="СНАЧАЛА  ПРИМЕР", subjectId=math)["memory"], scoped)
        self.assertEqual(self.catalog.memory_context(math, self.owner), [latest, scoped, general])
        self.assertEqual(self.catalog.memory_context(history, self.owner), [hidden, general])
        self.assertEqual(self.catalog.memory_context(expected_owner=self.owner), [general])
        self.assertCountEqual(self.request("list_memories")["memories"], [general, latest, scoped, hidden])
        for _ in range(2):
            self.assertEqual(self.request("delete_memory", id=scoped["id"]), {"deleted": True})
        self.assertEqual(self.catalog.memory_context(math, self.owner), [latest, general])

    def test_session_ownership_and_cascades(self):
        math = self.subject("Математика")
        mine = self.request("save_memory", text="Моя заметка", subjectId=math)["memory"]
        guest, second_token = self.store.request("account")
        second_owner = guest["profile"]["id"]
        second_catalog = PostgresCatalog(self.dsn, second_token)
        other, _ = self.store.request("save_memory", second_token, {"text": "Чужая заметка"}, second_owner)
        self.assertEqual(second_catalog.memory_context(math, second_owner), [other["memory"]])
        self.assertEqual(self.catalog.memory_context(expected_owner=self.owner), [])
        with self.assertRaises(AccountError) as foreign:
            self.store.request("save_memory", second_token, {"subjectId": math, "text": "Заметка"}, second_owner)
        self.assertEqual(foreign.exception.code, "subject_unavailable")
        self.store.request("delete_memory", second_token, {"id": mine["id"]}, second_owner)
        self.assertEqual(self.request("list_memories")["memories"], [mine])
        for expected in (None, second_owner):
            with self.assertRaises(AccountError) as changed:
                self.store.request("list_memories", self.token, {}, expected)
            self.assertEqual(changed.exception.code, "account_changed")
        with self.assertRaises(AccountError) as changed:
            self.catalog.memory_context(math, second_owner)
        self.assertEqual(changed.exception.code, "account_changed")
        with self.store.connect() as db:
            db.execute("DELETE FROM subjects WHERE id=%s", (math,))
            db.execute("UPDATE sessions SET expires=now() WHERE token_hash=%s", (session_key(second_token),))
        self.assertEqual(self.request("list_memories")["memories"], [])
        self.assertEqual(second_catalog.memory_context(), [])
        with self.assertRaises(AccountError) as expired:
            second_catalog.memory_context(expected_owner=second_owner)
        self.assertEqual(expired.exception.code, "account_changed")

    def test_registration_keeps_notes_and_two_sessions_share_one_quota(self):
        for number in range(MAX_SCOPE_NOTES - 1):
            self.request("save_memory", text=f"Пункт {number}")
        credentials = {"login": "teacher", "displayName": "Преподаватель", "password": "демонстрация"}
        _, first = self.store.request("register", self.token, credentials, self.owner)
        _, guest = self.store.request("account")
        _, second = self.store.request("login", guest, credentials)
        self.assertEqual(self.catalog.memory_context(), [])
        barrier = Barrier(2)

        def save(token):
            barrier.wait(timeout=5)
            return self.store.request("save_memory", token, {"text": "Правило"}, self.owner)[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            left, right = pool.map(save, (first, second))
        self.assertEqual(left, right)
        self.assertEqual(len(PostgresCatalog(self.dsn, first).memory_context(expected_owner=self.owner)), MAX_SCOPE_NOTES)
        with self.assertRaises(AccountError) as full:
            self.store.request("save_memory", second, {"text": "Ещё правило"}, self.owner)
        self.assertEqual(full.exception.code, "memory_full")

    def test_total_quota_applies_across_subjects(self):
        for scope in range(0, MAX_OWNER_NOTES, MAX_SCOPE_NOTES):
            subject = self.subject(f"Предмет {scope}")
            for offset in range(min(MAX_SCOPE_NOTES, MAX_OWNER_NOTES - scope)):
                self.request("save_memory", text=f"Пункт {offset}", subjectId=subject)
        with self.assertRaises(AccountError) as full:
            self.request("save_memory", text="Ещё правило")
        self.assertEqual(full.exception.code, "memory_full")
        notes = self.request("list_memories")["memories"]
        self.assertEqual(len(notes), MAX_OWNER_NOTES)
        self.request("delete_memory", id=notes[0]["id"])
        self.assertEqual(self.request("save_memory", text="Ещё правило")["memory"]["text"], "Ещё правило")
