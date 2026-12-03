"""Transactions for the single editable deck in each presentation chat."""

import json
from uuid import UUID

from psycopg.types.json import Jsonb

from .account_errors import AccountError
from .chat_records import chat_record, cover_title, owned_chat, presentation_record
from .contest_model import CHAT_MODELS, WORKSTATION_MODEL
from .memory import memory_subject
from .presentations import INVALID_TEXT, MAX_BRIEF, valid_text


WEB_MODEL_ROUTES = {WORKSTATION_MODEL, *CHAT_MODELS}


def presentation_uuid(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise AccountError("Проверьте идентификатор презентации или запроса.") from None


def _subject(db, owner, value):
    subject = memory_subject(value)
    if subject and not db.execute("SELECT 1 FROM subjects WHERE owner=%s AND id=%s", (owner, subject)).fetchone():
        raise AccountError("Предмет недоступен.", 404, "subject_unavailable")
    return subject


def _row(db, owner, data):
    row = owned_chat(db, owner, presentation_uuid(data.get("chatId")))
    if not row or row["brief"] is None:
        raise AccountError("Чат презентации недоступен.", 404, "chat_unavailable")
    return row


def _state(row):
    return {"chat": chat_record(row), "presentation": presentation_record(row)}


def _check_revision(row, expected, *, deck=False):
    if type(expected) is not int or expected < 0:
        raise AccountError("Проверьте версию презентации.")
    if expected != row["deck_revision" if deck else "revision"]:
        raise AccountError("Презентация изменилась. Проверьте свежую версию и повторите правку.",
                           409, "revision_conflict", **_state(row))


def _create(db, owner, data):
    chat_id = presentation_uuid(data.get("chatId"))
    brief, model = data.get("brief"), data.get("model")
    if not valid_text(brief, MAX_BRIEF) or not valid_text(model, 200):
        raise AccountError("Укажите тему презентации.")
    subject = _subject(db, owner, data.get("subjectId"))
    brief = brief.strip()
    existing = owned_chat(db, owner, chat_id)
    if existing:
        if (existing["brief"], existing["subject_id"]) == (brief, subject):
            return _state(existing)
        raise AccountError("Такой чат уже существует.", 409, "chat_conflict")
    if db.execute("SELECT 1 FROM deleted_chats WHERE owner=%s AND id=%s", (owner, chat_id)).fetchone():
        raise AccountError("Чат уже удалён.", 410, "chat_deleted")
    result = db.execute("""INSERT INTO chats(id, owner, title, model_id, subject_id, messages, updated_at, revision)
                           VALUES (%s,%s,%s,%s,%s,'[]',clock_timestamp(),1) ON CONFLICT DO NOTHING""",
                        (chat_id, owner, " ".join(brief.split())[:100], model, subject))
    if not result.rowcount:
        raise AccountError("Чат недоступен.", 404, "chat_unavailable")
    theme = ("cobalt", "meadow", "vermilion")[UUID(chat_id).int % 3]
    db.execute("INSERT INTO presentation_chats(chat_id,brief,theme) VALUES (%s,%s,%s)", (chat_id, brief, theme))
    return _state(_row(db, owner, data))


def checked_editor_slides(slides):
    if not isinstance(slides, list) or not 1 <= len(slides) <= 256:
        raise AccountError("В презентации должно быть от 1 до 256 слайдов.")
    ids = set()
    for slide in slides:
        if not isinstance(slide, dict) or set(slide) != {"id", "title", "body"}:
            raise AccountError("Проверьте поля слайда.")
        key = presentation_uuid(slide["id"])
        if key in ids or not all(isinstance(s, str) and not INVALID_TEXT.search(s)
                                and "\ufffe" not in s and "\uffff" not in s for s in (slide["title"], slide["body"])):
            raise AccountError("Проверьте содержимое слайда.")
        if not (slide["title"].strip() or slide["body"].strip()) or len(slide["title"]) > 500 or len(slide["body"]) > 8000:
            raise AccountError("Введите заголовок до 500 символов или текст до 8000 символов.")
        ids.add(key)
    if len(json.dumps(slides, ensure_ascii=False).encode()) > 490 * 1024:
        raise AccountError("Презентация слишком велика для сохранения.", 413)
    return slides


def _save_slides(db, row, slides):
    checked_editor_slides(slides)
    db.execute("UPDATE presentation_chats SET slides=%s, revision=revision+1 WHERE chat_id=%s",
               (Jsonb(slides), row["id"]))


def _chat_title(row, slides):
    original = (cover_title(row["slides"])[:200] if row["slides"]
                else " ".join(row["brief"].split())[:100])
    return cover_title(slides)[:200] if slides and row["title"] == original else row["title"]


def _manual_save(db, owner, data):
    row = _row(db, owner, data)
    if not row["slides"]:
        raise AccountError("Дождитесь создания презентации.", 409)
    if data.get("slides") != row["slides"]:
        _check_revision(row, data.get("expectedRevision"), deck=True)
        _save_slides(db, row, data.get("slides"))
        db.execute("UPDATE chats SET updated_at=clock_timestamp(), title=%s, revision=revision+1 WHERE id=%s",
                   (_chat_title(row, data["slides"]), row["id"]))
    return _state(_row(db, owner, data))


def _move(db, owner, data):
    row = _row(db, owner, data)
    if "subjectId" not in data:
        raise AccountError("Укажите предмет.")
    subject = _subject(db, owner, data["subjectId"])
    if subject != row["subject_id"]:
        _check_revision(row, data.get("expectedRevision"))
        db.execute("UPDATE chats SET subject_id=%s, revision=revision+1 WHERE id=%s", (subject, row["id"]))
    return _state(_row(db, owner, data))


def _turn_state(db, owner, data):
    row = _row(db, owner, data)
    key = presentation_uuid(data.get("requestId"))
    question, model = data.get("question"), data.get("model")
    if not valid_text(question, MAX_BRIEF) or not valid_text(model, 200):
        raise AccountError("Введите сообщение для ассистента.")
    for message in row["messages"]:
        if message.get("requestId") == key:
            saved_model = message.get("model")
            model_changed = (data.get("explicitModel", True) and saved_model in WEB_MODEL_ROUTES
                             and model in WEB_MODEL_ROUTES and model != saved_model)
            if message["text"] != question.strip() or model_changed:
                raise AccountError("Такой запрос уже выполнен с другими параметрами.", 409)
            return row, True
    _check_revision(row, data.get("expectedRevision"))
    return row, False


def _begin(db, owner, data):
    row, done = _turn_state(db, owner, data)
    result = _state(row)
    subject = db.execute("SELECT name FROM subjects WHERE owner=%s AND id=%s", (owner, row["subject_id"])).fetchone()
    return {**result, "done": done, "subjectName": subject["name"] if subject else None}


def _finish(db, owner, data):
    row, done = _turn_state(db, owner, data)
    if done:
        return _state(row)
    slides, answer = data["slides"], data["answer"]
    user = {"role": "user", "text": data["question"].strip(), "requestId": presentation_uuid(data["requestId"]), "model": data["model"]}
    reply = {"role": "assistant", "text": answer}
    if slides is not None:
        _save_slides(db, row, slides)
        reply["presentationId"] = row["id"]
    messages = [*row["messages"], user, reply]
    if len(messages) > 1000 or len(json.dumps(messages, ensure_ascii=False).encode()) > 512 * 1024:
        raise AccountError("История этого чата достигла предельного размера.", 413)
    db.execute("""UPDATE chats SET messages=%s, title=%s, model_id=%s, updated_at=clock_timestamp(), revision=revision+1
                  WHERE id=%s""", (Jsonb(messages), _chat_title(row, slides), data["model"], row["id"]))
    return _state(_row(db, owner, data))


PRESENTATION_ACTIONS = {
    "create_presentation_chat": _create, "move_presentation_chat": _move, "save_presentation_slides": _manual_save,
    "begin_presentation_turn": _begin, "finish_presentation_turn": _finish,
}
