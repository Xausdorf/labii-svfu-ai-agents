"""Account-scoped course files and the fragments exposed to citation and search."""

from base64 import b64decode
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePath
from threading import BoundedSemaphore
from uuid import uuid4

from .account_errors import AccountError
from .calendar_queries import PERSONAL_CTE, VISIBLE_COURSES
from .schedule_file_reader import decode_text, read_pdf_text


MAX_FILE_BYTES = 1024 * 1024
MAX_TEXT = 80000
FRAGMENT_SIZE = 3200
PDF_SLOTS = BoundedSemaphore(2)
FULL_UPLOAD_ID = "('upload/' || u.id::text)"
UPLOAD_SECTION = "CASE WHEN cardinality(u.fragments) = 1 THEN 'Текст документа' ELSE 'Фрагмент ' || part.n END"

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
MATERIAL_SOURCES = MATERIAL_COURSES + f""",
    material_sources AS (
        SELECT s.source_id, d.title AS document, s.heading AS section, s.content AS text, c.id AS course_id, false AS uploaded
        FROM visible c JOIN catalog_documents d ON d.course_id=c.id JOIN catalog_sections s ON s.document_id=d.id
        UNION ALL
        SELECT {FULL_UPLOAD_ID} || '#' || part.n, u.filename, {UPLOAD_SECTION}, part.body, u.course_id, true
        FROM course_material_uploads u JOIN viewer v ON v.owner=u.owner
        JOIN material_courses c ON c.id=u.course_id
        CROSS JOIN LATERAL unnest(u.fragments) WITH ORDINALITY AS part(body, n)
    )
"""
ACCOUNT_COURSES = "WITH viewer AS (SELECT %s::text AS owner), " + VISIBLE_COURSES + MATERIAL_COURSES
ACCOUNT_SOURCES = "WITH viewer AS (SELECT %s::text AS owner), " + VISIBLE_COURSES + MATERIAL_SOURCES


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
            text = decode_text(data).strip()
    except ValueError as error:
        raise AccountError(str(error)) from None
    if not text or "\x00" in text:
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


def _detail(db, owner, data):
    identifier = _identifier(data.get("id"), "Материал", 500)
    row = db.execute(ACCOUNT_SOURCES + f"""
        SELECT source_id AS id, course_id AS "courseId", document, section, text
        FROM material_sources WHERE source_id=%s
        UNION ALL
        SELECT {FULL_UPLOAD_ID}, u.course_id, u.filename, NULL, array_to_string(u.fragments, '')
        FROM course_material_uploads u JOIN viewer v ON v.owner=u.owner
        JOIN material_courses c ON c.id=u.course_id WHERE {FULL_UPLOAD_ID}=%s
    """, (owner, identifier, identifier)).fetchone()
    if row is None:
        raise AccountError("Материал недоступен.", 404, "material_unavailable")
    return {"material": row}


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
    return {"material": {"id": row["id"], "courseId": course, "document": filename, "section": None, "text": text}}


MATERIAL_ACTIONS = {"materials_list": _list, "materials_detail": _detail, "materials_upload": _upload}
