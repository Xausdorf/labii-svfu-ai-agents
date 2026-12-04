"""PostgreSQL accounts, opaque browser sessions and revisioned chat history."""

import hashlib
import hmac
import json
import re
import secrets
from threading import BoundedSemaphore
from time import sleep
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from psycopg.errors import LockNotAvailable, UniqueViolation
from psycopg.types.json import Jsonb

from .account_errors import AccountError
from .calendar_edits import apply_calendar_changes, delete_lesson, save_lesson
from .course_identity import link_calendar_course
from .chat_records import CHAT_ROWS, chat_record as _chat, owned_chat as _owned_chat, presentation_record
from .course_materials import MATERIAL_ACTIONS, authorize_upload, prepare_upload
from .db import connect
from .homework_store import HOMEWORK_ACTIONS
from .homework_submissions import SUBMISSION_ACTIONS
from .memory import observe_memories
from .presentation_store import PRESENTATION_ACTIONS


SESSION_LIFETIME = 30 * 24 * 60 * 60
MAX_CHAT_BYTES = 512 * 1024
LEGACY_PASSWORD_ROUNDS = 600_000
DEMO_LOGIN = "demo"
_PASSWORDS = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
_HASH_SLOTS = BoundedSemaphore(2)


def _text(value, name, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise AccountError(f"Проверьте поле «{name}» (до {maximum} символов).")
    return value.strip()


def _verify_password(stored: str | None, password: str) -> bool:
    if stored is None:
        _PASSWORDS.hash(password)  # Match the work for a missing login.
        return False
    if stored.startswith("pbkdf2_sha256$"):
        _, salt, digest = stored.split("$")
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), LEGACY_PASSWORD_ROUNDS)
        return hmac.compare_digest(bytes.fromhex(digest), actual)
    try:
        return _PASSWORDS.verify(stored, password)
    except VerificationError:
        return False


def _login_name(value):
    login = _text(value, "Логин", 48).casefold()
    if not re.fullmatch(r"[\w.-]{3,48}", login):
        raise AccountError("Логин должен содержать 3–48 букв, цифр, точек, дефисов или подчёркиваний.")
    return login


def _check_password(value):
    if not isinstance(value, str) or not 8 <= len(value) <= 128:
        raise AccountError("Введите пароль длиной от 8 до 128 символов.")
    return value


def session_key(token):
    if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
        return None
    return hashlib.sha256(token.encode("ascii")).digest()


def _start_session(db, owner, guest_owner=None):
    token = secrets.token_urlsafe(32)
    db.execute("""DELETE FROM sessions WHERE token_hash IN (
        SELECT token_hash FROM sessions WHERE expires <= now() ORDER BY expires LIMIT 128 FOR UPDATE SKIP LOCKED
    )""")
    db.execute("""INSERT INTO sessions (token_hash, owner, expires, guest_owner)
                  VALUES (%s, %s, now() + make_interval(secs => %s), %s)""",
               (session_key(token), owner, SESSION_LIFETIME, guest_owner))
    return token


def _new_guest(db):
    owner = uuid4().hex
    db.execute("INSERT INTO profiles (id, display_name) VALUES (%s, %s)", (owner, "Гость"))
    return owner


def _snapshot(db, owner):
    profile = db.execute("""SELECT id, login, display_name,
        EXISTS (SELECT 1 FROM demo_accounts d WHERE d.profile_id=p.id) AS demo
        FROM profiles p WHERE id=%s FOR SHARE""", (owner,)).fetchone()
    subjects = db.execute("SELECT id::text, name FROM subjects WHERE owner = %s ORDER BY position", (owner,))
    rows = db.execute(CHAT_ROWS + " WHERE c.owner = %s ORDER BY c.updated_at DESC, c.id", (owner,)).fetchall()
    return {
        "profile": {"id": profile["id"], "login": profile["login"], "displayName": profile["display_name"],
                    "guest": profile["login"] is None, "demo": profile["demo"]},
        "subjects": [dict(row) for row in subjects],
        "chats": [_chat(row) for row in rows],
        "presentations": [presentation_record(row) for row in rows if row["slides"]],
    }


def _subject_id(value):
    if not isinstance(value, str) or len(value) > 36:
        raise AccountError("Проверьте идентификатор предмета.")
    try:
        return str(UUID(value))
    except ValueError:
        raise AccountError("Проверьте идентификатор предмета.") from None


def _title(value, maximum):
    value = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(value) <= maximum:
        raise AccountError(f"Введите название длиной от 1 до {maximum} символов.")
    return value


def _create_subject(db, owner, data):
    subject_id = _subject_id(data.get("id"))
    name = _title(data.get("name"), 80)
    db.execute("INSERT INTO subjects (id, owner, name) VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
               (subject_id, owner, name))
    existing = db.execute("SELECT owner, name FROM subjects WHERE id=%s", (subject_id,)).fetchone()
    if existing["owner"] != owner:
        raise AccountError("Предмет недоступен.", 404, "subject_unavailable")
    elif existing["name"] != name:
        raise AccountError("У этого предмета уже есть другое название.", 409, "subject_conflict")
    return {"subject": {"id": subject_id, "name": name}}


def _rename_subject(db, owner, data):
    subject_id = _subject_id(data.get("id"))
    name = _title(data.get("name"), 80)
    current = db.execute("SELECT id::text, name FROM subjects WHERE id=%s AND owner=%s", (subject_id, owner)).fetchone()
    if current is None:
        raise AccountError("Предмет недоступен.", 404, "subject_unavailable")
    expected = _title(data.get("expectedName"), max(80, len(current["name"])))
    if current["name"] == name:
        return {"subject": dict(current)}
    if current["name"] != expected:
        raise AccountError("Название предмета уже изменилось.", 409, "subject_conflict", subject=dict(current))
    db.execute("UPDATE subjects SET name=%s WHERE id=%s AND owner=%s", (name, subject_id, owner))
    return {"subject": {"id": subject_id, "name": name}}


def _chat_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", value):
        raise AccountError("Проверьте идентификатор чата.")
    return value


def _chat_version(data, default_revision=None):
    chat_id = _chat_id(data.get("id"))
    revision = data.get("revision", default_revision)
    if type(revision) is not int or revision < 0:
        raise AccountError("Проверьте версию чата.")
    return chat_id, revision


def _was_deleted(db, owner, chat_id):
    return db.execute("SELECT 1 FROM deleted_chats WHERE owner=%s AND id=%s", (owner, chat_id)).fetchone() is not None


def _revision_conflict(existing):
    return AccountError("Версия чата изменилась. Загрузите актуальную историю.", 409, "revision_conflict",
                        chat=_chat(existing) if existing else None)


def _rename_chat(db, owner, data):
    chat_id = _chat_id(data.get("id"))
    title = _title(data.get("title"), 200)
    expected = _title(data.get("expectedTitle"), 200)
    if _was_deleted(db, owner, chat_id):
        raise AccountError("Этот чат уже удалён.", 410, "chat_deleted")
    existing = _owned_chat(db, owner, chat_id)
    if existing is None:
        raise AccountError("Чат недоступен.", 404, "chat_unavailable")
    chat = _chat(existing)
    if chat["title"] == title:
        return {"chat": chat}
    if chat["title"] != expected:
        raise AccountError("Название чата уже изменилось.", 409, "title_conflict", chat=chat)
    db.execute("UPDATE chats SET title=%s, revision=revision+1 WHERE id=%s AND owner=%s", (title, chat_id, owner))
    return {"chat": {**chat, "title": title, "revision": chat["revision"] + 1}}


def _delete_chat(db, owner, data):
    chat_id, revision = _chat_version(data)
    result = {"id": chat_id, "deleted": True}
    if _was_deleted(db, owner, chat_id):
        return result
    existing = _owned_chat(db, owner, chat_id)
    if existing is None and revision:
        raise AccountError("Чат недоступен.", 404, "chat_unavailable")
    if existing and revision != existing["revision"]:
        raise _revision_conflict(existing)
    # A revision-zero delete can arrive before the first save from another tab.
    db.execute("INSERT INTO deleted_chats (owner, id) VALUES (%s, %s)", (owner, chat_id))
    db.execute("DELETE FROM chats WHERE owner=%s AND id=%s", (owner, chat_id))
    return result


def _save_chat(db, owner, data):
    chat_id, revision = _chat_version(data, default_revision=0)
    if _was_deleted(db, owner, chat_id):
        raise AccountError("Этот чат уже удалён.", 410, "chat_deleted")
    title = _title(data.get("title"), 200)
    model_id = data.get("modelId")
    if model_id is not None and (not isinstance(model_id, str) or len(model_id) > 200):
        raise AccountError("Проверьте название модели.")
    messages = data.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= 1000:
        raise AccountError("В чате должно быть от 1 до 1000 сообщений.")
    for message in messages:
        if (not isinstance(message, dict) or message.get("role") not in ("user", "assistant", "service")
                or not isinstance(message.get("text"), str) or not message["text"].strip()):
            raise AccountError("Проверьте роль и текст каждого сообщения.")
    serialized = json.dumps(messages, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)
    size = len(serialized.encode("utf-8"))
    if size > MAX_CHAT_BYTES:
        raise AccountError("История этого чата слишком велика. Начните новый чат.", 413)
    existing = _owned_chat(db, owner, chat_id)
    subject_id = str(existing["subject_id"]) if existing and existing["subject_id"] else None
    if existing and existing["brief"] is not None:
        raise AccountError("Откройте чат презентации, чтобы сохранить правки.", 409, "presentation_chat")
    previous_subject_id = subject_id
    if "subjectId" in data:
        subject_id = data["subjectId"]
        if subject_id is not None:
            subject_id = _subject_id(subject_id)
            if not db.execute("SELECT 1 FROM subjects WHERE id=%s AND owner=%s", (subject_id, owner)).fetchone():
                raise AccountError("Предмет недоступен.", 404, "subject_unavailable")
    current = existing["revision"] if existing else 0
    if (existing and revision in (current, current - 1)
            and previous_subject_id == subject_id and title == existing["title"] and model_id == existing["model_id"]
            and serialized == json.dumps(existing["messages"], ensure_ascii=False, separators=(",", ":"), sort_keys=True)):
        return {"chat": _chat(existing)}
    if revision != current:
        raise _revision_conflict(existing)
    fields = (title, model_id, subject_id, Jsonb(messages), current + 1, chat_id, owner)
    if existing:
        row = db.execute("""UPDATE chats SET title=%s, model_id=%s, subject_id=%s, messages=%s,
                            revision=%s, updated_at=clock_timestamp() WHERE id=%s AND owner=%s RETURNING *""", fields).fetchone()
    else:
        row = db.execute("""INSERT INTO chats (title, model_id, subject_id, messages, revision, id, owner, updated_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, clock_timestamp())
                            ON CONFLICT (id) DO NOTHING RETURNING *""", fields).fetchone()
        if row is None:
            raise AccountError("Чат недоступен.", 404, "chat_unavailable")
    return {"chat": _chat(row)}


_OWNED_ACTIONS = {
    **MATERIAL_ACTIONS,
    **HOMEWORK_ACTIONS,
    **SUBMISSION_ACTIONS,
    **PRESENTATION_ACTIONS,
    "observe_memories": observe_memories,
    "save": _save_chat, "delete": _delete_chat, "rename_chat": _rename_chat,
    "create_subject": _create_subject, "rename_subject": _rename_subject,
    "link_calendar_course": link_calendar_course,
    "save_lesson": save_lesson, "delete_lesson": delete_lesson, "apply_calendar": apply_calendar_changes,
}


class AccountStore:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def connect(self):
        return connect(self.dsn)

    def request(self, action, token=None, data=None, expected_owner=None):
        """Return (response, replacement cookie). Ownership comes only from the session."""
        data = {} if data is None else data
        if not isinstance(data, dict):
            raise AccountError("Ожидается объект JSON.")
        key = session_key(token)
        if action == "materials_upload":
            with self.connect() as db:
                course = authorize_upload(db, key, expected_owner, data)
            data = prepare_upload(course, data)
        with self.connect() as db:
            session = db.execute("""SELECT owner, guest_owner FROM sessions
                WHERE token_hash = %s AND expires > now() FOR UPDATE""", (key,)).fetchone()
            owner = session["owner"] if session else None
            if expected_owner is not None and expected_owner != owner:
                raise AccountError("Активный профиль изменился. Обновите страницу.", 409, "account_changed")
            if action in _OWNED_ACTIONS and not expected_owner:
                raise AccountError("Перед изменением данных загрузите профиль.", 409, "account_changed")
            replacement = None
            if action == "account":
                if owner is None:
                    owner = _new_guest(db)
                    replacement = _start_session(db, owner)
            else:
                if owner is None:
                    raise AccountError("Сессия завершена. Загрузите профиль.", 401, "session_expired")
                if action in _OWNED_ACTIONS:
                    # Separate browser sessions for one owner must agree on revision and tombstones.
                    profile = db.execute("SELECT login FROM profiles WHERE id=%s FOR UPDATE", (owner,)).fetchone()
                    if (action in HOMEWORK_ACTIONS or action in SUBMISSION_ACTIONS) and profile["login"] is None:
                        raise AccountError("Войдите в аккаунт, чтобы открыть задания.", 401, "login_required")
                    if action in MATERIAL_ACTIONS and profile["login"] is None:
                        raise AccountError("Войдите в аккаунт, чтобы открыть материалы курса.", 401, "login_required")
                    return _OWNED_ACTIONS[action](db, owner, data), None
                if action == "profile":
                    name = _text(data.get("displayName"), "Имя", 80)
                    db.execute("UPDATE profiles SET display_name = %s WHERE id = %s", (name, owner))
                elif action in ("register", "login", "logout"):
                    return_guest = None
                    if action == "logout":
                        guest = db.execute("SELECT id FROM profiles WHERE id=%s AND login IS NULL FOR UPDATE",
                                          (session["guest_owner"],)).fetchone() if session["guest_owner"] else None
                        owner = guest["id"] if guest else _new_guest(db)
                    else:
                        if action == "login":
                            old_login = db.execute("SELECT login FROM profiles WHERE id=%s", (owner,)).fetchone()["login"]
                            return_guest = owner if old_login is None else session["guest_owner"]
                        owner = self._authenticate(db, owner, action, data)
                    db.execute("DELETE FROM sessions WHERE token_hash = %s", (key,))
                    replacement = _start_session(db, owner, return_guest)
                else:
                    raise AccountError("Действие не найдено.", 404)
            return _snapshot(db, owner), replacement

    def reset_password(self, login, password):
        """Operator-only recovery. There is deliberately no HTTP action for this method."""
        login, password = _login_name(login), _check_password(password)
        with _HASH_SLOTS:
            encoded = _PASSWORDS.hash(password)
        for attempt in range(4):
            try:
                with self.connect() as db:
                    row = db.execute("SELECT id FROM profiles WHERE login=%s FOR UPDATE", (login,)).fetchone()
                    if not row:
                        raise AccountError("Профиль с этим логином не найден.")
                    # A browser may already hold a session while waiting for this profile.
                    # Release the profile and retry instead of waiting in the reverse lock order.
                    db.execute("SELECT token_hash FROM sessions WHERE owner=%s FOR UPDATE NOWAIT", (row["id"],))
                    db.execute("UPDATE profiles SET password_hash=%s WHERE id=%s", (encoded, row["id"]))
                    db.execute("DELETE FROM sessions WHERE owner=%s", (row["id"],))
                return
            except LockNotAvailable:
                if attempt == 3:
                    raise AccountError("Профиль занят. Повторите смену пароля через несколько секунд.") from None
                sleep(.1 * (attempt + 1))

    def _authenticate(self, db, owner, action, data):
        login = _login_name(data.get("login"))
        password = _check_password(data.get("password"))
        if action == "login":
            row = db.execute("SELECT id, password_hash FROM profiles WHERE login=%s FOR UPDATE", (login,)).fetchone()
            stored = row["password_hash"] if row else None
            with _HASH_SLOTS:
                if not _verify_password(stored, password):
                    raise AccountError("Неверный логин или пароль.", 401, "invalid_credentials")
                if stored.startswith("pbkdf2_sha256$") or _PASSWORDS.check_needs_rehash(stored):
                    db.execute("UPDATE profiles SET password_hash=%s WHERE id=%s", (_PASSWORDS.hash(password), row["id"]))
            return row["id"]
        if login == DEMO_LOGIN:
            raise AccountError("Этот логин уже используется.", 409, "login_taken")
        if db.execute("SELECT login FROM profiles WHERE id=%s FOR UPDATE", (owner,)).fetchone()["login"] is not None:
            raise AccountError("Для регистрации выйдите из действующей учётной записи.", 409)
        name = _text(data.get("displayName"), "Имя", 80)
        try:
            with _HASH_SLOTS:
                password_hash = _PASSWORDS.hash(password)
            db.execute("UPDATE profiles SET login=%s, display_name=%s, password_hash=%s WHERE id=%s",
                       (login, name, password_hash, owner))
        except UniqueViolation:
            raise AccountError("Этот логин уже используется.", 409, "login_taken") from None
        return owner
