"""Explicit profile and subject notes for the teaching assistant."""

import unicodedata
from uuid import UUID, uuid4

from .account_errors import AccountError


MAX_NOTE_LENGTH = 240
MAX_SCOPE_NOTES = 12
MAX_OWNER_NOTES = 60
_NOTE_COLUMNS = 'id::text, note AS text, subject_id::text AS "subjectId"'


def _identifier(value, message):
    if isinstance(value, str) and len(value) <= 36:
        try:
            return UUID(value)
        except ValueError:
            pass
    raise AccountError(message)


def memory_subject(value):
    if value is None:
        return None
    return _identifier(value, "Проверьте идентификатор предмета.")


def _note(value):
    text = unicodedata.normalize("NFC", " ".join(value.split())) if isinstance(value, str) else ""
    if not 1 <= len(text) <= MAX_NOTE_LENGTH or any(unicodedata.category(c) in {"Cc", "Cs"} for c in text):
        raise AccountError(f"Введите заметку длиной от 1 до {MAX_NOTE_LENGTH} символов.")
    return text


def list_memories(db, owner, data):
    rows = db.execute(f"""SELECT {_NOTE_COLUMNS} FROM teacher_memories WHERE owner=%s
                          ORDER BY created_at DESC, id""", (owner,)).fetchall()
    return {"memories": rows}


def save_memory(db, owner, data):
    text = _note(data.get("text"))
    subject = memory_subject(data.get("subjectId"))
    if subject is not None and not db.execute(
        "SELECT 1 FROM subjects WHERE owner=%s AND id=%s", (owner, subject)
    ).fetchone():
        raise AccountError("Предмет недоступен.", 404, "subject_unavailable")

    key = text.casefold()
    existing = db.execute(f"""SELECT {_NOTE_COLUMNS} FROM teacher_memories
                              WHERE owner=%s AND subject_id IS NOT DISTINCT FROM %s::uuid AND match_key=%s""",
                          (owner, subject, key)).fetchone()
    if existing:
        return {"memory": existing}

    # AccountStore holds a lock on this profile across the quota check and insert.
    counts = db.execute("""SELECT count(*) AS total,
                               count(*) FILTER (WHERE subject_id IS NOT DISTINCT FROM %s::uuid) AS scoped
                           FROM teacher_memories WHERE owner=%s""", (subject, owner)).fetchone()
    if counts["total"] >= MAX_OWNER_NOTES or counts["scoped"] >= MAX_SCOPE_NOTES:
        raise AccountError(f"Память заполнена. Можно сохранить до {MAX_SCOPE_NOTES} заметок в каждом разделе "
                           f"и до {MAX_OWNER_NOTES} всего. Удалите ненужную заметку.", 409, "memory_full")

    row = db.execute(f"""INSERT INTO teacher_memories(id, owner, subject_id, note, match_key)
                         VALUES (%s, %s, %s, %s, %s) RETURNING {_NOTE_COLUMNS}""",
                     (uuid4(), owner, subject, text, key)).fetchone()
    return {"memory": row}


def delete_memory(db, owner, data):
    note_id = _identifier(data.get("id"), "Проверьте идентификатор заметки.")
    db.execute("DELETE FROM teacher_memories WHERE id=%s AND owner=%s", (note_id, owner))
    return {"deleted": True}
