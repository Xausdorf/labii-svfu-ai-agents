"""Account-scoped course files and the fragments exposed to citation and search."""

import re
from base64 import b64decode
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePath
from threading import BoundedSemaphore
from uuid import UUID, uuid4

from .account_errors import AccountError
from .calendar_queries import PERSONAL_CTE, VISIBLE_COURSES
from .schedule_file_reader import decode_text, read_pdf_text


MAX_FILE_BYTES = 1024 * 1024
MAX_TEXT = 80000
FRAGMENT_SIZE = 3200
PDF_SLOTS = BoundedSemaphore(2)
FULL_UPLOAD_ID = "('upload/' || u.id::text)"
UPLOAD_SECTION = "CASE WHEN cardinality(u.fragments) = 1 THEN 'Текст документа' ELSE 'Фрагмент ' || part.n END"
MARKDOWN_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*)$")
HEADING_CLOSING_MARKS = re.compile(r"(?:^|[ \t]+)#+[ \t]*$")
MARKDOWN_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")

MATERIAL_COURSES = PERSONAL_CTE + """,
    personal_material_courses AS (
        SELECT course_id, course FROM personal
        UNION
        SELECT u.course_id, substr(u.course_id, 10)
        FROM course_material_uploads u JOIN viewer v ON v.owner=u.owner
        WHERE left(u.course_id, 9)='personal:'
    ),
    material_courses AS (
        SELECT id, name FROM visible
        UNION ALL
        SELECT course_id, min(course) FROM personal_material_courses
        WHERE course_id NOT IN (SELECT id FROM visible)
        GROUP BY course_id
        UNION ALL
        SELECT 'subject:' || s.id::text, s.name FROM subjects s JOIN viewer v ON v.owner=s.owner
    )
"""
MATERIAL_UPLOADS = MATERIAL_COURSES + """,
    visible_uploads AS (
        SELECT u.id, u.course_id, u.filename, u.fragments
        FROM course_material_uploads u JOIN viewer v ON v.owner=u.owner
        JOIN material_courses c ON c.id=u.course_id
    ),
    current_uploads AS (
        SELECT u.id, u.course_id, u.filename, COALESCE(r.version, 1) AS version, COALESCE(r.fragments, u.fragments) AS fragments
        FROM visible_uploads u
        LEFT JOIN LATERAL (
            SELECT version, fragments FROM course_material_revisions WHERE upload_id=u.id ORDER BY version DESC LIMIT 1
        ) r ON true
    )
"""
UPLOAD_HISTORY = """,
    upload_versions AS (
        SELECT u.id, u.course_id, u.filename, 1 AS version, u.fragments FROM visible_uploads u
        UNION ALL
        SELECT u.id, u.course_id, u.filename, r.version, r.fragments
        FROM visible_uploads u JOIN course_material_revisions r ON r.upload_id=u.id
    )
"""


def _material_sources(uploads):
    return f""",
        material_sources AS (
            SELECT s.source_id, d.title AS document, s.heading AS section, s.content AS text, c.id AS course_id,
                false AS uploaded, false AS starts_document
            FROM visible c JOIN catalog_documents d ON d.course_id=c.id JOIN catalog_sections s ON s.document_id=d.id
            UNION ALL
            SELECT {FULL_UPLOAD_ID} || '#' ||
                CASE WHEN u.version > 1 THEN 'v' || u.version || '-' ELSE '' END || part.n,
                u.filename, {UPLOAD_SECTION}, part.body, u.course_id, true, part.n = 1
            FROM {uploads} u
            CROSS JOIN LATERAL unnest(u.fragments) WITH ORDINALITY AS part(body, n)
        )
    """


CURRENT_MATERIAL_SOURCES = MATERIAL_UPLOADS + _material_sources("current_uploads")
MATERIAL_SOURCES = MATERIAL_UPLOADS + UPLOAD_HISTORY + _material_sources("upload_versions")
_ACCOUNT_VIEWER = "WITH viewer AS (SELECT %s::text AS owner), " + VISIBLE_COURSES
ACCOUNT_COURSES = _ACCOUNT_VIEWER + MATERIAL_COURSES
ACCOUNT_UPLOADS = _ACCOUNT_VIEWER + MATERIAL_UPLOADS
ACCOUNT_SOURCES = _ACCOUNT_VIEWER + MATERIAL_SOURCES


def _markdown_heading(text):
    fence = None
    for line in text.splitlines():
        marker = MARKDOWN_FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]
        elif heading := MARKDOWN_HEADING.match(line):
            label = HEADING_CLOSING_MARKS.sub("", heading[1]).strip()
            if label:
                return label
    return None


def label_material_source(row):
    """Use the first Markdown fragment's heading when its fence context is known."""
    row.pop("uploaded")
    if row.pop("starts_document") and PurePath(row["document"]).suffix.lower() == ".md":
        row["section"] = _markdown_heading(row["text"]) or row["section"]
    return row


def _identifier(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        raise AccountError(f"Проверьте поле «{label}».")
    return value.strip()


def _decode_file(filename, content):
    extension = PurePath(filename).suffix.lower()
    if extension not in {".txt", ".md", ".pdf"}:
        raise AccountError("Загрузите TXT, Markdown (.md) или PDF.", 415, "material_format")
    if not isinstance(content, str) or not content:
        raise AccountError("Выберите непустой файл.")
    if len(content) > ((MAX_FILE_BYTES + 2) // 3) * 4:
        raise AccountError("Размер файла должен быть до 1 МБ.", 413)
    try:
        data = b64decode(content, validate=True)
    except ValueError:
        raise AccountError("Не удалось прочитать файл. Выберите его повторно.") from None
    if len(data) > MAX_FILE_BYTES:
        raise AccountError("Размер файла должен быть до 1 МБ.", 413)
    try:
        if extension == ".pdf":
            if not PDF_SLOTS.acquire(blocking=False):
                raise AccountError("Сейчас обрабатываются другие PDF. Повторите загрузку чуть позже.", 429)
            try:
                text = read_pdf_text(data)
            finally:
                PDF_SLOTS.release()
        else:
            text = decode_text(data)
            if extension == ".txt":
                text = text.strip()
    except ValueError as error:
        raise AccountError(str(error)) from None
    if not text.strip() or "\x00" in text:
        raise AccountError("В файле не найден текст. Для скана PDF нужна копия с текстовым слоем.")
    if len(text) > MAX_TEXT:
        raise AccountError("Разделите материал на файлы до 80 000 символов.")
    return data, text


def _split_text(text):
    parts = []
    while len(text) > FRAGMENT_SIZE:
        end = max(text.rfind(mark, FRAGMENT_SIZE // 2, FRAGMENT_SIZE) + 1 for mark in ("\n", " "))
        end = end or FRAGMENT_SIZE
        parts.append(text[:end])
        text = text[end:]
    parts.append(text)
    return parts


def _list(db, owner, _data):
    courses = db.execute(ACCOUNT_COURSES + "SELECT id, name FROM material_courses ORDER BY name, id", (owner,)).fetchall()
    materials = db.execute(ACCOUNT_COURSES + f"""
        SELECT * FROM (
            SELECT s.source_id AS id, c.id AS "courseId", d.title AS document, s.heading AS section, NULL::timestamptz AS added
            FROM visible c JOIN catalog_documents d ON d.course_id=c.id JOIN catalog_sections s ON s.document_id=d.id
            UNION ALL
            SELECT {FULL_UPLOAD_ID}, u.course_id, u.filename, NULL, u.created_at
            FROM course_material_uploads u JOIN viewer v ON v.owner=u.owner
            JOIN material_courses c ON c.id=u.course_id
        ) listed ORDER BY added DESC NULLS LAST, document, section, id
    """, (owner,)).fetchall()
    return {"courses": courses, "materials": [_summary(row) for row in materials]}


def _summary(row):
    return {key: row[key] for key in ("id", "courseId", "document", "section")}


def _current_upload(db, owner, identifier):
    if not identifier.startswith("upload/") or len(identifier) != 43:
        return None
    try:
        upload_id = UUID(identifier[7:])
    except ValueError:
        return None
    return db.execute(ACCOUNT_UPLOADS + "SELECT * FROM current_uploads WHERE id=%s", (owner, upload_id)).fetchone()


def _upload_detail(row):
    return {"material": {
        "id": f"upload/{row['id']}", "courseId": row["course_id"], "document": row["filename"],
        "section": None, "text": "".join(row["fragments"]),
        "version": row["version"] if PurePath(row["filename"]).suffix.lower() == ".md" else None,
    }}


def _detail(db, owner, data):
    identifier = _identifier(data.get("id"), "Материал", 500)
    upload = _current_upload(db, owner, identifier)
    if upload is not None:
        return _upload_detail(upload)
    row = db.execute(ACCOUNT_SOURCES + """
        SELECT source_id AS id, course_id AS "courseId", document, section, text, NULL::int AS version,
            uploaded, starts_document
        FROM material_sources WHERE source_id=%s
    """, (owner, identifier)).fetchone()
    if row is None:
        raise AccountError("Материал недоступен.", 404, "material_unavailable")
    return {"material": label_material_source(row)}


def require_course(db, owner, course):
    if not db.execute(ACCOUNT_COURSES + "SELECT 1 FROM material_courses WHERE id=%s", (owner, course)).fetchone():
        raise AccountError("Курс недоступен.", 404, "material_course_unavailable")


def authorize_upload(db, session_key, expected_owner, payload):
    if not expected_owner:
        raise AccountError("Перед изменением данных загрузите профиль.", 409, "account_changed")
    profile = db.execute("""
        SELECT s.owner, p.login FROM sessions s JOIN profiles p ON p.id=s.owner
        WHERE s.token_hash=%s AND s.expires > now()
    """, (session_key,)).fetchone()
    if not profile or profile["owner"] != expected_owner:
        raise AccountError("Активный профиль изменился. Обновите страницу.", 409, "account_changed")
    if profile["login"] is None:
        raise AccountError("Войдите в аккаунт, чтобы открыть материалы курса.", 401, "login_required")
    course = _identifier(payload.get("courseId"), "Курс", 220)
    require_course(db, profile["owner"], course)
    return course


@dataclass(frozen=True)
class PreparedUpload:
    course: str
    filename: str
    digest: bytes
    text: str


def prepare_upload(course, payload):
    filename = _identifier(payload.get("filename"), "Имя файла", 220)
    if any(char in filename for char in "/\\") or any(ord(char) < 32 for char in filename):
        raise AccountError("Проверьте имя файла.")
    data, text = _decode_file(filename, payload.get("content"))
    return PreparedUpload(course, filename, sha256(data).digest(), text)


def _upload(db, owner, upload):
    course, filename, digest, text = upload.course, upload.filename, upload.digest, upload.text
    require_course(db, owner, course)
    row = db.execute(f"""
        INSERT INTO course_material_uploads AS u(id,owner,course_id,filename,digest,fragments)
        VALUES (%s,%s,%s,%s,%s,%s)
        ON CONFLICT (owner,course_id,filename,digest) DO NOTHING
        RETURNING {FULL_UPLOAD_ID} AS id
    """, (uuid4(), owner, course, filename, digest, _split_text(text))).fetchone()
    if not row:
        row = db.execute(f"""
            SELECT {FULL_UPLOAD_ID} AS id FROM course_material_uploads u
            WHERE owner=%s AND course_id=%s AND filename=%s AND digest=%s
        """, (owner, course, filename, digest)).fetchone()
    return _detail(db, owner, {"id": row["id"]})


def _edit(db, owner, data):
    identifier = _identifier(data.get("id"), "Материал", 500)
    version = data.get("version")
    if type(version) is not int or version < 1:
        raise AccountError("Проверьте версию материала.")
    text = data.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or "\x00" in text:
        raise AccountError("Введите текст Markdown до 80 000 символов.")
    current = _current_upload(db, owner, identifier)
    if current is None:
        raise AccountError("Материал недоступен.", 404, "material_unavailable")
    if PurePath(current["filename"]).suffix.lower() != ".md":
        raise AccountError("Редактировать можно файлы Markdown (.md).", 415, "material_format")
    if text == "".join(current["fragments"]):
        return _upload_detail(current)
    if version != current["version"]:
        raise AccountError("Материал уже изменился. Откройте актуальную версию.", 409, "material_conflict")
    fragments = _split_text(text)
    db.execute("""
        INSERT INTO course_material_revisions (upload_id, version, fragments) VALUES (%s, %s, %s)
    """, (current["id"], version + 1, fragments))
    return _upload_detail({**current, "version": version + 1, "fragments": fragments})


MATERIAL_ACTIONS = {
    "materials_list": _list, "materials_detail": _detail, "materials_upload": _upload, "materials_edit": _edit,
}
