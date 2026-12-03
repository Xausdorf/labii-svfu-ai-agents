"""Personal schedule changes. AccountStore locks the session and profile before each write."""

import json
import re
from uuid import NAMESPACE_URL, UUID, uuid5

from .account_errors import AccountError
from .calendar_queries import SCHEDULE_ROWS, VISIBLE_COURSES
from .courses import _lesson_time


_FOR_OWNER = "WITH viewer(owner) AS (VALUES (%s::text)), " + VISIBLE_COURSES


def _reference(data):
    ident, revision = data.get("id"), data.get("revision")
    if type(revision) is not int or not 0 <= revision < 2**63:
        raise AccountError("Проверьте версию занятия.")
    if isinstance(ident, str) and len(ident) <= 50:
        if re.fullmatch(r"catalog:[1-9][0-9]{0,18}", ident):
            source = int(ident[8:])
            if source < 2**63:
                return ident, revision, source
        if ident.startswith("personal:"):
            try:
                if str(UUID(ident[9:])) == ident[9:]:
                    return ident, revision, None
            except ValueError:
                pass
    raise AccountError("Проверьте идентификатор занятия.")


def _context(db, owner, data):
    ident, revision, source = _reference(data)
    original = None
    if source is not None:
        original = db.execute(_FOR_OWNER + """
            SELECT c.id, c.name FROM catalog_lessons l JOIN catalog_courses c ON c.id = l.course_id
            WHERE l.id = %s AND (c.id IN (SELECT id FROM visible) OR (c.public_demo AND EXISTS (
                SELECT 1 FROM calendar_edits e JOIN viewer v ON e.owner=v.owner
                WHERE e.source_lesson_id=l.id
            )))
        """, (owner, source)).fetchone()
        if not original:
            raise AccountError("Занятие недоступно.", 404, "lesson_unavailable")
    previous = db.execute("SELECT * FROM calendar_edits WHERE owner = %s AND id = %s",
                          (owner, ident)).fetchone()
    return ident, revision, source, original, previous


def _text(data, field, limit):
    value = data.get(field, "")
    if not isinstance(value, str) or "\x00" in value or len(value.strip()) > limit:
        raise AccountError("Проверьте текст и длину полей занятия.")
    return value.strip()


def _fields(data):
    course = _text(data, "course", 200)
    if not course:
        raise AccountError("Введите название предмета.")
    try:
        start, end = (_lesson_time(data.get(key)) for key in ("start", "end"))
    except (OverflowError, TypeError, ValueError):
        raise AccountError("Укажите дату и время со смещением UTC.") from None
    if end <= start:
        raise AccountError("Занятие должно заканчиваться после начала.")
    return (course, _text(data, "group", 80), start, end, _text(data, "topic", 300),
            _text(data, "kind", 100), _text(data, "room", 120))


def _conflict():
    return AccountError("Занятие изменилось. Обновите расписание и повторите правку.", 409, "calendar_conflict")


def save_lesson(db, owner, data):
    ident, revision, source, original, previous = _context(db, owner, data)
    fields = _fields(data)
    current = previous["revision"] if previous else 0
    if previous:
        if previous["deleted"]:
            raise AccountError("Занятие уже удалено.", 410, "calendar_deleted")
        prior_fields = tuple(previous[k] for k in
                             ("course_name", "group_code", "starts_at", "ends_at", "topic", "kind", "room"))
        if fields == prior_fields and revision in (current, current - 1):
            return {"id": ident, "revision": current}
    elif revision and not original:
        raise AccountError("Занятие недоступно.", 404, "lesson_unavailable")
    if revision != current:
        raise _conflict()

    # Keep the original course even when two accessible courses have the same title.
    if original and original["name"] == fields[0]:
        linked = original["id"]
    else:
        matches = db.execute(_FOR_OWNER + " SELECT id FROM visible WHERE name = %s LIMIT 2",
                             (owner, fields[0])).fetchall()
        linked = matches[0]["id"] if len(matches) == 1 else None
    db.execute("""INSERT INTO calendar_edits
                    (owner, id, source_lesson_id, revision, linked_course_id, course_name, group_code,
                     starts_at, ends_at, topic, kind, room)
                  VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                  ON CONFLICT (owner, id) DO UPDATE SET
                    revision=excluded.revision, linked_course_id=excluded.linked_course_id,
                    course_name=excluded.course_name, group_code=excluded.group_code,
                    starts_at=excluded.starts_at, ends_at=excluded.ends_at, topic=excluded.topic,
                    kind=excluded.kind, room=excluded.room""",
               (owner, ident, source, current + 1, linked, *fields))
    return {"id": ident, "revision": current + 1}


def delete_lesson(db, owner, data):
    ident, revision, source, original, previous = _context(db, owner, data)
    if not original and not previous:
        raise AccountError("Занятие недоступно.", 404, "lesson_unavailable")
    current = previous["revision"] if previous else 0
    if previous and previous["deleted"]:
        return {"id": ident, "revision": current}
    if current != revision:
        raise _conflict()
    db.execute("""INSERT INTO calendar_edits (owner, id, source_lesson_id, revision, deleted)
                  VALUES (%s, %s, %s, %s, true)
                  ON CONFLICT (owner, id) DO UPDATE SET revision=excluded.revision, deleted=true,
                    linked_course_id=NULL, course_name=NULL, starts_at=NULL, ends_at=NULL,
                    group_code='', topic='', kind='', room=''""",
               (owner, ident, source, current + 1))
    return {"id": ident, "revision": current + 1}


def _fold(text):
    return " ".join(text.casefold().split())


def _create_once(db, owner, lesson):
    course, group, start, end, topic, kind, room = _fields(lesson)
    key = [_fold(course), _fold(group), start.isoformat()]
    ident = "personal:" + str(uuid5(NAMESPACE_URL, json.dumps(["calendar/create/v1", owner, *key])))
    rows = db.execute(_FOR_OWNER + SCHEDULE_ROWS + " WHERE l.starts_at = %s", (owner, start)).fetchall()
    for row in rows:
        if (_fold(row["course"]), _fold(row["group"])) != tuple(key[:2]):
            continue
        if end != row["end"] or any(new and old and _fold(new) != _fold(old) for new, old in (
            (topic, row["topic"]), (kind, row["kind"]), (room, row["room"]),
        )):
            raise AccountError(f"На это время уже есть занятие «{course}» с другими данными. "
                               "Откройте его в календаре, чтобы внести правку.", 409, "calendar_conflict")
        return False
    # Retrying an import after a teacher moved or deleted its entry must preserve that edit.
    if db.execute("SELECT 1 FROM calendar_edits WHERE owner=%s AND id=%s", (owner, ident)).fetchone():
        return False
    save_lesson(db, owner, {**lesson, "id": ident, "revision": 0})
    return True


def apply_calendar_changes(db, owner, data):
    """Apply the selected preview rows in the profile's existing locked transaction."""
    changes = data.get("changes")
    if not isinstance(changes, list) or not 1 <= len(changes) <= 100:
        raise AccountError("Выберите от 1 до 100 изменений расписания.")
    applied = 0
    touched = set()
    for number, change in enumerate(changes, 1):
        if not isinstance(change, dict) or not isinstance(change.get("lesson"), dict):
            raise AccountError(f"Проверьте изменение №{number}.")
        action, lesson = change.get("action"), change["lesson"]
        try:
            if action == "create":
                applied += _create_once(db, owner, lesson)
                continue
            if action not in ("update", "delete"):
                raise AccountError("Неизвестное действие с занятием.")
            ident, _, source, _, previous = _context(db, owner, lesson)
            if source is None and previous is None:
                raise AccountError("Занятие недоступно.", 404, "lesson_unavailable")
            if ident in touched:
                raise AccountError("Для одного занятия выбрано несколько действий.")
            touched.add(ident)
            operation = save_lesson if action == "update" else delete_lesson
            result = operation(db, owner, lesson)
            applied += result["revision"] != (previous["revision"] if previous else 0)
        except AccountError as exc:
            raise AccountError(f"Изменение №{number}. {exc}", exc.status, exc.code) from exc
    return {"applied": applied, "skipped": len(changes) - applied}
