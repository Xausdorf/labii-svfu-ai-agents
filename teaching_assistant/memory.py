"""Private storage for observations inferred from a teacher's conversation."""

import re
import unicodedata
from datetime import datetime
from uuid import UUID, uuid4

from .account_errors import AccountError


MAX_NOTE_LENGTH = 240
MAX_SCOPE_NOTES = 12
MAX_OWNER_NOTES = 60


def memory_subject(value):
    if value is None:
        return None
    if isinstance(value, str) and len(value) <= 36:
        try:
            return UUID(value)
        except ValueError:
            pass
    raise AccountError("Проверьте идентификатор предмета.")


def _observation(item, subject):
    if not isinstance(item, dict) or item.get("scope") not in ("profile", "subject"):
        raise ValueError("Неизвестная область памяти.")
    if item["scope"] == "subject" and subject is None:
        raise ValueError("Для наблюдения по курсу нужен предмет.")
    key, text = item.get("key"), item.get("text")
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,120}", key):
        raise ValueError("Некорректный ключ наблюдения.")
    text = unicodedata.normalize("NFC", " ".join(text.split())) if isinstance(text, str) else ""
    if not 1 <= len(text) <= MAX_NOTE_LENGTH or any(unicodedata.category(c) in {"Cc", "Cs"} for c in text):
        raise ValueError("Некорректный текст наблюдения.")
    return (subject if item["scope"] == "subject" else None), key, text


def observe_memories(db, owner, data):
    """AccountStore locks the session and profile for this entire batch."""
    subject = memory_subject(data.get("subjectId"))
    at, items = data.get("observedAt"), data.get("observations")
    if not isinstance(at, datetime) or at.utcoffset() is None:
        raise ValueError("Нужно время исходной реплики с часовым поясом.")
    if not isinstance(items, list) or len(items) > 3:
        raise ValueError("Ожидается до трёх наблюдений.")
    observations = [_observation(item, subject) for item in items]
    if not observations:
        return {}
    if subject is not None and not db.execute(
        "SELECT 1 FROM subjects WHERE owner=%s AND id=%s", (owner, subject)
    ).fetchone():
        raise AccountError("Предмет недоступен.", 404, "subject_unavailable")

    for scope, key, text in observations:
        conflict = ("(owner, fact_key) WHERE subject_id IS NULL" if scope is None else
                    "(owner, subject_id, fact_key) WHERE subject_id IS NOT NULL")
        db.execute(f"""INSERT INTO teacher_memories (id, owner, subject_id, fact_key, note, observed_at)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT {conflict} AND fact_key IS NOT NULL
                       DO UPDATE SET note=EXCLUDED.note, observed_at=EXCLUDED.observed_at
                       WHERE teacher_memories.observed_at < EXCLUDED.observed_at""",
                   (uuid4(), owner, scope, key, text, at))

    # Rank the original observations, not their completion times. A late retry
    # cannot evict the correction that arrived while its model was answering.
    db.execute("""WITH ranked AS (
                     SELECT id, observed_at, subject_id, fact_key, row_number() OVER (
                         PARTITION BY subject_id ORDER BY observed_at DESC, fact_key
                     ) AS scope_rank FROM teacher_memories WHERE owner=%s AND fact_key IS NOT NULL
                 ), kept AS (
                     SELECT id FROM ranked WHERE scope_rank <= %s
                     ORDER BY observed_at DESC, subject_id NULLS FIRST, fact_key LIMIT %s
                 )
                 DELETE FROM teacher_memories WHERE owner=%s AND fact_key IS NOT NULL
                     AND id NOT IN (SELECT id FROM kept)""",
               (owner, MAX_SCOPE_NOTES, MAX_OWNER_NOTES, owner))
    return {}
