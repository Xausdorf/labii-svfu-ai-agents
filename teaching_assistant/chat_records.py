from datetime import timezone

from .account_errors import AccountError


CHAT_ROWS = """SELECT c.*, p.brief, p.slides, p.theme, p.revision AS deck_revision
               FROM chats c LEFT JOIN presentation_chats p ON p.chat_id=c.id"""


def chat_record(row):
    chat = {"id": row["id"], "title": row["title"], "modelId": row["model_id"],
            "subjectId": str(row["subject_id"]) if row["subject_id"] else None,
            "updatedAt": row["updated_at"].astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z"),
            "revision": row["revision"], "messages": row["messages"]}
    if row.get("brief") is not None:
        chat.update(type="presentation", brief=row["brief"])
    return chat


def cover_title(slides):
    return slides[0]["title"].strip() or "Презентация"


def presentation_record(row):
    if not row.get("slides"):
        return None
    chat = chat_record(row)
    return {"id": chat["id"], "chatId": chat["id"], "subjectId": chat["subjectId"],
            "title": cover_title(row["slides"]), "slides": row["slides"],
            "theme": row["theme"], "updatedAt": chat["updatedAt"], "revision": row["deck_revision"]}


def owned_chat(db, owner, chat_id):
    row = db.execute(CHAT_ROWS + " WHERE c.id=%s", (chat_id,)).fetchone()
    if row and row["owner"] != owner:
        raise AccountError("Чат недоступен.", 404, "chat_unavailable")
    return row
