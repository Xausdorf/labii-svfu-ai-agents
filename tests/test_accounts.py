import io
import json
import sqlite3
import hashlib
import time
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email.message import Message
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch
from uuid import uuid4

from teaching_assistant.account_http import handle_account_request
from teaching_assistant.accounts import AccountError, AccountStore, session_key
from teaching_assistant.db import connect, migrate
from teaching_assistant.import_accounts import ImportRefused, import_accounts
from tests.pg_fixture import isolated_database


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.dsn = isolated_database(self)
        migrate(self.dsn)
        self.store = AccountStore(self.dsn)
        self.guest, self.token = self.store.request("account")
        self.owner = self.guest["profile"]["id"]
        self.credentials = {"login": "teacher", "displayName": "Преподаватель", "password": "набор символов"}
        self.chat = {"id": "chat-1", "title": "Расписание", "modelId": "demo",
                     "messages": [{"role": "user", "text": "Что у меня сегодня?"}]}

    def test_registration_moves_guest_history_and_rotates_session(self):
        saved, _ = self.store.request("save", self.token, self.chat, self.owner)
        registered, token = self.store.request("register", self.token, self.credentials, self.owner)
        self.assertEqual(registered["chats"], [saved["chat"]])
        self.assertFalse(registered["profile"]["guest"])
        self.assertNotEqual(token, self.token)
        with self.assertRaises(AccountError):
            self.store.request("profile", self.token, {"displayName": "Другое имя"}, self.owner)
        changed, _ = self.store.request("profile", token, {"displayName": "Ирина"}, self.owner)
        self.assertEqual(changed["profile"]["displayName"], "Ирина")
        guest, other_token = self.store.request("logout", token, {}, self.owner)
        self.assertTrue(guest["profile"]["guest"])
        self.assertEqual(guest["chats"], [])
        self.assertNotEqual(guest["profile"]["id"], self.owner)
        reopened = AccountStore(self.dsn)
        wrong = {**self.credentials, "password": "другой пароль"}
        with self.assertRaises(AccountError) as failure:
            reopened.request("login", other_token, wrong)
        self.assertEqual(failure.exception.code, "invalid_credentials")
        authenticated, _ = reopened.request("login", other_token, self.credentials)
        self.assertEqual(authenticated, changed)
        with reopened.connect() as db:
            row = db.execute("SELECT password_hash FROM profiles WHERE id=%s", (self.owner,)).fetchone()
            self.assertTrue(row["password_hash"].startswith("$argon2id$"))

    def test_operator_reset_revokes_all_member_sessions_and_preserves_chats(self):
        self.store.request("save", self.token, self.chat, self.owner)
        _, first = self.store.request("register", self.token, self.credentials, self.owner)
        _, guest = self.store.request("account")
        _, second = self.store.request("login", guest, self.credentials)
        _, unrelated = self.store.request("account")
        with self.assertRaises(AccountError):
            self.store.reset_password("teacher", "short")
        with self.store.connect() as other, patch("teaching_assistant.accounts.sleep", side_effect=lambda _: other.commit()) as wait:
            other.execute("SELECT token_hash FROM sessions WHERE token_hash=%s FOR UPDATE", (session_key(second),))
            self.store.reset_password(" Teacher ", "новая фраза доступа")
            wait.assert_called_once()
        for token in [first, second]:
            with self.assertRaises(AccountError):
                self.store.request("profile", token, {"displayName": "Тест"}, self.owner)
        with self.assertRaises(AccountError):
            self.store.request("login", unrelated, self.credentials)
        result, _ = self.store.request("login", unrelated, {**self.credentials, "password": "новая фраза доступа"})
        self.assertEqual(result["profile"]["id"], self.owner)
        self.assertEqual(result["chats"][0]["id"], self.chat["id"])

    def test_login_preserves_separate_guest_history_on_this_browser(self):
        account, _ = self.store.request("register", self.token, self.credentials)
        guest, token = self.store.request("account")
        owner = guest["profile"]["id"]
        self.store.request("save", token, self.chat, owner)
        member, token = self.store.request("login", token, self.credentials, owner)
        self.assertEqual(member["chats"], [])
        with self.assertRaises(AccountError) as foreign_chat:
            self.store.request("save", token, self.chat, account["profile"]["id"])
        self.assertEqual(foreign_chat.exception.status, 404)
        with self.assertRaises(AccountError) as old_tab:
            self.store.request("save", token, {**self.chat, "id": "new"}, owner)
        self.assertEqual(old_tab.exception.code, "account_changed")
        restored, _ = self.store.request("logout", token, {}, account["profile"]["id"])
        self.assertEqual(restored["profile"]["id"], owner)
        self.assertEqual([c["id"] for c in restored["chats"]], ["chat-1"])

    def test_retries_are_idempotent_and_parallel_writes_report_current_revision(self):
        result, _ = self.store.request("save", self.token, self.chat, self.owner)
        again, _ = self.store.request("save", self.token, self.chat, self.owner)
        self.assertEqual(result, again)
        self.assertEqual(result["chat"]["revision"], 1)

        _, first_token = self.store.request("register", self.token, self.credentials)
        _, guest_token = self.store.request("account")
        _, second_token = self.store.request("login", guest_token, self.credentials)
        barrier = Barrier(2)

        def save(change):
            token, title = change
            barrier.wait(timeout=5)
            try:
                saved, _ = self.store.request("save", token, {**self.chat, "revision": 1, "title": title}, self.owner)
                return saved["chat"]
            except AccountError as error:
                self.assertEqual(error.code, "revision_conflict")
                return error

        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = list(pool.map(save, [(first_token, "Первый заголовок"), (second_token, "Второй заголовок")]))
        winner, = (item for item in writes if isinstance(item, dict))
        conflict, = (item for item in writes if isinstance(item, AccountError))
        self.assertEqual(winner["revision"], 2)
        self.assertEqual(conflict.details["chat"], winner)

    def test_delete_on_existing_database_keeps_other_chats_and_rejects_late_saves(self):
        self.store.request("save", self.token, self.chat, self.owner)
        keep = {**self.chat, "id": "chat-2"}
        self.store.request("save", self.token, keep, self.owner)
        migrate(self.dsn)
        store = AccountStore(self.dsn)
        target = {"id": self.chat["id"], "revision": 1}
        with self.assertRaises(AccountError) as outdated:
            store.request("delete", self.token, {**target, "revision": 0}, self.owner)
        self.assertEqual(outdated.exception.code, "revision_conflict")
        self.assertEqual(outdated.exception.details["chat"]["revision"], 1)
        result, _ = store.request("delete", self.token, target, self.owner)
        self.assertEqual(result, {"id": self.chat["id"], "deleted": True})
        reopened = AccountStore(self.dsn)
        self.assertEqual(reopened.request("delete", self.token, target, self.owner)[0], result)
        for revision in (0, 1):
            with self.subTest(revision=revision), self.assertRaises(AccountError) as late:
                reopened.request("save", self.token, {**self.chat, "revision": revision}, self.owner)
            self.assertEqual((late.exception.status, late.exception.code), (410, "chat_deleted"))
        after, _ = reopened.request("account", self.token)
        self.assertEqual([chat["id"] for chat in after["chats"]], ["chat-2"])
        with reopened.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) AS total FROM deleted_chats").fetchone()["total"], 1)
            self.assertIsNone(db.execute("SELECT 1 FROM chats WHERE id=%s", (target["id"],)).fetchone())

    def test_delete_requires_current_owner_and_does_not_expose_another_chat(self):
        self.store.request("save", self.token, self.chat, self.owner)
        other, token = self.store.request("account")
        target = {"id": self.chat["id"], "revision": 1}
        for expected, code in [(None, "account_changed"), (self.owner, "account_changed"),
                               (other["profile"]["id"], "chat_unavailable")]:
            with self.subTest(expected=expected), self.assertRaises(AccountError) as denied:
                self.store.request("delete", token, target, expected)
            self.assertEqual(denied.exception.code, code)
            self.assertEqual(denied.exception.details, {})
        self.assertEqual(len(self.store.request("account", self.token)[0]["chats"]), 1)

    def test_delete_before_first_save_only_tombstones_that_owners_id(self):
        target = {"id": self.chat["id"], "revision": 0}
        self.store.request("delete", self.token, target, self.owner)
        with self.assertRaises(AccountError) as late:
            self.store.request("save", self.token, self.chat, self.owner)
        self.assertEqual(late.exception.code, "chat_deleted")
        other, token = self.store.request("account")
        saved, _ = self.store.request("save", token, self.chat, other["profile"]["id"])
        self.assertEqual(saved["chat"]["revision"], 1)

    def test_subject_creation_is_idempotent_isolated_and_preserved_on_registration(self):
        subject_id = str(uuid4())
        subject = {"id": subject_id, "name": "Базы данных"}
        padded = {**subject, "name": "  Базы данных  "}
        for data in (padded, subject):
            result, _ = self.store.request("create_subject", self.token, data, self.owner)
            self.assertEqual(result["subject"], subject)
        with self.assertRaises(AccountError) as duplicate:
            self.store.request("create_subject", self.token, {**subject, "name": "Анализ данных"}, self.owner)
        self.assertEqual(duplicate.exception.code, "subject_conflict")
        for name in ("  ", "я" * 81):
            with self.subTest(name=name), self.assertRaises(AccountError):
                self.store.request("create_subject", self.token, {"id": str(uuid4()), "name": name}, self.owner)
        other, other_token = self.store.request("account")
        self.assertEqual(other["subjects"], [])
        other_owner = other["profile"]["id"]
        with self.assertRaises(AccountError) as foreign:
            self.store.request("save", other_token, {**self.chat, "subjectId": subject_id}, other_owner)
        self.assertEqual(foreign.exception.code, "subject_unavailable")
        self.assertEqual(self.store.request("account", other_token)[0]["chats"], [])
        with self.assertRaises(AccountError) as collide:
            self.store.request("create_subject", other_token, subject, other_owner)
        self.assertEqual(collide.exception.details, {})
        with self.assertRaises(AccountError) as no_owner:
            self.store.request("create_subject", self.token, subject)
        self.assertEqual(no_owner.exception.code, "account_changed")
        member, _ = self.store.request("register", self.token, self.credentials, self.owner)
        self.assertEqual(member["subjects"], [subject])

    def test_move_chat_checks_revision_and_preserves_subject_for_old_clients(self):
        subject = {"id": str(uuid4()), "name": "Базы данных"}
        self.store.request("create_subject", self.token, subject, self.owner)

        def save(**fields):
            return self.store.request("save", self.token, {**self.chat, **fields}, self.owner)[0]["chat"]

        self.assertIsNone(save()["subjectId"])
        moved = save(subjectId=subject["id"], revision=1)
        self.assertEqual((moved["revision"], moved["subjectId"]), (2, subject["id"]))
        self.assertEqual(save(subjectId=subject["id"], revision=1), moved)
        with self.assertRaises(AccountError) as stale:
            save(subjectId=None, revision=1)
        self.assertEqual(stale.exception.code, "revision_conflict")
        self.assertEqual(stale.exception.details["chat"], moved)
        by_old_client = save(title="Новое название", revision=2)
        self.assertEqual(by_old_client["subjectId"], subject["id"])
        general = save(title="Новое название", subjectId=None, revision=3)
        self.assertEqual((general["revision"], general["subjectId"]), (4, None))
        second = self.store.request("save", self.token, {**self.chat, "id": "second", "subjectId": subject["id"]},
                                    self.owner)[0]["chat"]
        self.store.request("delete", self.token, second, self.owner)
        snapshot, _ = self.store.request("account", self.token)
        self.assertEqual(snapshot["subjects"], [subject])
        self.assertEqual(snapshot["chats"], [general])

    def test_concurrent_first_save_for_different_owners_never_replaces_the_winner(self):
        other, token = self.store.request("account")
        barrier = Barrier(2)

        def create(pair):
            cookie, owner = pair
            barrier.wait(timeout=5)
            try:
                self.store.request("save", cookie, {**self.chat, "title": owner}, owner)
                return owner, "saved"
            except AccountError as error:
                return owner, error.code

        identities = [(self.token, self.owner), (token, other["profile"]["id"])]
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = dict(pool.map(create, identities))
        self.assertCountEqual(result.values(), ["saved", "chat_unavailable"])
        for cookie, owner in identities:
            profile, _ = self.store.request("account", cookie)
            expected = [owner] if result[owner] == "saved" else []
            self.assertEqual([chat["title"] for chat in profile["chats"]], expected)

    def test_rename_chat_keeps_new_messages_folder_and_timestamp(self):
        subject = {"id": str(uuid4()), "name": "Математика"}
        self.store.request("create_subject", self.token, subject, self.owner)
        initial = {**self.chat, "subjectId": subject["id"]}
        self.store.request("save", self.token, initial, self.owner)
        rename = {"id": initial["id"], "expectedTitle": initial["title"], "title": "  Новая тема  "}
        updated = {**initial, "revision": 1, "messages": [*initial["messages"], {"role": "assistant", "text": "Ответ"}]}
        latest = self.store.request("save", self.token, updated, self.owner)[0]["chat"]
        renamed = self.store.request("rename_chat", self.token, rename, self.owner)[0]["chat"]
        self.assertEqual(renamed, {**latest, "title": "Новая тема", "revision": latest["revision"] + 1})
        self.assertEqual(self.store.request("rename_chat", self.token, rename, self.owner)[0]["chat"], renamed)
        with self.assertRaises(AccountError) as stale_name:
            self.store.request("rename_chat", self.token, {**rename, "title": "Другой вопрос"}, self.owner)
        self.assertEqual((stale_name.exception.code, stale_name.exception.details), ("title_conflict", {"chat": renamed}))
        with self.assertRaises(AccountError) as stale_save:
            self.store.request("save", self.token, latest, self.owner)
        self.assertEqual(stale_save.exception.code, "revision_conflict")
        self.store.request("delete", self.token, renamed, self.owner)
        with self.assertRaises(AccountError) as deleted:
            self.store.request("rename_chat", self.token, rename, self.owner)
        self.assertEqual((deleted.exception.status, deleted.exception.code), (410, "chat_deleted"))

    def test_parallel_subject_rename_has_one_winner_and_keeps_its_chats(self):
        subject = {"id": str(uuid4()), "name": "До переименования"}
        self.store.request("create_subject", self.token, subject, self.owner)
        chat = self.store.request("save", self.token, {**self.chat, "subjectId": subject["id"]}, self.owner)[0]["chat"]
        start = Barrier(2)

        def rename(name):
            start.wait(timeout=5)
            try:
                result, _ = self.store.request("rename_subject", self.token,
                                               {**subject, "name": name, "expectedName": subject["name"]}, self.owner)
                return result["subject"]
            except AccountError as error:
                return error

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(rename, [" Базы данных ", "Анализ данных "]))
        winner, = (item for item in results if isinstance(item, dict))
        conflict, = (item for item in results if isinstance(item, AccountError))
        self.assertIn(winner["name"], ("Базы данных", "Анализ данных"))
        self.assertEqual((conflict.status, conflict.code, conflict.details), (409, "subject_conflict", {"subject": winner}))
        retry, _ = self.store.request("rename_subject", self.token, {**winner, "expectedName": subject["name"]}, self.owner)
        self.assertEqual(retry["subject"], winner)
        account, _ = self.store.request("account", self.token)
        self.assertEqual(account["subjects"], [winner])
        self.assertEqual(account["chats"], [chat])

    def test_rename_checks_owner_expected_name_and_limits(self):
        subject = {"id": str(uuid4()), "name": "Базы данных"}
        self.store.request("create_subject", self.token, subject, self.owner)
        self.store.request("save", self.token, self.chat, self.owner)
        other, other_token = self.store.request("account")
        for action, item, key, expected, limit in (
            ("rename_subject", subject, "name", "expectedName", 80),
            ("rename_chat", self.chat, "title", "expectedTitle", 200),
        ):
            rename = {"id": item["id"], key: "Новое", expected: item[key]}
            for token, owner, code in ((self.token, None, "account_changed"),
                                       (other_token, self.owner, "account_changed"),
                                       (other_token, other["profile"]["id"], "subject_unavailable" if key == "name" else "chat_unavailable")):
                with self.subTest(action=action, code=code), self.assertRaises(AccountError) as denied:
                    self.store.request(action, token, rename, owner)
                self.assertEqual((denied.exception.code, denied.exception.details), (code, {}))
            for field in (key, expected):
                for invalid in (None, "  ", "я" * (limit + 1)):
                    with self.subTest(action=action, field=field), self.assertRaises(AccountError) as bad:
                        self.store.request(action, self.token, {**rename, field: invalid}, self.owner)
                    self.assertEqual(bad.exception.status, 400)
            self.store.request(action, self.token, {**rename, key: " " + "я" * limit + " "}, self.owner)

    def test_http_origin_identity_and_cookie(self):
        def request(method, path, *, cookie=None, origin=None, data=None, owner=None):
            body = json.dumps(data or {}).encode()
            headers = Message()
            headers["Host"] = "localhost:8765"
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))
            if origin:
                headers["Origin"] = origin
            if cookie:
                headers["Cookie"] = cookie
            if owner:
                headers["X-Account-Id"] = owner
            handler = Mock(command=method, path=path, headers=headers, rfile=io.BytesIO(body), wfile=io.BytesIO())
            with patch("teaching_assistant.account_http.database_url", return_value=self.dsn):
                self.assertTrue(handle_account_request(handler))
            return handler

        opened = request("GET", "/api/account")
        opened.send_response.assert_called_once_with(200)
        headers = dict(call.args for call in opened.send_header.call_args_list)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        blocked = request("POST", "/api/account/profile", cookie=cookie, origin="http://localhost:9999")
        blocked.send_response.assert_called_once_with(403)
        no_owner = request("POST", "/api/chats/save", cookie=cookie, origin="http://localhost:8765", data=self.chat)
        no_owner.send_response.assert_called_once_with(409)
        self.assertEqual(json.loads(no_owner.wfile.getvalue())["code"], "account_changed")
        owner = json.loads(opened.wfile.getvalue())["profile"]["id"]
        subject = {"id": str(uuid4()), "name": "Базы данных"}
        created = request("POST", "/api/subjects/create", cookie=cookie, owner=owner, data=subject)
        created.send_response.assert_called_once_with(200)
        self.assertEqual(json.loads(created.wfile.getvalue()), {"subject": subject})
        for path, payload in (
            ("/api/subjects/rename", {**subject, "name": "SQL", "expectedName": subject["name"]}),
            ("/api/chats/rename", {"id": "unavailable", "title": "SQL", "expectedTitle": "Базы"}),
        ):
            cross_origin = request("POST", path, cookie=cookie, owner=owner, data=payload, origin="http://localhost:9999")
            cross_origin.send_response.assert_called_once_with(403)
            missing_owner = request("POST", path, cookie=cookie, data=payload)
            missing_owner.send_response.assert_called_once_with(409)
            same_origin = request("POST", path, cookie=cookie, owner=owner, data=payload, origin="http://localhost:8765")
            same_origin.send_response.assert_called_once_with(200 if path.startswith("/api/subjects/") else 404)
        target = {"id": self.chat["id"], "revision": 0}
        bad_origin = request("POST", "/api/chats/delete", cookie=cookie, origin="http://localhost:9999",
                             owner=owner, data=target)
        bad_origin.send_response.assert_called_once_with(403)
        missing_owner = request("POST", "/api/chats/delete", cookie=cookie, data=target)
        missing_owner.send_response.assert_called_once_with(409)
        deleted = request("POST", "/api/chats/delete", cookie=cookie, owner=owner, data=target)
        deleted.send_response.assert_called_once_with(200)
        self.assertEqual(json.loads(deleted.wfile.getvalue()), {"id": self.chat["id"], "deleted": True})


class AccountMigrationTests(unittest.TestCase):
    def test_concurrent_initial_migration_and_reopen(self):
        dsn = isolated_database(self)
        barrier = Barrier(2)

        def install(_):
            barrier.wait(timeout=5)
            migrate(dsn)

        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(install, range(2)))
        store = AccountStore(dsn)
        state, token = store.request("account")
        migrate(dsn)
        self.assertEqual(store.request("account", token)[0], state)
        with connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) AS n FROM schema_migrations WHERE version=1").fetchone()["n"], 1)

    def test_old_database_can_be_imported_with_or_without_sessions_and_rehashed_on_login(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        source = Path(temp) / "legacy.sqlite3"
        token = "a" * 43
        password = "ранее созданный пароль"
        salt = bytes(range(16))
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
        messages = [{"role": "user", "text": "вопрос"}]
        with closing(sqlite3.connect(source)) as db, db:
            db.executescript("""
                CREATE TABLE profiles (id, login, display_name, salt, digest);
                CREATE TABLE sessions (token_hash, owner, expires);
                CREATE TABLE chats (id, owner, title, model_id, messages, updated_at, revision);
            """)
            db.execute("INSERT INTO profiles VALUES ('old', 'teacher', 'Имя', ?, ?)", (salt, digest))
            db.execute("INSERT INTO sessions VALUES (?, 'old', ?)", (session_key(token), int(time.time()) + 3600))
            db.execute("INSERT INTO chats VALUES ('c', 'old', 'До переезда', 'demo', ?, '2026-11-30T01:00:00Z', 4)",
                       (json.dumps(messages),))
        original = source.read_bytes()
        for skip in (False, True):
            with self.subTest(skip_sessions=skip):
                dsn = isolated_database(self)
                migrate(dsn)
                counts = import_accounts(source, dsn, skip_sessions=skip)
                self.assertEqual(counts["sessions"], 0 if skip else 1)
                with self.assertRaises(ImportRefused):
                    import_accounts(source, dsn, skip_sessions=skip)
                store = AccountStore(dsn)
                visible, _ = store.request("account", token)
                self.assertEqual(visible["profile"]["guest"], skip)
                _, guest = store.request("account")
                with self.assertRaises(AccountError):
                    store.request("login", guest, {"login": "teacher", "password": "другой пароль"})
                with connect(dsn) as db:
                    self.assertTrue(db.execute("SELECT password_hash FROM profiles WHERE id='old'").fetchone()["password_hash"].startswith("pbkdf2_sha256$"))
                state, _ = store.request("login", guest, {"login": "teacher", "password": password})
                self.assertEqual(state["profile"]["id"], "old")
                chat, = state["chats"]
                self.assertEqual((chat["messages"], chat["subjectId"], chat["revision"]), (messages, None, 4))
                with connect(dsn) as db:
                    self.assertTrue(db.execute("SELECT password_hash FROM profiles WHERE id='old'").fetchone()["password_hash"].startswith("$argon2id$"))
        self.assertEqual(source.read_bytes(), original)
