"""Versioned homework and reviews. The account boundary supplies the current owner."""

from datetime import datetime
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from .account_errors import AccountError
from .calendar_queries import PERSONAL_CTE, SCHEDULE_ROWS, VISIBLE_COURSES
from .course_materials import ACCOUNT_SOURCES
from .courses import YAKUTSK


OWNER_CATALOG = "WITH viewer AS (SELECT %s::text AS owner), " + VISIBLE_COURSES
RECIPIENTS = OWNER_CATALOG + PERSONAL_CTE + """,
    recipients AS (
        SELECT c.id, c.name, g.group_code FROM visible c
        JOIN catalog_course_groups g ON g.course_id = c.id
        UNION
        SELECT p.course_id, COALESCE(c.name, min(p.course)), p.group_code
        FROM personal p LEFT JOIN visible c ON c.id=p.course_id
        WHERE p.group_code <> '' GROUP BY p.course_id, c.name, p.group_code
    )
"""
MAX_SUBMISSION = 16000


def key(value):
    try:
        if isinstance(value, str) and len(value) == 36:
            return str(UUID(value))
    except ValueError:
        pass
    raise AccountError("Проверьте идентификатор записи.")


def text(value, label, limit, *, required=False):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value or (required and not value.strip()):
        raise AccountError(f"Проверьте поле «{label}». Допустимо до {limit} символов.")
    return value.strip()


def criteria(value):
    if not isinstance(value, list) or len(value) > 20:
        raise AccountError("Добавьте до 20 критериев.")
    result = []
    for item in value:
        if not isinstance(item, dict) or type(item.get("max")) is not int or not 1 <= item["max"] <= 100:
            raise AccountError("Укажите максимум от 1 до 100 для каждого критерия.")
        result.append({"title": text(item.get("title"), "Критерий", 180, required=True), "max": item["max"]})
    return result


def normalized_content(data):
    due = data.get("dueAt")
    if due:
        try:
            stamp = datetime.fromisoformat(due)
            if stamp.utcoffset() is None:
                raise ValueError
            due = stamp.astimezone(YAKUTSK).isoformat()
        except (TypeError, ValueError, OverflowError):
            raise AccountError("Укажите срок сдачи с часовым поясом.") from None
    ids = data.get("sourceIds", [])
    if not isinstance(ids, list) or len(ids) > 12:
        raise AccountError("Выберите до 12 источников.")
    return {
        "title": text(data.get("title"), "Название", 180, required=True),
        "body": text(data.get("body", ""), "Условие", 8000),
        "format": text(data.get("format", ""), "Формат сдачи", 240),
        "dueAt": due or None,
        "criteria": criteria(data.get("criteria", [])),
        "sourceIds": list(dict.fromkeys(text(item, "Источник", 500, required=True) for item in ids)),
        "lessonId": text(data.get("lessonId") or "", "Занятие", 128) or None,
        "aiDraft": data.get("aiDraft") is True,
    }


def assignment(row):
    return {**row["content"], "id": str(row["id"]), "subjectId": str(row["subject_id"]) if row["subject_id"] else None,
            "courseId": row["course_id"], "course": row["name"], "group": row["group_code"],
            "version": row["version"], "publicationId": str(row["id"]) if row["published_at"] else None,
            "publishedAt": row["published_at"].isoformat() if row["published_at"] else None}


def require_recipient(db, owner, course, group):
    if not db.execute(RECIPIENTS + "SELECT 1 FROM recipients WHERE id=%s AND group_code=%s",
                      (owner, course, group)).fetchone():
        raise AccountError("Курс или группа недоступны.", 404, "recipient_unavailable")


# Keep owned records accessible when their calendar group is no longer available.
RECIPIENT_NAME = "COALESCE(r.name, CASE WHEN a.course_id LIKE 'personal:%%' THEN substr(a.course_id, 10) ELSE a.course_id END)"


def current(db, owner, identifier, *, allow_inactive_recipient=False):
    row = db.execute(RECIPIENTS + f"""
        SELECT a.*, {RECIPIENT_NAME} AS name FROM homework_assignments a
        LEFT JOIN recipients r ON (r.id, r.group_code) = (a.course_id, a.group_code)
        WHERE a.owner=%s AND a.id=%s AND (%s OR r.id IS NOT NULL)
        LIMIT 1 FOR UPDATE OF a
    """, (owner, owner, identifier, allow_inactive_recipient)).fetchone()
    if not row:
        raise AccountError("Задание недоступно.", 404, "homework_unavailable")
    return row


def verify_version(row, data):
    if type(data.get("version")) is not int or row["version"] != data["version"]:
        raise AccountError("Задание изменилось. Откройте актуальную версию.", 409, "homework_conflict",
                           assignment=assignment(row))


def list_assignments(db, owner, data):
    subject = data.get("subjectId")
    rows = db.execute(RECIPIENTS + f"""
        SELECT DISTINCT ON (a.updated_at, a.id) a.id::text, a.subject_id::text AS "subjectId",
            a.content->>'title' AS title, a.content->>'dueAt' AS "dueAt", a.group_code AS "group",
            {RECIPIENT_NAME} AS course, CASE WHEN a.published_at IS NOT NULL THEN a.id::text END AS "publicationId"
        FROM homework_assignments a LEFT JOIN recipients r ON (r.id,r.group_code)=(a.course_id,a.group_code)
        WHERE a.owner=%s AND (%s::uuid IS NULL OR a.subject_id=%s)
        ORDER BY a.updated_at DESC, a.id DESC
    """, (owner, owner, key(subject) if subject else None, subject)).fetchall()
    return {"assignments": rows}


def detail(db, owner, data):
    row = current(db, owner, key(data.get("id")), allow_inactive_recipient=True)
    reviews = db.execute("""
        SELECT id::text, filename, assignment_version AS "assignmentVersion", updated_at::text AS "updatedAt"
        FROM homework_reviews WHERE assignment_id=%s ORDER BY updated_at DESC, id
    """, (row["id"],)).fetchall()
    sources = db.execute(ACCOUNT_SOURCES + """
        SELECT source_id AS id, document, section FROM material_sources
        WHERE course_id=%s AND source_id=ANY(%s) ORDER BY document, section
    """, (owner, row["course_id"], row["content"]["sourceIds"])).fetchall()
    return {"assignment": assignment(row), "reviews": reviews, "sources": sources}


def save(db, owner, data, *, generated=False):
    identifier = key(data.get("id"))
    version = data.get("version")
    if version == 0 and type(version) is int:
        existing = db.execute("SELECT id FROM homework_assignments WHERE id=%s AND owner=%s",
                              (identifier, owner)).fetchone()
        if existing and generated:
            return {"assignment": assignment(current(db, owner, identifier))}
        if existing:
            verify_version(current(db, owner, identifier), data)
    else:
        original = current(db, owner, identifier)
        verify_version(original, data)
        if original["published_at"]:
            raise AccountError("Опубликованное задание можно скопировать в черновик.", 409, "homework_published")
    content = normalized_content(data)
    subject = key(data["subjectId"]) if data.get("subjectId") else None
    if subject and not db.execute("SELECT 1 FROM subjects WHERE owner=%s AND id=%s", (owner, subject)).fetchone():
        raise AccountError("Предмет недоступен.", 404, "subject_unavailable")
    course = text(data.get("courseId"), "Курс", 180, required=True)
    group = text(data.get("group"), "Группа", 80, required=True)
    require_recipient(db, owner, course, group)
    actual = db.execute(ACCOUNT_SOURCES + """
        SELECT source_id FROM material_sources WHERE course_id=%s AND source_id=ANY(%s)
    """, (owner, course, content["sourceIds"])).fetchall()
    if len(actual) != len(content["sourceIds"]):
        raise AccountError("Проверьте источники выбранного курса.", 422, "invalid_homework_source")
    if version == 0:
        inserted = db.execute("""
            INSERT INTO homework_assignments (id, owner, subject_id, course_id, group_code, content, version)
            VALUES (%s,%s,%s,%s,%s,%s,1) ON CONFLICT (id) DO NOTHING RETURNING id
        """, (identifier, owner, subject, course, group, Jsonb(content))).fetchone()
        if not inserted:
            raise AccountError("Задание недоступно.", 404, "homework_unavailable")
    else:
        db.execute("""
            UPDATE homework_assignments SET subject_id=%s, course_id=%s, group_code=%s, content=%s,
                version=version+1, confirmation=NULL, updated_at=clock_timestamp() WHERE id=%s
        """, (subject, course, group, Jsonb(content), identifier))
    return {"assignment": assignment(current(db, owner, identifier))}


def delete(db, owner, data):
    row = current(db, owner, key(data.get("id")), allow_inactive_recipient=True)
    verify_version(row, data)
    if data.get("published") is not bool(row["published_at"]):
        raise AccountError("Статус задания изменился. Откройте актуальную версию.", 409, "homework_conflict",
                           assignment=assignment(row))
    db.execute("DELETE FROM homework_assignments WHERE id=%s AND owner=%s", (row["id"], owner))
    return {"deleted": True}


def _require_publishable(content):
    fields = {"dueAt": "Срок сдачи", "body": "Условие", "format": "Формат сдачи", "criteria": "Критерии"}
    missing = [label for field, label in fields.items() if not content[field]]
    if missing:
        raise AccountError("Заполните поля для публикации: " + ", ".join(missing) + ".", 422, "homework_incomplete")


def _publish(db, row, content):
    changed = content != row["content"]
    token = row["confirmation"] if not changed else None
    stamp = db.execute("""
        UPDATE homework_assignments SET content=%s, version=version+%s, confirmation=%s,
            published_at=clock_timestamp(), updated_at=clock_timestamp()
        WHERE id=%s RETURNING content, version, published_at
    """, (Jsonb(content), int(changed), token or uuid4(), row["id"])).fetchone()
    row.update(stamp)


def _next_lesson_due(db, owner, row, now):
    lesson = db.execute(OWNER_CATALOG + SCHEDULE_ROWS + """
        WHERE l.course_id=%s AND l.starts_at>%s
            AND lower(l.group_code COLLATE pg_catalog."und-x-icu")=lower(%s COLLATE pg_catalog."und-x-icu")
            AND l.starts_at>=COALESCE(
                (SELECT ends_at FROM lessons WHERE id=%s AND course_id=l.course_id
                 AND lower(group_code COLLATE pg_catalog."und-x-icu")=lower(l.group_code COLLATE pg_catalog."und-x-icu")), %s)
        ORDER BY l.starts_at LIMIT 1
    """, (owner, row["course_id"], now, row["group_code"], row["content"]["lessonId"], now)).fetchone()
    if lesson:
        return lesson["start"].astimezone(YAKUTSK).isoformat()
    raise AccountError("В расписании нет следующего занятия по этому курсу для "
                       f"{row['group_code']}. Укажите срок сдачи в команде «Опубликуй до 6 декабря в 18:00».",
                       422, "homework_no_next_lesson")


def publish_from_chat(db, owner, data):
    row = current(db, owner, key(data.get("id")))
    groups = data["groups"]
    if groups and groups != (row["group_code"].upper(),):
        raise AccountError(f"Это задание предназначено для {row['group_code']}. "
                           "Если нужна другая группа, выберите её при подготовке задания.",
                           422, "homework_group_mismatch")
    if row["published_at"]:
        return {"assignment": assignment(row), "alreadyPublished": True}
    if data["version"] is not None:
        verify_version(row, data)
    due = data["dueAt"] or row["content"]["dueAt"] or _next_lesson_due(db, owner, row, data["now"])
    content = {**row["content"], "dueAt": due}
    _require_publishable(content)
    _publish(db, row, content)
    return {"assignment": assignment(row), "alreadyPublished": False}


def preview(db, owner, data):
    row = current(db, owner, key(data.get("id")))
    verify_version(row, data)
    if row["published_at"]:
        return {"assignment": assignment(row)}
    _require_publishable(row["content"])
    token = row["confirmation"] or uuid4()
    db.execute("UPDATE homework_assignments SET confirmation=%s WHERE id=%s", (token, row["id"]))
    return {"assignment": assignment(row), "token": str(token)}


def cancel(db, owner, data):
    row = current(db, owner, key(data.get("id")))
    if not row["published_at"] and row["confirmation"] and str(row["confirmation"]) == data.get("token"):
        db.execute("UPDATE homework_assignments SET confirmation=NULL WHERE id=%s", (row["id"],))
    return {"assignment": assignment(row)}


def confirm(db, owner, data):
    row = current(db, owner, key(data.get("id")))
    verify_version(row, data)
    if not row["confirmation"] or str(row["confirmation"]) != data.get("token"):
        raise AccountError("Откройте предпросмотр заново и проверьте актуальную версию.", 409, "homework_stale")
    if not row["published_at"]:
        _publish(db, row, row["content"])
    return {"assignment": assignment(row)}


def review_items(items, rubric, line_count):
    if not isinstance(items, list) or len(items) != len(rubric):
        raise AccountError("Заполните отзыв по всем критериям.")
    result = []
    for item, criterion in zip(items, rubric):
        if not isinstance(item, dict):
            raise AccountError("Проверьте формат отзыва.")
        score, lines = item.get("score"), item.get("lines", [])
        if score is not None and (type(score) is not int or not 0 <= score <= criterion["max"]):
            raise AccountError("Балл должен быть в пределах критерия.")
        if not isinstance(lines, list) or len(lines) > 20 or any(type(n) is not int or not 1 <= n <= line_count for n in lines):
            raise AccountError("Проверьте ссылки на строки работы.")
        result.append({"comment": text(item.get("comment", ""), "Комментарий", 1000),
                       "score": score, "lines": sorted(set(lines))})
    return result


def review_record(row):
    return {"id": str(row["id"]), "assignmentId": str(row["assignment_id"]),
            "assignmentVersion": row["assignment_version"], "version": row["version"], "text": row["submission"],
            "filename": row["filename"], "criteria": row["criteria"], "items": row["items"], "summary": row["summary"]}


def get_review(db, owner, data):
    row = current(db, owner, key(data.get("assignmentId")))
    saved = db.execute("SELECT * FROM homework_reviews WHERE id=%s AND assignment_id=%s",
                       (key(data.get("id")), row["id"])).fetchone()
    if not saved:
        raise AccountError("Отзыв недоступен.", 404)
    return {"review": review_record(saved)}


def save_review(db, owner, data):
    row = current(db, owner, key(data.get("assignmentId")))
    identifier = key(data.get("id"))
    saved = db.execute("SELECT * FROM homework_reviews WHERE id=%s AND assignment_id=%s",
                       (identifier, row["id"])).fetchone()
    expected = data.get("version")
    if type(expected) is not int or expected != (saved["version"] if saved else 0):
        raise AccountError("Отзыв изменился в другой вкладке. Откройте его заново.", 409, "review_conflict")
    if saved:
        rubric, submission, filename = saved["criteria"], saved["submission"], saved["filename"]
    else:
        verify_version(row, {"version": data.get("assignmentVersion")})
        rubric = row["content"]["criteria"]
        if not rubric:
            raise AccountError("Укажите критерии в задании.", 422, "homework_incomplete")
        submission = text(data.get("text"), "Работа", MAX_SUBMISSION, required=True)
        filename = text(data.get("filename", ""), "Имя файла", 180)
    items = review_items(data.get("items"), rubric, len(submission.split("\n")))
    summary = text(data.get("summary", ""), "Общий отзыв", 4000)
    if saved:
        row = db.execute("""
            UPDATE homework_reviews SET items=%s, summary=%s, version=version+1, updated_at=clock_timestamp()
            WHERE id=%s RETURNING *
        """, (Jsonb(items), summary, identifier)).fetchone()
    else:
        row = db.execute("""
            INSERT INTO homework_reviews (id, assignment_id, assignment_version, version, submission, filename, criteria, items, summary)
            VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING RETURNING *
        """, (identifier, row["id"], row["version"], submission, filename, Jsonb(rubric), Jsonb(items), summary)).fetchone()
        if not row:
            raise AccountError("Отзыв недоступен.", 404)
    return {"review": review_record(row)}


HOMEWORK_ACTIONS = {
    "homework_list": list_assignments, "homework_detail": detail, "homework_save": save, "homework_delete": delete,
    "homework_preview": preview, "homework_cancel": cancel, "homework_confirm": confirm,
    "homework_publish_chat": publish_from_chat,
    "homework_get_review": get_review, "homework_save_review": save_review,
    "homework_generated": lambda db, owner, data: save(db, owner, data, generated=True),
}
