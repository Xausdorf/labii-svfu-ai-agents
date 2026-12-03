"""Tools for the draft workflow. Uploaded SQL is only read as text."""

from teaching_assistant.harness import Tool, ToolFailure, ToolSpec


MATERIALS_URL = "https://materials.example.invalid/"
STRING = {"type": "string"}
STRINGS = {"type": "array", "items": STRING}
OBJECT = {"type": "object"}


def workflow_tools(service, *, source_ids, uploaded_file, on_preview, allow_publish=True):
    def spec(name, description, properties, required=()):
        return ToolSpec(name, description, {
            "type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False,
        })

    def validate_sources(ids):
        if not isinstance(ids, list) or not all(isinstance(item, str) and item in source_ids for item in ids):
            raise ValueError("Unknown source ID")

    def save_draft(kind, course_id, group, text, due_at=None, source_ids=None, plan=None,
                   criteria=None, rubric_max=None, submission=None):
        ids = [] if source_ids is None else source_ids
        validate_sources(ids)
        return service.save(dict(kind=kind, course_id=course_id, group=group, text=text,
                                 due_at=due_at, source_ids=ids, plan=plan, criteria=criteria,
                                 rubric_max=rubric_max, submission=submission))

    def preview_draft():
        result = service.preview()
        on_preview(result)
        return {key: value for key, value in result.items() if key != "token"}

    def publish():
        result = service.publish_from_chat()
        if result["status"] == "confirmation_required":
            raise ToolFailure("confirmation_required")
        return result

    def read_submission():
        filename, body = uploaded_file()
        try:
            if not filename.endswith(".sql") or not body:
                raise ValueError
            sql = body.decode("utf-8")
            if not sql.strip() or "\x00" in sql:
                raise ValueError
        except (UnicodeError, ValueError):
            raise ToolFailure("invalid_file") from None
        return {"filename": filename, "sql_text": sql}

    draft_fields = {
        "kind": {"type": "string", "enum": ["assignment", "announcement", "review"]},
        "course_id": STRING, "group": STRING, "text": STRING,
        "due_at": {"type": "string", "description": "ISO 8601 с UTC-смещением. Опусти, если срок неизвестен."},
        "source_ids": STRINGS,
        "plan": {"type": "array", "items": OBJECT,
                 "description": "Этапы занятия. У каждого title, minutes (целое), activity."},
        "criteria": {"type": "array", "items": {"anyOf": [{
            "type": "object", "properties": {
                "title": STRING, "status": {"enum": ["met", "missing", "incorrect"]},
                "evidence": STRING, "suggestion": STRING},
            "required": ["title", "status", "evidence", "suggestion"], "additionalProperties": False}, {
            "type": "object", "properties": {"title": STRING, "max": {"type": "integer", "minimum": 1}},
            "required": ["title", "max"], "additionalProperties": False}]},
            "description": "Проверь требования задания по работе студента. Укажи название требования, статус, "
                           "точную цитату или конкретный пропуск и совет при необходимости."},
        "rubric_max": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 1},
                       "description": "Названия критериев из источника и максимальный балл по каждому."},
        "submission": {"type": "string", "description": "Имя прочитанного файла для черновика отзыва."},
    }
    return (
        Tool(spec("save_draft", "Сохранить редактируемый проект задания, объявления или отзыва.",
                  draft_fields, ("kind", "course_id", "group", "text")), save_draft),
        Tool(spec("preview_draft", "Показать текущую версию для отдельного подтверждения преподавателем.",
                  {}), preview_draft),
        Tool(spec("publish", "Записать публикацию. Требуется явное подтверждение преподавателя "
                  "через отдельное действие, не через чат.", {}), publish, enabled=allow_publish),
        Tool(spec("read_submission", "Прочитать приложенный SQL как данные. Не исполняет код.",
                  {}), read_submission),
    )
