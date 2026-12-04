"""Versioned homework and reviews. The account boundary supplies the current owner."""

from datetime import date, datetime
import re
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from .account_errors import AccountError
from .announcement_dates import replace_announcement_date
from .calendar_queries import COURSE_FOR_VIEWER, PERSONAL_CTE, VISIBLE_COURSES
from .course_identity import resolve_course_id
from .course_materials import ACCOUNT_SOURCES, label_material_source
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

ASSIGNMENT_COURSE = "COALESCE(c.id, a.course_id)"
ASSIGNMENT_SUBJECT = "COALESCE(c.subject_id, a.subject_id)"
ASSIGNMENT_COURSE_JOINS = """
    LEFT JOIN personal_course_aliases alias ON (alias.owner, alias.legacy_id)=(a.owner, a.course_id)
    LEFT JOIN owned_courses c ON c.owner=a.owner
        AND c.id=COALESCE('subject:' || alias.subject_id::text, a.course_id)
"""
# Keep owned records accessible when their calendar group is no longer available.
RECIPIENT_NAME = """
    COALESCE(r.name, c.name,
        CASE WHEN left(a.course_id, 9)='personal:' THEN substr(a.course_id, 10) ELSE a.course_id END)
"""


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


def submission_text(value):
    text(value, "Текст работы", MAX_SUBMISSION, required=True)
    return value.replace("\r\n", "\n").replace("\r", "\n")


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
    kind = data.get("kind", "assignment")
    if kind not in ("assignment", "announcement"):
        raise AccountError("Проверьте тип записи.")
    due = data.get("dueAt")
    pending_date = data.get("requestedDueDate")
    if pending_date and not due:
        try:
            pending_date = date.fromisoformat(pending_date).isoformat()
        except (TypeError, ValueError):
            raise AccountError("Проверьте указанную дату сдачи.") from None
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
    content = {
        "title": text(data.get("title"), "Название", 180, required=True),
        "body": text(data.get("body", ""), "Условие", 8000),
        "format": text(data.get("format", ""), "Формат сдачи", 240),
        "dueAt": due or None,
        **({"requestedDueDate": pending_date} if pending_date and not due else {}),
        "criteria": criteria(data.get("criteria", [])),
        "sourceIds": list(dict.fromkeys(text(item, "Источник", 500, required=True) for item in ids)),
        "lessonId": text(data.get("lessonId") or "", "Занятие", 128) or None,
        "aiDraft": data.get("aiDraft") is True,
    }
    if kind == "announcement":
        content.update(kind=kind, announcementDate=text(data.get("announcementDate", ""), "Дата или срок", 160),
                       criteria=[], format="", dueAt=None)
        content.pop("requestedDueDate", None)
    return content


def assignment(row):
    return {**row["content"], "id": str(row["id"]), "subjectId": str(row["subject_id"]) if row["subject_id"] else None,
            "courseId": row["course_id"], "course": row["name"], "group": row["group_code"],
            "version": row["version"], "publicationId": str(row["id"]) if row["published_at"] else None,
            "publishedAt": row["published_at"].isoformat() if row["published_at"] else None}


def require_recipient(db, owner, course, group):
    recipient = db.execute(RECIPIENTS + f"""
        SELECT r.id, c.subject_id FROM recipients r LEFT JOIN owned_courses c ON c.id=r.id
        WHERE r.id={COURSE_FOR_VIEWER} AND r.group_code=%s
    """, (owner, course, course, group)).fetchone()
    if not recipient:
        raise AccountError("Курс или группа недоступны.", 404, "recipient_unavailable")
    return recipient


def retained_legacy_recipient(db, owner, course, group):
    """Keep the original recipient check for public links issued before courses were linked."""
    if not course.startswith("personal:"):
        return False
    return db.execute(OWNER_CATALOG + PERSONAL_CTE + """
        SELECT 1 FROM personal WHERE left(course_id, 8)='retired:' AND course=%s AND group_code=%s LIMIT 1
    """, (owner, course[9:], group)).fetchone() is not None


def current(db, owner, identifier, *, allow_inactive_recipient=False):
    row = db.execute(RECIPIENTS + f"""
        SELECT a.id, a.group_code, a.content, a.version, a.confirmation, a.published_at,
            {ASSIGNMENT_COURSE} AS course_id, {ASSIGNMENT_SUBJECT} AS subject_id, {RECIPIENT_NAME} AS name
        FROM homework_assignments a {ASSIGNMENT_COURSE_JOINS}
        LEFT JOIN recipients r ON (r.id, r.group_code) = ({ASSIGNMENT_COURSE}, a.group_code)
        WHERE a.owner=%s AND a.id=%s AND (%s OR r.id IS NOT NULL)
        LIMIT 1 FOR UPDATE OF a
    """, (owner, owner, identifier, allow_inactive_recipient)).fetchone()
    if not row:
        raise AccountError("Задание недоступно.", 404, "homework_unavailable")
    return row


def current_homework(db, owner, identifier):
    row = current(db, owner, identifier)
    if row["content"].get("kind") == "announcement":
        raise AccountError("Объявления не принимают работы.", 422, "announcement_no_submissions")
    return row


def verify_version(row, data):
    if type(data.get("version")) is not int or row["version"] != data["version"]:
        raise AccountError("Задание изменилось. Откройте актуальную версию.", 409, "homework_conflict",
                           assignment=assignment(row))


def list_assignments(db, owner, data):
    subject = key(data["subjectId"]) if data.get("subjectId") else None
    rows = db.execute(RECIPIENTS + f"""
        SELECT DISTINCT ON (a.updated_at, a.id) a.id::text, {ASSIGNMENT_SUBJECT}::text AS "subjectId",
            {ASSIGNMENT_COURSE} AS "courseId",
            a.content->>'title' AS title, a.content->>'dueAt' AS "dueAt", a.group_code AS "group",
            COALESCE(a.content->>'kind', 'assignment') AS kind, a.content->>'announcementDate' AS "announcementDate",
            {RECIPIENT_NAME} AS course, CASE WHEN a.published_at IS NOT NULL THEN a.id::text END AS "publicationId"
        FROM homework_assignments a {ASSIGNMENT_COURSE_JOINS}
        LEFT JOIN recipients r ON (r.id,r.group_code)=({ASSIGNMENT_COURSE},a.group_code)
        WHERE a.owner=%s AND (%s::uuid IS NULL OR {ASSIGNMENT_SUBJECT}=%s)
        ORDER BY a.updated_at DESC, a.id DESC
    """, (owner, owner, subject, subject)).fetchall()
    return {"assignments": rows}


def draft_targets(db, owner, data):
    """Find published or draft records within the teacher's current recipient and source scope."""
    subject = key(data["subjectId"]) if data.get("subjectId") else None
    if subject and not db.execute("SELECT 1 FROM subjects WHERE id=%s AND owner=%s", (subject, owner)).fetchone():
        return {"unavailable": True}
    sources = []
    course_ids = [resolve_course_id(db, owner, course) for course in data["courseIds"]]
    source_ids = data["sourceIds"]
    if source_ids:
        rows = db.execute(ACCOUNT_SOURCES + """
            SELECT source_id, course_id, document, section, text, uploaded, starts_document
            FROM material_sources WHERE source_id=ANY(%s) ORDER BY source_id
        """, (owner, source_ids)).fetchall()
        source_courses = {row["course_id"] for row in rows}
        if (len(rows) != len(source_ids) or len(source_courses) != 1
                or course_ids and not source_courses.issubset(course_ids)):
            return {"unavailable": True}
        course_ids = sorted(source_courses)
        sources = [label_material_source(row) for row in rows]
    groups, lesson, topic = data["groups"], data["lesson"], data["topicWords"]
    rows = db.execute(RECIPIENTS + f"""
        SELECT a.id::text, a.version, a.content->>'title' AS title, a.group_code AS "group",
               r.name AS course, a.content->>'dueAt' AS "dueAt", a.published_at IS NOT NULL AS published
        FROM homework_assignments a {ASSIGNMENT_COURSE_JOINS}
        JOIN recipients r ON (r.id,r.group_code)=({ASSIGNMENT_COURSE},a.group_code)
        WHERE a.owner=%s AND COALESCE(a.content->>'kind', 'assignment')=%s
          AND (%s::uuid IS NULL OR {ASSIGNMENT_SUBJECT}=%s)
          AND (cardinality(%s::text[])=0 OR {ASSIGNMENT_COURSE}=ANY(%s))
          AND (cardinality(%s::text[])=0 OR a.group_code=ANY(%s))
          AND (%s='' OR a.content->>'lessonId'=%s)
          AND ((a.content->'sourceIds') ?| %s OR (
                   (cardinality(%s::text[])=0 OR (cardinality(%s::text[])>0 AND a.content->'sourceIds'='[]'::jsonb))
                   AND regexp_split_to_array(translate(lower(a.content->>'title'),
                        'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯё', 'абвгдеежзийклмнопрстуфхцчшщъыьэюяе'),
                        '[^[:alnum:]а-я_]+') @> %s::text[]))
        ORDER BY published, a.updated_at DESC, a.id LIMIT 21
    """, (owner, owner, data["kind"], subject, subject, course_ids, course_ids,
          groups, groups, lesson, lesson, source_ids, source_ids, topic, topic)).fetchall()
    return {"drafts": rows, "sources": sources}


def detail(db, owner, data):
    row = current(db, owner, key(data.get("id")), allow_inactive_recipient=True)
    reviews = db.execute("""
        SELECT id::text, filename, assignment_version AS "assignmentVersion", updated_at::text AS "updatedAt"
        FROM homework_reviews WHERE assignment_id=%s ORDER BY updated_at DESC, id
    """, (row["id"],)).fetchall()
    sources = db.execute(ACCOUNT_SOURCES + """
        SELECT source_id AS id, document, section, text, uploaded, starts_document FROM material_sources
        WHERE course_id=%s AND source_id=ANY(%s) ORDER BY document, section
    """, (owner, row["course_id"], row["content"]["sourceIds"])).fetchall()
    citations = [{key: source[key] for key in ("id", "document", "section")}
                 for source in map(label_material_source, sources)]
    return {"assignment": assignment(row), "reviews": reviews, "sources": citations}


def review_context(db, owner, data):
    row = current_homework(db, owner, key(data.get("id")))
    verify_version(row, data)
    return {"assignment": assignment(row)}


def chat_review_assignment(db, owner, data):
    result = assignment(current_homework(db, owner, key(data.get("id"))))
    if data.get("courseId") is not None and result["courseId"] != resolve_course_id(db, owner, data["courseId"]):
        raise AccountError("Задание недоступно в этом курсе.", 404, "homework_unavailable")
    return {"assignment": result}


def chat_review_candidates(db, owner, data):
    def search_term(field):
        value = text(data.get(field, ""), field, 180).lower().replace("ё", "е")
        return value.translate(str.maketrans("–—‑", "---"))

    normalized = "translate(lower({}), 'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯё–—‑', 'абвгдеежзийклмнопрстуфхцчшщъыьэюяе---')"
    task = normalized.format("concat_ws(' ', a.content->>'title', a.content->>'body')")
    course = normalized.format("r.name")
    group = normalized.format("a.group_code")
    query = re.sub(r"[^\w]+", " ", search_term("query")).strip()
    group_term = search_term("group")
    scope = resolve_course_id(db, owner, data["courseId"]) if data.get("courseId") is not None else None
    rows = db.execute(RECIPIENTS + f"""
        SELECT a.id::text, a.content->>'title' AS title, a.group_code AS "group", r.name AS course,
            a.content->>'dueAt' AS "dueAt", left(a.content->>'body', 140) AS excerpt
        FROM homework_assignments a {ASSIGNMENT_COURSE_JOINS}
        JOIN recipients r ON (r.id,r.group_code)=({ASSIGNMENT_COURSE},a.group_code)
        WHERE a.owner=%s AND COALESCE(a.content->>'kind', 'assignment')='assignment'
          AND (%s::text IS NULL OR r.id=%s)
          AND (%s='' OR strpos(' ' || regexp_replace({task}, '[^[:alnum:]а-я_]+', ' ', 'g') || ' ', ' ' || %s || ' ') > 0)
          AND strpos({course}, %s) > 0
          AND (%s='' OR {group}=%s)
        ORDER BY a.updated_at DESC, a.id DESC LIMIT 6
    """, (owner, owner, scope, scope, query, query, search_term("course"), group_term, group_term)).fetchall()
    return {"assignments": rows}


def save(db, owner, data, *, generated=False):
    identifier = key(data.get("id"))
    version = data.get("version")
    if version == 0 and type(version) is int:
        existing = db.execute("SELECT id FROM homework_assignments WHERE id=%s AND owner=%s",
                              (identifier, owner)).fetchone()
        if existing and generated:
            stored = assignment(current(db, owner, identifier))
            if stored.get("kind", "assignment") != data.get("kind", "assignment"):
                raise AccountError("Запрос уже связан с другой записью.", 409, "publication_kind_mismatch")
            return {"assignment": stored}
        if existing:
            verify_version(current(db, owner, identifier), data)
    else:
        original = current(db, owner, identifier)
        verify_version(original, data)
        if original["published_at"]:
            raise AccountError("Опубликованное задание можно скопировать в черновик.", 409, "homework_published")
        kind = original["content"].get("kind", "assignment")
        if data.get("kind", kind) != kind:
            raise AccountError("Тип сохранённой записи изменить нельзя.", 409, "publication_kind_mismatch")
        if kind == "announcement":
            data = {**data, "kind": kind, "announcementDate":
                    data.get("announcementDate", original["content"].get("announcementDate", ""))}
        if "requestedDueDate" not in data:
            data = {**data, "requestedDueDate": original["content"].get("requestedDueDate")}
    content = normalized_content(data)
    course = text(data.get("courseId"), "Курс", 180, required=True)
    group = text(data.get("group"), "Группа", 80, required=True)
    recipient = require_recipient(db, owner, course, group)
    course, subject = recipient["id"], recipient["subject_id"]
    if subject is None and data.get("subjectId"):
        subject = key(data["subjectId"])
        if not db.execute("SELECT 1 FROM subjects WHERE owner=%s AND id=%s", (owner, subject)).fetchone():
            raise AccountError("Предмет недоступен.", 404, "subject_unavailable")
    if generated:
        if data.get("plan"):
            content["plan"] = data["plan"]
            content["learningOutcomes"] = data.get("learningOutcomes", [])
    elif version and course == original["course_id"] and group == original["group_code"]:
        previous = original["content"]
        if content["lessonId"] == previous.get("lessonId"):
            if previous.get("plan"):
                content["plan"] = previous["plan"]
                if previous.get("learningOutcomes"):
                    content["learningOutcomes"] = previous["learningOutcomes"]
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


def _require_publishable(content, version):
    fields = ({"body": "Текст объявления"} if content.get("kind") == "announcement" else
              {"dueAt": "Срок сдачи", "body": "Условие", "format": "Формат сдачи", "criteria": "Критерии"})
    missing = {field: label for field, label in fields.items() if not content[field]}
    if missing:
        raise AccountError("Заполните поля для публикации: " + ", ".join(missing.values()) + ".", 422,
                           "homework_incomplete", missing=list(missing), version=version)


def preview_from_chat(db, owner, data, *, preview_requested=True):
    row = current(db, owner, key(data.get("id")))
    kind = row["content"].get("kind", "assignment")
    if data.get("expectedKind") and data["expectedKind"] != kind:
        raise AccountError("Проверьте тип выбранного черновика.", 422, "homework_kind_mismatch")
    groups = data["groups"]
    if groups and groups != (row["group_code"].upper(),):
        raise AccountError(f"Это задание предназначено для {row['group_code']}. "
                           "Если нужна другая группа, выберите её при подготовке задания.",
                           422, "homework_group_mismatch")
    if row["published_at"]:
        return {"assignment": assignment(row), "alreadyPublished": True}
    if data["version"] is not None:
        verify_version(row, data)
    content = row["content"].copy()
    if kind == "announcement":
        if data.get("announcementDate"):
            previous_date = content.get("announcementDate")
            if previous_date and previous_date != data["announcementDate"]:
                for field in ("title", "body"):
                    content[field] = replace_announcement_date(content[field], previous_date, data["announcementDate"])
            content["announcementDate"] = data["announcementDate"]
    elif data["dueAt"]:
        content["dueAt"] = data["dueAt"]
        content.pop("requestedDueDate", None)
    elif data.get("requestedDueDate"):
        content.update(dueAt=None, requestedDueDate=data["requestedDueDate"])
    if content != row["content"]:
        row.update(db.execute("""
            UPDATE homework_assignments SET content=%s, version=version+1, confirmation=NULL,
                updated_at=clock_timestamp() WHERE id=%s RETURNING content, version
        """, (Jsonb(content), row["id"])).fetchone())
    if content.get("requestedDueDate") and not content["dueAt"]:
        return {"assignment": assignment(row), "needsDueTime": True}
    if not preview_requested:
        return {"assignment": assignment(row)}
    try:
        return prepare_preview(db, row)
    except AccountError as error:
        if error.code == "homework_incomplete" and data.get("keepDeadline") and content.get("dueAt"):
            return {"assignment": assignment(row), "incomplete": str(error)}
        raise


def preview(db, owner, data):
    row = current(db, owner, key(data.get("id")))
    verify_version(row, data)
    return prepare_preview(db, row)


def prepare_preview(db, row):
    if row["published_at"]:
        return {"assignment": assignment(row)}
    _require_publishable(row["content"], row["version"])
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
    already_published = bool(row["published_at"])
    if not already_published:
        row.update(db.execute("""
            UPDATE homework_assignments SET published_at=clock_timestamp(), updated_at=clock_timestamp()
            WHERE id=%s RETURNING published_at
        """, (row["id"],)).fetchone())
    return {"assignment": assignment(row), "_publication_outcome": "already_published" if already_published else "published"}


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
    row = current_homework(db, owner, key(data.get("assignmentId")))
    saved = db.execute("SELECT * FROM homework_reviews WHERE id=%s AND assignment_id=%s",
                       (key(data.get("id")), row["id"])).fetchone()
    if not saved:
        raise AccountError("Отзыв недоступен.", 404)
    return {"review": review_record(saved)}


def save_review(db, owner, data):
    row = current_homework(db, owner, key(data.get("assignmentId")))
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
        submission = submission_text(data.get("text"))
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
    "homework_draft_targets": draft_targets,
    "homework_list": list_assignments, "homework_detail": detail, "homework_save": save, "homework_delete": delete,
    "homework_preview": preview, "homework_cancel": cancel, "homework_confirm": confirm,
    "homework_preview_chat": preview_from_chat,
    "homework_due_chat": lambda db, owner, data: preview_from_chat(db, owner, data, preview_requested=False),
    "homework_get_review": get_review, "homework_save_review": save_review,
    "homework_review_context": review_context,
    "homework_chat_review_assignment": chat_review_assignment,
    "homework_chat_review_candidates": chat_review_candidates,
    "homework_generated": lambda db, owner, data: save(db, owner, data, generated=True),
}
