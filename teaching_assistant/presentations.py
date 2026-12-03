"""Содержание редактируемой презентации для полки преподавателя."""

import json
import re

from .contest_model import AccountModels, ContestModel
from .local_model import CALENDAR_TOOL_EXAMPLE, LocalModelError, ModelDirectory
from .memory_prompt import memory_context, with_memory


MAX_BRIEF = 2000
MAX_SLIDES = 8
MAX_TITLE = 120
MAX_BODY = 600
INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")
JSON_BLOCK = re.compile(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.IGNORECASE | re.DOTALL)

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
    "и закончи выводом или заданием. В примере укажи исходные данные, ход решения и результат. "
    "Проверь вычисления и шаги примера перед ответом. Пиши текст, который увидят студенты на экране. "
    "Если пользователь указал число слайдов, соблюдай его; иначе обычно достаточно 4–6. "
    "На каждом одна мысль и несколько коротких строк обычного текста. "
    "Не придумывай источники, цитаты и статистику. Вызови submit_presentation ровно один раз. "
    "Используй ясный обычный текст; формулы можно писать символами Unicode."
)
PLAIN_SLIDES = (
    "Ты преподаватель. Подготовь учебные слайды по заданию пользователя на его языке. "
    "Соблюдай число слайдов из задания; если число не указано, обычно достаточно четырёх. "
    "Объясни тему и приведи конкретный решённый пример "
    "с исходными данными и проверенным результатом. Начинай каждый слайд со строки "
    "«СЛАЙД: заголовок», затем пиши «ТЕКСТ: содержание». Используй эти две метки буквально "
    "на русском языке. Формулы пиши обычным текстом, например x². Начни сразу с первого слайда."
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

    def __init__(self):
        super().__init__("Модель вернула некорректные слайды. Попробуйте сгенерировать презентацию ещё раз.")


def valid_text(value: object, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip()) and not INVALID_TEXT.search(value)


def checked_slides(slides):
    if not isinstance(slides, list) or not 2 <= len(slides) <= MAX_SLIDES:
        raise PresentationFormatError
    for slide in slides:
        if (not isinstance(slide, dict) or set(slide) != {"title", "body"}
                or not valid_text(slide["title"], MAX_TITLE) or not valid_text(slide["body"], MAX_BODY)):
            raise PresentationFormatError
    return [{"title": slide["title"].strip(), "body": slide["body"].strip()} for slide in slides]


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate slide field")
    return fields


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
            # LM Studio can deliver a complete Markdown JSON block as ordinary message content.
            if isinstance(raw, str) and (block := JSON_BLOCK.fullmatch(raw.strip())):
                raw = block[1]
        draft = json.loads(raw, object_pairs_hook=_unique_fields)
        if not isinstance(draft, dict) or set(draft) != {"slides"}:
            raise ValueError
        return checked_slides(draft["slides"])
    except (TypeError, ValueError, KeyError, RecursionError) as error:
        raise PresentationFormatError from error


def plain_slides(message):
    # A second response in plain text needs no JSON escaping for quotes, equations or line breaks.
    raw = message.get("content")
    if not isinstance(raw, str) or message.get("tool_calls"):
        raise PresentationFormatError
    prefix, *blocks = re.split(r"^СЛАЙД:[ \t]*", raw.strip(), flags=re.MULTILINE)
    if prefix:
        raise PresentationFormatError
    slides = []
    for block in blocks:
        title, _, text = block.partition("\n")
        body = text.lstrip()
        if not body.startswith("ТЕКСТ:"):
            raise PresentationFormatError
        slides.append({"title": title.strip(), "body": body.removeprefix("ТЕКСТ:").strip()})
    return checked_slides(slides)


def subject_brief(question, subject):
    return (f"Предмет преподавателя (JSON): {json.dumps(subject, ensure_ascii=False)}\n\n" if subject else "") + question


def generate_presentation(payload: object, models: AccountModels | ModelDirectory, *, memories=(), subject_name=None, original_brief=None) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"brief", "model"}:
        raise ValueError("Передайте задание (brief) и выбранную модель (model).")
    if not valid_text(payload["brief"], MAX_BRIEF):
        raise ValueError(f"Введите задание длиной от 1 до {MAX_BRIEF} символов.")
    brief = payload["brief"].strip()
    model = models.select(payload["model"])
    if model is None:
        if " ".join(brief.casefold().split()) != "sql join":
            raise ValueError("В деморежиме доступен готовый пример «SQL JOIN». Для своей темы войдите в обычный аккаунт.")
        slides = [{"title": title, "body": body} for title, body in SQL_EXAMPLE]
    else:
        context = memory_context(memories)
        if original_brief and brief != original_brief:
            brief = f"Исходное задание: {original_brief}\n\nТекущая просьба преподавателя: {brief}"
        brief = subject_brief(brief, subject_name)
        examples = [] if isinstance(model, ContestModel) else CALENDAR_TOOL_EXAMPLE
        messages = [{"role": "system", "content": INSTRUCTIONS}, *examples,
                    {"role": "user", "content": brief}]
        message = model.complete(with_memory(messages, context), [DRAFT_TOOL], max_tokens=3072, require_tool=True)
        try:
            slides = model_slides(message)
        except PresentationFormatError:
            messages = [{"role": "system", "content": PLAIN_SLIDES}, {"role": "user", "content": brief}]
            slides = plain_slides(model.complete(with_memory(messages, context), [], max_tokens=3072))
    return {"title": slides[0]["title"], "slides": slides}
