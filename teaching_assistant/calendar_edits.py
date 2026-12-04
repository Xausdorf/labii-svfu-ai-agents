"""Personal schedule changes. AccountStore locks the session and profile before each write."""

import json
import re
from uuid import NAMESPACE_URL, UUID, uuid5

from .account_errors import AccountError
from .calendar_queries import PERSONAL_CTE, SCHEDULE_ROWS, VISIBLE_COURSES
from .course_identity import available_course, check_retired_course, course_by_title, courses_by_title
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


def _lesson_course(db, owner, data, name, original=None, previous=None, saved_course=None):
    if data.get("courseId") is not None:
        return available_course(db, owner, data["courseId"])
    if saved_course and name in (saved_course["name"], previous["course_name"]):
        return saved_course
    if original and original["name"] == name:
        return original
    return course_by_title(db, owner, name)


def save_lesson(db, owner, data):
    ident, revision, source, original, previous = _context(db, owner, data)
    fields = _fields(data)
    current = previous["revision"] if previous else 0
    if previous:
        if previous["deleted"]:
            raise AccountError("Занятие уже удалено.", 410, "calendar_deleted")
    elif revision and not original:
        raise AccountError("Занятие недоступно.", 404, "lesson_unavailable")
    saved_course = db.execute(_FOR_OWNER + PERSONAL_CTE + """
        SELECT course_id AS id, course AS name FROM personal WHERE id=%s
    """, (owner, ident)).fetchone() if previous else None
    course = _lesson_course(db, owner, data, fields[0], original, previous, saved_course)
    if saved_course and course["id"] == saved_course["id"]:
        prior_fields = tuple(previous[k] for k in ("group_code", "starts_at", "ends_at", "topic", "kind", "room"))
        if fields[1:] == prior_fields and revision in (current, current - 1):
            return {"id": ident, "revision": current}
    if revision != current:
        raise _conflict()

    course_id = course["id"]
    check_retired_course(db, owner, course_id)
    subject = course_id.removeprefix("subject:") if course_id.startswith("subject:") else None
    linked = course_id.removeprefix("retired:") if not course_id.startswith(("subject:", "personal:")) else None
    db.execute("""INSERT INTO calendar_edits
                    (owner, id, source_lesson_id, revision, linked_course_id, subject_id, course_name, group_code,
                     starts_at, ends_at, topic, kind, room)
                  VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                  ON CONFLICT (owner, id) DO UPDATE SET
                    revision=excluded.revision, linked_course_id=excluded.linked_course_id, subject_id=excluded.subject_id,
                    course_name=excluded.course_name, group_code=excluded.group_code,
                    starts_at=excluded.starts_at, ends_at=excluded.ends_at, topic=excluded.topic,
                    kind=excluded.kind, room=excluded.room""",
               (owner, ident, source, current + 1, linked, subject, course["name"], *fields[1:]))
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
                    linked_course_id=NULL, subject_id=NULL, course_name=NULL, starts_at=NULL, ends_at=NULL,
                    group_code='', topic='', kind='', room=''""",
               (owner, ident, source, current + 1))
    return {"id": ident, "revision": current + 1}


def _fold(text):
    return " ".join(text.casefold().split())


def _import_id(owner, course, group, start, version):
    key = [f"calendar/create/{version}", owner, course, _fold(group), start.isoformat()]
    return "personal:" + str(uuid5(NAMESPACE_URL, json.dumps(key)))


def _create_once(db, owner, lesson):
    name, group, start, end, topic, kind, room = _fields(lesson)
    course = _lesson_course(db, owner, lesson, name)
    course_id = course["id"]
    ident = _import_id(owner, course_id, group, start, "v2")
    rows = db.execute(_FOR_OWNER + SCHEDULE_ROWS + " WHERE l.starts_at = %s", (owner, start)).fetchall()
    for row in rows:
        if row["course_id"] != course_id or _fold(row["group"]) != _fold(group):
            continue
        if end != row["end"] or any(new and old and _fold(new) != _fold(old) for new, old in (
            (topic, row["topic"]), (kind, row["kind"]), (room, row["room"]),
        )):
            raise AccountError(f"На это время уже есть занятие «{course['name']}» с другими данными. "
                               "Откройте его в календаре, чтобы внести правку.", 409, "calendar_conflict")
        return False
    # Retrying an import after a teacher moved or deleted its entry must preserve that edit.
    legacy_names = set()
    # Older imports used the title in their ID. A tombstone with no course reference can only
    # match an explicit selection when that title identifies the selected course unambiguously.
    if lesson.get("courseId") is None or courses_by_title(db, owner, name) == [course]:
        legacy_names.add(name)
    ids = [ident]
    if course_id.startswith("subject:"):
        aliases = db.execute("""SELECT legacy_id FROM personal_course_aliases
            WHERE owner=%s AND subject_id=%s""", (owner, course_id[8:])).fetchall()
        legacy_names.update(alias["legacy_id"][9:] for alias in aliases if alias["legacy_id"].startswith("personal:"))
        ids.extend(_import_id(owner, alias["legacy_id"], group, start, "v2") for alias in aliases)
    ids.extend(_import_id(owner, _fold(old), group, start, "v1") for old in legacy_names)
    if db.execute("SELECT 1 FROM calendar_edits WHERE owner=%s AND id=ANY(%s)", (owner, ids)).fetchone():
        return False
    save_lesson(db, owner, {**lesson, "id": ident, "revision": 0, "courseId": course_id})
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
            raise AccountError(f"Изменение №{number}. {exc}", exc.status, exc.code, **exc.details) from exc
    return {"applied": applied, "skipped": len(changes) - applied}
