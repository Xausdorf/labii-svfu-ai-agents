"""Resolve the stable course IDs used by the teacher's workspace."""

from uuid import UUID, uuid4

from .account_errors import AccountError
from .calendar_queries import COURSE_DIRECTORY, COURSE_FOR_VIEWER, VISIBLE_COURSES


_VIEWER = "WITH viewer(owner) AS (VALUES (%s::text)), " + VISIBLE_COURSES
_DIRECTORY = _VIEWER + COURSE_DIRECTORY


def resolve_course_id(db, owner, course):
    """Translate a legacy course for this owner without changing saved references."""
    return db.execute(_VIEWER + "SELECT " + COURSE_FOR_VIEWER + " AS id",
                      (owner, course, course)).fetchone()["id"]


def available_course(db, owner, course):
    if not isinstance(course, str) or not course.strip() or len(course) > 220 or "\x00" in course:
        raise AccountError("Проверьте выбранный курс.")
    row = db.execute(_DIRECTORY + "SELECT id, name FROM course_directory WHERE id=" + COURSE_FOR_VIEWER,
                     (owner, course, course)).fetchone()
    if row is None:
        raise AccountError("Курс недоступен.", 404, "course_unavailable")
    return row


def check_retired_course(db, owner, course_id):
    if course_id.startswith("retired:") and db.execute(_VIEWER + "SELECT 1 FROM visible WHERE id=%s",
                                                     (owner, course_id[8:])).fetchone():
        raise AccountError("Курс снова доступен в каталоге. Выберите его в актуальном списке.",
                           409, "retired_course_restored")


def _create_course(db, owner, name, legacy_id):
    subject = uuid4()
    db.execute("INSERT INTO subjects (id, owner, name) VALUES (%s, %s, %s)", (subject, owner, name[:200]))
    db.execute("INSERT INTO personal_course_aliases VALUES (%s, %s, %s)", (owner, legacy_id, subject))
    return {"id": f"subject:{subject}", "name": name[:200]}


def _title_key(value):
    return " ".join(value.casefold().split())


def courses_by_title(db, owner, name):
    legacy = "personal:" + name
    known_id = resolve_course_id(db, owner, legacy)
    rows = db.execute(_DIRECTORY + "SELECT id, name FROM course_directory", (owner,)).fetchall()
    return [row for row in rows if row["id"] == known_id or _title_key(row["name"]) == _title_key(name)]


def course_by_title(db, owner, name):
    """Compatibility for old requests and import rows without an explicit selection."""
    matches = courses_by_title(db, owner, name)
    if len(matches) > 1:
        raise AccountError("Есть несколько курсов с таким названием. Выберите курс.",
                           409, "course_choice_required", courses=matches)
    if not matches or matches[0]["id"].startswith("personal:"):
        row = matches[0] if matches else {"id": "personal:" + name, "name": name}
        return _create_course(db, owner, row["name"], row["id"])
    return matches[0]


def link_calendar_course(db, owner, data):
    legacy = data.get("courseId")
    if not isinstance(legacy, str) or not legacy.startswith(("personal:", "retired:")) or not legacy.split(":", 1)[1]:
        raise AccountError("Выберите курс из прежнего расписания.")
    subject = data.get("subjectId")
    if subject is not None:
        try:
            subject = UUID(subject)
        except (AttributeError, TypeError, ValueError):
            raise AccountError("Выберите предмет, к которому нужно привязать занятия.") from None
        available_course(db, owner, f"subject:{subject}")
    resolved = available_course(db, owner, legacy)
    if resolved["id"] != legacy:
        if subject is not None and resolved["id"] != f"subject:{subject}":
            raise AccountError("Этот курс уже привязан. Обновите список курсов.", 409, "course_already_linked")
        return {"courseId": resolved["id"]}
    check_retired_course(db, owner, legacy)
    if subject is None:
        course = _create_course(db, owner, resolved["name"], legacy)["id"]
        subject = course.removeprefix("subject:")
    else:
        db.execute("INSERT INTO personal_course_aliases VALUES (%s, %s, %s)", (owner, legacy, subject))
        course = f"subject:{subject}"
    db.execute(_VIEWER + """ UPDATE calendar_edits e SET subject_id=%s, linked_course_id=NULL
        WHERE e.owner=%s AND COALESCE('retired:' || e.linked_course_id, 'personal:' || e.course_name)=%s
            AND e.subject_id IS NULL AND NOT e.deleted
            AND NOT EXISTS (SELECT 1 FROM visible WHERE id=e.linked_course_id)
    """, (owner, subject, owner, legacy))
    return {"courseId": course}
