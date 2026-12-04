"""Individual submission links and the limited public submission surface."""

import hashlib
import re
from datetime import datetime, timezone
from secrets import token_urlsafe
from uuid import uuid4

from .account_errors import AccountError
from .homework_store import current_homework, key, require_recipient, retained_legacy_recipient, submission_text, text


TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
PUBLIC_FIELDS = ("title", "body", "format", "dueAt", "criteria")


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).digest()


def _status(row, now):
    if row["submitted_at"]:
        return "submitted"
    if row["revoked_at"]:
        return "revoked"
    return "expired" if row["expires_at"] <= now else "waiting"


def _summary(row, now):
    return {"id": str(row["id"]), "label": row["label"], "status": _status(row, now),
            "submittedAt": row["submitted_at"].isoformat() if row["submitted_at"] else None}


_LINK_FIELDS = "id, label, expires_at, revoked_at, submitted_at"


def list_links(db, owner, data):
    row = current_homework(db, owner, key(data.get("id")))
    links = db.execute(f"""
        SELECT {_LINK_FIELDS} FROM homework_submission_links
        WHERE assignment_id=%s ORDER BY created_at DESC, id
    """, (row["id"],)).fetchall()
    now = datetime.now(timezone.utc)
    return {"links": [_summary(link, now) for link in links]}


def create_link(db, owner, data):
    row = current_homework(db, owner, key(data.get("id")))
    if not row["published_at"]:
        raise AccountError("Опубликуйте задание перед выдачей ссылки.", 409, "homework_not_published")
    deadline = datetime.fromisoformat(row["content"]["dueAt"])
    now = datetime.now(timezone.utc)
    if deadline <= now:
        raise AccountError("Срок сдачи по этому заданию истёк.", 409, "submission_expired")
    label = text(data.get("label"), "Кому выдать ссылку", 100, required=True)
    token = token_urlsafe(32)
    link = db.execute(f"""
        INSERT INTO homework_submission_links (id, assignment_id, label, token_hash, expires_at)
        VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT (assignment_id, label) WHERE revoked_at IS NULL DO NOTHING
        RETURNING {_LINK_FIELDS}
    """, (uuid4(), row["id"], label, _digest(token), deadline)).fetchone()
    if not link:
        raise AccountError("Для этого получателя уже выдана ссылка. Отзовите её, чтобы выпустить новую.",
                           409, "submission_link_exists")
    return {"link": _summary(link, now), "token": token}


def _missing_link():
    return AccountError("Ссылка недоступна. Уточните её у преподавателя.", 404, "submission_unavailable")


def revoke_link(db, owner, data):
    row = current_homework(db, owner, key(data.get("id")))
    link = db.execute(f"""
        UPDATE homework_submission_links SET revoked_at=COALESCE(revoked_at, clock_timestamp())
        WHERE assignment_id=%s AND id=%s RETURNING {_LINK_FIELDS}
    """, (row["id"], key(data.get("linkId")))).fetchone()
    if not link:
        raise _missing_link()
    return {"link": _summary(link, datetime.now(timezone.utc))}


def get_submission(db, owner, data):
    row = current_homework(db, owner, key(data.get("id")))
    saved = db.execute("""
        SELECT label, submission AS text, filename, submitted_at::text AS "submittedAt"
        FROM homework_submission_links WHERE assignment_id=%s AND id=%s AND submitted_at IS NOT NULL
    """, (row["id"], key(data.get("linkId")))).fetchone()
    if not saved:
        raise AccountError("Работа ещё не получена или недоступна.", 404, "submission_unavailable")
    return {"submission": saved}


def _resolve(db, data, *, lock):
    token = data.get("token")
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise _missing_link()
    # Published assignments are immutable. Lock only the link for submit/revoke ordering.
    row = db.execute("""
        SELECT l.id, l.submitted_at, l.expires_at, l.submission, l.filename,
            a.content, a.owner, a.course_id, a.group_code, l.legacy_course_link
        FROM homework_submission_links l JOIN homework_assignments a ON a.id=l.assignment_id
        WHERE l.token_hash=%s AND l.revoked_at IS NULL AND a.published_at IS NOT NULL
    """ + (" FOR UPDATE OF l" if lock else ""), (_digest(token),)).fetchone()
    if not row:
        raise _missing_link()
    now = datetime.now(timezone.utc)
    if row["expires_at"] <= now:
        raise _missing_link()
    try:
        require_recipient(db, row["owner"], row["course_id"], row["group_code"])
    except AccountError:
        if not row["legacy_course_link"] or not retained_legacy_recipient(
            db, row["owner"], row["course_id"], row["group_code"],
        ):
            raise _missing_link() from None
    return row, now


def public_view(db, data):
    if set(data) - {"token"}:
        raise AccountError("Проверьте формат запроса.")
    row, _ = _resolve(db, data, lock=False)
    if row["submitted_at"]:
        return {"status": "submitted"}
    return {"assignment": {field: row["content"][field] for field in PUBLIC_FIELDS},
            "status": "ready"}


def public_submit(db, data):
    if set(data) - {"token", "text", "filename"}:
        raise AccountError("Проверьте формат запроса.")
    row, now = _resolve(db, data, lock=True)
    submission = submission_text(data.get("text"))
    filename = text(data.get("filename", ""), "Имя файла", 180)
    if filename and (not filename.casefold().endswith(".sql") or re.search(r"[\\/:\x00-\x1f\x7f]", filename)):
        raise AccountError("Выберите файл .sql или вставьте работу как текст.")
    if row["submitted_at"]:
        # Older records trimmed surrounding whitespace when accepting the original upload.
        if filename != row["filename"] or row["submission"] not in (submission, submission.strip()):
            raise AccountError("По этой ссылке работа уже сдана. Для повторной сдачи обратитесь к преподавателю.",
                               409, "submission_already_received")
    else:
        db.execute("""
            UPDATE homework_submission_links SET submission=%s, filename=%s, submitted_at=%s WHERE id=%s
        """, (submission, filename, now, row["id"]))
    return {"status": "submitted"}


SUBMISSION_ACTIONS = {
    "homework_links": list_links, "homework_create_link": create_link,
    "homework_revoke_link": revoke_link, "homework_submission": get_submission,
}
