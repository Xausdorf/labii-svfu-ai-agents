"""Содержание редактируемой презентации для полки преподавателя."""

import json
import re

from .local_model import LocalModelError, ModelDirectory


MAX_BRIEF = 2000
MAX_SLIDES = 8
MAX_TITLE = 120
MAX_BODY = 600
INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")

SLIDE = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": MAX_TITLE},
        "body": {"type": "string", "minLength": 1, "maxLength": MAX_BODY},
    },
    "required": ["title", "body"],
    "additionalProperties": False,
}
DRAFT_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_presentation",
        "description": "Передать готовые слайды. Заголовок первого слайда задаёт название презентации.",
        "parameters": {
            "type": "object",
            "properties": {"slides": {"type": "array", "items": SLIDE, "minItems": 2, "maxItems": MAX_SLIDES}},
            "required": ["slides"],
            "additionalProperties": False,
        },
    },
}
INSTRUCTIONS = (
    "Ты готовишь учебную презентацию для преподавателя вуза. Составь слайды по заданию пользователя "
    "с учётом аудитории и цели. По умолчанию пиши по-русски. На обложке дай название и короткий "
    "подзаголовок. На следующих слайдах раскрой тему конкретными объяснениями, разбери пример "
    "и закончи выводом или заданием. Пиши текст, который увидят студенты на экране. "
    "Обычно достаточно 4–6 слайдов. На каждом одна мысль и несколько коротких строк обычного текста. "
    "Не придумывай источники, цитаты и статистику. Вызови submit_presentation ровно один раз. "
    'Если вызовы функций недоступны, верни только JSON с той же структурой {"slides":[{"title":"…","body":"…"}]}.'
)

SQL_EXAMPLE = (
    ("SQL JOIN", "Готовый демонстрационный пример. Как связать студентов с их работами и увидеть, кто ещё ничего не сдал."),
    ("Две таблицы, один ключ", "В students(id, name) две строки — (1, Анна) и (2, Борис).\n"
     "В works(id, student_id) тоже две — (10, 1) и (11, 1).\n"
     "Анна сдала две работы. У Бориса записей в works пока нет."),
    ("INNER JOIN оставляет совпадения", "SELECT s.name, w.id FROM students s\n"
     "INNER JOIN works w ON w.student_id = s.id;\n\n"
     "Запрос вернёт (Анна, 10) и (Анна, 11). Обе работы ссылаются на Анну."),
    ("LEFT JOIN сохраняет всех студентов", "SELECT s.name, w.id FROM students s\n"
     "LEFT JOIN works w ON w.student_id = s.id;\n\n"
     "Появится третья строка (Борис, NULL). Для неё не нашлось соответствующей работы."),
    ("Кто ещё ничего не сдал?", "К запросу с LEFT JOIN перед точкой с запятой добавьте WHERE w.id IS NULL. "
     "Останется Борис.\n\nКакие строки вернёт запрос, когда Борис сдаст первую работу?"),
)


class PresentationFormatError(LocalModelError):
    """Безопасное для показа описание ошибки в структуре слайдов."""


def valid_text(value: object, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip()) and not INVALID_TEXT.search(value)


def model_slides(message: dict) -> list[dict]:
    try:
        calls = message.get("tool_calls")
        if calls:
            if not isinstance(calls, list) or len(calls) != 1:
                raise ValueError
            function = calls[0]["function"]
            if function["name"] != DRAFT_TOOL["function"]["name"]:
                raise ValueError
            raw = function["arguments"]
        else:
            raw = message["content"]
        draft = json.loads(raw)
        if not isinstance(draft, dict) or set(draft) != {"slides"}:
            raise ValueError
        slides = draft["slides"]
        if not isinstance(slides, list) or not 2 <= len(slides) <= MAX_SLIDES:
            raise ValueError
        for slide in slides:
            if (not isinstance(slide, dict) or set(slide) != {"title", "body"}
                    or not valid_text(slide["title"], MAX_TITLE) or not valid_text(slide["body"], MAX_BODY)):
                raise ValueError
        return [{"title": slide["title"].strip(), "body": slide["body"].strip()} for slide in slides]
    except (TypeError, ValueError, KeyError, RecursionError) as error:
        raise PresentationFormatError(
            "Модель вернула некорректные слайды. Попробуйте сгенерировать презентацию ещё раз."
        ) from error


def generate_presentation(payload: object, models: ModelDirectory) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"brief", "model"}:
        raise ValueError("Передайте задание (brief) и выбранную модель (model).")
    if not valid_text(payload["brief"], MAX_BRIEF):
        raise ValueError(f"Введите задание длиной от 1 до {MAX_BRIEF} символов.")
    brief = payload["brief"].strip()
    model = models.select(payload["model"])
    if model is None:
        if " ".join(brief.casefold().split()) != "sql join":
            raise ValueError("Для своей темы выберите языковую модель. В деморежиме доступен готовый пример «SQL JOIN».")
        slides = [{"title": title, "body": body} for title, body in SQL_EXAMPLE]
    else:
        messages = [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": brief}]
        slides = model_slides(model.complete(messages, [DRAFT_TOOL], max_tokens=3072))
    return {"title": slides[0]["title"], "slides": slides}
