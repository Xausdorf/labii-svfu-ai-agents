"""Tools for the draft workflow. Uploaded SQL is only read as text."""

from io import BytesIO

from .harness import Tool, ToolFailure, ToolSpec


MATERIALS_URL = "https://materials.example.invalid/"
STRING = {"type": "string"}
STRINGS = {"type": "array", "items": STRING}
OBJECT = {"type": "object"}


def export_presentation(title, goals, explanation, example, exercise, source_ids):
    from pptx import Presentation

    if not all(isinstance(value, str) and value.strip() for value in
               (title, goals, explanation, example, exercise)):
        raise ValueError("Fill in all sections")
    deck = Presentation()
    opening = deck.slides.add_slide(deck.slide_layouts[0])
    opening.shapes.title.text = title
    for heading, body in [("Цели", goals), ("Объяснение", explanation),
                          ("Пример", example), ("Задание", exercise)]:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = heading
        slide.placeholders[1].text = body
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Источники"
    frame = slide.placeholders[1].text_frame
    for index, source_id in enumerate(source_ids):
        paragraph = frame.add_paragraph() if index else frame.paragraphs[0]
        run = paragraph.add_run()
        run.text = source_id
        run.hyperlink.address = MATERIALS_URL + source_id
    output = BytesIO()
    deck.save(output)
    return output.getvalue()


def workflow_tools(service, *, source_ids, uploaded_file, on_preview, on_artifact):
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

    def export(title, goals, explanation, example, exercise, source_ids):
        validate_sources(source_ids)
        if not source_ids:
            raise ValueError("Sources are required")
        on_artifact("presentation.pptx", export_presentation(
            title, goals, explanation, example, exercise, source_ids))
        return {"artifact": "presentation.pptx"}

    draft_fields = {
        "kind": {"type": "string", "enum": ["assignment", "announcement", "review"]},
        "course_id": STRING, "group": STRING, "text": STRING,
        "due_at": {"type": "string", "description": "ISO 8601 с UTC-смещением. Опусти, если срок неизвестен."},
        "source_ids": STRINGS,
        "plan": {"type": "array", "items": OBJECT,
                 "description": "Этапы занятия. У каждого title, minutes (целое), activity."},
        "criteria": {"type": "array", "items": OBJECT,
                     "description": "Для SQL ключи id (inner_join, left_join, comparison), "
                                    "status (met, missing, incorrect), evidence, suggestion."},
        "rubric_max": {"type": "object", "description": "Максимумы correctness и comparison."},
        "submission": {"type": "string", "description": "Имя прочитанного файла для черновика отзыва."},
    }
    deck_fields = {key: STRING for key in ("title", "goals", "explanation", "example", "exercise")}
    deck_fields["source_ids"] = STRINGS
    return (
        Tool(spec("save_draft", "Сохранить редактируемый проект задания, объявления или отзыва.",
                  draft_fields, ("kind", "course_id", "group", "text")), save_draft),
        Tool(spec("preview_draft", "Показать текущую версию для отдельного подтверждения преподавателем.",
                  {}), preview_draft),
        Tool(spec("publish", "Записать публикацию. Требуется явное подтверждение преподавателя "
                  "через отдельное действие, не через чат.", {}), publish),
        Tool(spec("export_presentation", "Собрать редактируемый PPTX с разделами и ссылками.",
                  deck_fields, deck_fields), export),
        Tool(spec("read_submission", "Прочитать приложенный SQL как данные. Не исполняет код.",
                  {}), read_submission),
    )
