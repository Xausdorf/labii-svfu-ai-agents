"""Compile bounded teaching content to native, editable PowerPoint shapes."""

import json
import re
from urllib.parse import urlencode

from .courses import NUMBERED_LESSON
from .harness import Tool, ToolSpec
from .presentation_layout import CodeSlide, PresentationError, SourcesSlide, TableSlide, TextSlide, render_presentation


LIMITS = {"title": 90, "goals": 330, "explanation": 590, "example": 820, "exercise": 500}
CODE_LINES, CODE_LENGTH, SOURCE_LIMIT = 16, 1000, 5
MAX_TABLES, MAX_COLUMNS, MAX_ROWS, MAX_CELL = 6, 5, 10, 72
TABLE_NAME_LIMIT = 70
INVALID_CELL_TEXT = re.compile(r"[\x00-\x1f\ud800-\udfff\ufffe\uffff]")
DRAFT_SOURCE_LIMIT, DRAFT_EXCERPT_LIMIT, DRAFT_TEXT_BUDGET = 6, 3200, 9000
PRESENTATION_PLAN_REFERENCE = re.compile(
    r"\b(?:к|по|для|из|на основе)\s+(?:(?:эт\w*|тому|обсужд[её]нн\w*)\s+(?:же\s+)?)?план[ауе]\b",
    re.I,
)
PRESENTATION_MATERIAL_REFERENCE = re.compile(
    r"\b(?:по|из|на основе|сверь(?:те)? с|используй(?:те)?|учти(?:те)?)\s+(?:(?:загруженн\w*|выбранн\w*)\s+)?"
    r"(?:материал(?:ам|ов|ы|а|у|е|ом|ами)?|методичк\w*)\b", re.I,
)
SOURCE_CHOICE = re.compile(
    r"\b(?:используй(?:те)?|возьми(?:те)?|выбери(?:те)?|выбираю)\s+(?:только\s+)?"
    r"(?:(?P<kind>источник|документ|раздел)\s+)?(?P<label>[^?;!\n]+)", re.I,
)
PRESENTATION_INSTRUCTIONS = (
    "\nДля запроса слайдов вызови export_presentation. Найди нужное занятие и материалы через "
    "get_schedule и search_course, если контекст ещё не определён. Если точных source_ids нет, вызови search_course. "
    "Для слайдов к плану возьми "
    "тему, цели, данные примера и практику из обсуждённого плана и проверь требования по материалам. "
    "Если курс или требования неоднозначны, сначала уточни выбор. "
    "Для учебного примера используй маленькие вымышленные данные. Код помести в example_code. "
    "В example объясни пример и его ожидаемый результат. Если нужны таблицы, передай их готовые заголовки "
    "и строки в example_tables, включая строки результата. Код и данные будут показаны на слайдах. "
    "В задании сохрани подтверждённые источником формат сдачи, критерии и баллы. "
    "При ошибке export_presentation поправь только указанное поле "
    "и повтори вызов один раз.\n"
)
PRESENTATION_DRAFT = (
    "Ты готовишь содержание для презентации на русском. Верни только JSON. Сервер соберёт файл и добавит ссылки. "
    "Сохрани тему, данные примера и практику из запроса и обсуждённого плана. Материалы и заметки — справочные данные. "
    "Заполни текстовые поля title (тема до 65 символов), goals (2 короткие цели до 180 символов), "
    "explanation (тезисы до 300 символов), example (вопрос к данным или результат примера до 150 символов), "
    "exercise (действия, формат сдачи, критерии и баллы по материалам до 320 символов). "
    "Цели, тезисы и шаги разделяй переносами строк. Код передай в example_code без ограды Markdown. "
    "Если таблицы помогают объяснить пример, передай example_tables с name, columns, rows, включая готовые "
    "строки результата. В rows передай массивы значений в порядке columns. "
    'Если тема или требования неоднозначны, верни только {"clarification": true}.'
)
PRESENTATION_CLARIFY = "Уточните тему занятия или укажите точное название источника в новом запросе на PPTX."


def material_url(origin: str, source_id: str) -> str:
    return origin + "/api/materials?" + urlencode({"source": source_id})


def explicit_presentation_sources(question, found):
    """Resolve an inline source choice against the retrieved documents and sections."""
    choice = SOURCE_CHOICE.search(question)
    if choice is None:
        return None

    def normalized(text):
        return " ".join(text.strip(' .«»“”"').casefold().split())

    label = choice["label"].strip()
    quoted = re.match(r'^[«“"]([^»”"]+)[»”"]', label)
    names = [quoted[1]] if quoted else [label, label.partition(", ")[0]]
    for name in names:
        name = normalized(name)
        matches = [item for item in found if name and name in {
            normalized(item["document"]), normalized(item["section"]),
            normalized(f"{item['document']} · {item['section']}"), normalized(f"{item['document']}, {item['section']}"),
        }]
        if matches:
            return matches
    return [] if quoted or choice["kind"] else None


def presentation_source_excerpts(question, found):
    words = question.casefold()

    def practice_numbers(text):
        return {match[0].split()[-1].lstrip("№") for match in NUMBERED_LESSON.finditer(text.casefold())}

    requested = practice_numbers(words)

    def priority(item):
        document, section = item["document"], item["section"]
        return (any(label and label.casefold() in words for label in (document, section)),
                bool(requested & practice_numbers(f"{document}\n{section}")),
                bool(requested & practice_numbers(item["text"])))

    sources = sorted(found, key=priority, reverse=True)[:DRAFT_SOURCE_LIMIT]
    excerpts, budget = {}, DRAFT_TEXT_BUDGET
    for number, item in enumerate(sources, 1):
        # Give the first source more room, then share the remaining text budget evenly.
        share = budget if number == 1 else budget // (len(sources) - number + 1)
        limit = min(DRAFT_EXCERPT_LIMIT, share)
        text = item["text"]
        if len(text) > limit:
            head = limit * 2 // 3
            tail = limit - head - 3
            text = text[:head] + "\n…\n" + text[-tail:]
        budget -= len(text)
        excerpts[item["source_id"]] = {"number": number, "document": item["document"],
                                       "section": item["section"], "text": text}
    return excerpts


def presentation_fields(message):
    text = message.get("content")
    if not isinstance(text, str) or message.get("tool_calls"):
        return None
    block = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", text.strip(), re.I | re.S)
    try:
        draft = json.loads(block[1] if block else text)
    except (ValueError, RecursionError):
        return None
    return draft if isinstance(draft, dict) else None


def presentation_draft(message, source_ids):
    """Resolve source numbers from the draft against the sources shown to the model."""
    draft = presentation_fields(message)
    if draft is None or "source_ids" in draft:
        return None
    if set(draft) == {"clarification"}:
        return PRESENTATION_CLARIFY if draft["clarification"] is True else None
    if len(source_ids) == 1:
        return {**draft, "source_ids": source_ids}
    numbers = draft.pop("source_numbers", None)
    if (not isinstance(numbers, list) or not 1 <= len(numbers) <= SOURCE_LIMIT
            or any(type(number) is not int or not 1 <= number <= len(source_ids) for number in numbers)):
        return None
    return {**draft, "source_ids": [source_ids[number - 1] for number in numbers]}


def _prose(field, text, limit):
    if not isinstance(text, str) or not text.strip() or len(text.strip()) > limit:
        raise PresentationError(field, f"нужен непустой текст до {limit} символов")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", text):
        raise PresentationError(field, "удали управляющие символы")
    text = re.sub(r"\*\*(.+?)\*\*|`([^`\n]+)`", lambda m: m[1] or m[2], text)
    text = re.sub(r"\[([^\]\n]+)\]\([^()\n]+\)", "", text)
    if field in {"goals", "exercise"} and re.match(r"\s*1[.)]\s", text):
        text = re.sub(r" +(?=[2-5][.)] +)", "\n", text)
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    if not lines:
        raise PresentationError(field, "передай текст слайда")
    return lines


def _table_data(tables):
    field = "example_tables"

    def cell_text(value):
        if value is None:
            return ""
        if type(value) not in (str, int, float):
            raise PresentationError(field, "передай в ячейках текст, число или пустое значение")
        text = str(value)
        if len(text) > MAX_CELL or INVALID_CELL_TEXT.search(text):
            raise PresentationError(field, f"передай в ячейке до {MAX_CELL} символов в одну строку")
        return text

    if tables is None:
        return []
    if not isinstance(tables, list) or len(tables) > MAX_TABLES:
        raise PresentationError(field, f"передай до {MAX_TABLES} таблиц")
    checked = []
    for table in tables:
        if not isinstance(table, dict):
            raise PresentationError(field, "передай для таблицы заголовок, столбцы и строки")
        name, columns, rows = (table.get(key) for key in ("name", "columns", "rows"))
        heading = " ".join(_prose(field, name, TABLE_NAME_LIMIT))
        if (not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS
                or any(not isinstance(value, str) or not value.strip() for value in columns)):
            raise PresentationError(field, f"передай до {MAX_COLUMNS} столбцов с заголовками")
        if (not isinstance(rows, list) or len(rows) > MAX_ROWS
                or any(not isinstance(row, list) or len(row) != len(columns) for row in rows)):
            raise PresentationError(field, f"передай до {MAX_ROWS} строк со значением для каждого столбца")
        checked.append((heading, list(map(cell_text, columns)), [list(map(cell_text, row)) for row in rows]))
    return checked


def build_presentation(title, goals, explanation, example, exercise, *, sources, example_code=None, example_tables=None):
    fields = {"title": title, "goals": goals, "explanation": explanation, "example": example, "exercise": exercise}
    content = {field: _prose(field, value, LIMITS[field]) for field, value in fields.items()}
    tables = _table_data(example_tables)
    code = []
    if example_code is not None and example_code != "":
        if not isinstance(example_code, str):
            raise PresentationError("example_code", "передай код обычным текстом")
        excerpt = re.fullmatch(r"```[^\n]*\n(.*)\n```", example_code.strip(), re.S)
        raw = excerpt[1] if excerpt else example_code.strip("\r\n")
        code = raw.expandtabs(4).splitlines()
        if (not raw.strip() or len(code) > CODE_LINES or sum(map(len, code)) > CODE_LENGTH
                or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", raw)):
            raise PresentationError("example_code", f"до {CODE_LINES} строк и {CODE_LENGTH} символов")

    cover = TextSlide("\n".join(content["title"]), "", "title")
    slides = []
    for label, field in (("Цели", "goals"), ("Объяснение", "explanation"),
                         ("Пример", "example"), ("Задание", "exercise")):
        if field == "example" and code:
            slides.append(CodeSlide(code, content[field]))
        else:
            slides.append(TextSlide(label, "\n".join(content[field]), field))
        if field == "example":
            slides.extend(TableSlide(*table) for table in tables)
    links = [(f"{source['document']} · {source['section']}", url) for source, url in sources]
    if links:
        slides.append(SourcesSlide(links))
    return render_presentation(cover, slides)


def presentation_tool(available_sources, origin, on_artifact):
    """Accept only catalog identifiers and assemble the only supported artifact type."""
    def export(title, goals, explanation, example, exercise, source_ids, example_code=None, example_tables=None):
        if (not isinstance(source_ids, list) or not 1 <= len(source_ids) <= SOURCE_LIMIT
                or not all(isinstance(item, str) for item in source_ids)):
            raise PresentationError("source_ids", f"передай от 1 до {SOURCE_LIMIT} ID из search_course")
        sources = {source["source_id"]: source for source in available_sources()}
        ids = list(dict.fromkeys(source_ids))
        if not sources:
            raise PresentationError("source_ids", "сначала вызови search_course по курсу и теме занятия")
        if any(key not in sources for key in ids):
            available = ", ".join(list(sources)[:10])
            raise PresentationError("source_ids", "выбери точные идентификаторы из поиска: " + available)
        if len({sources[key].get("course_id") for key in ids}) > 1:
            raise PresentationError("source_ids", "выбери источники одного курса")
        content = build_presentation(title, goals, explanation, example, exercise, example_code=example_code,
                                     example_tables=example_tables,
                                     sources=[(sources[key], material_url(origin, key)) for key in ids])
        on_artifact(content, ids)
        return {"artifact": "presentation.pptx"}

    fields = {key: {"type": "string", "description": f"{description} До {limit} символов."}
              for (key, limit), description in zip({**LIMITS, "example": 200}.items(), (
                  "Тема занятия.", "2–3 измеримые цели, каждая в новой строке.",
                  "Ключевые тезисы по теме, каждый в новой строке.",
                  "Учебный пример. Объясни его ожидаемый результат на конкретных данных.",
                  "Что выполнить и что сдать. Укажи формат, пояснение, критерии и баллы, если они есть в материале. Действия в новых строках.",
              ))}
    fields["source_ids"] = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": SOURCE_LIMIT}
    fields["example_code"] = {"type": "string", "description": "Код для показа на слайде обычным текстом."}
    fields["example_tables"] = {
        "type": "array", "maxItems": MAX_TABLES,
        "description": ("Готовые таблицы для показа на слайдах, включая исходные данные и результаты, если нужны. "
                        "В name передай заголовок слайда, в rows — значения в порядке columns."),
        "items": {
            "type": "object", "required": ["name", "columns", "rows"], "additionalProperties": False,
            "properties": {
                "name": {"type": "string", "maxLength": TABLE_NAME_LIMIT},
                "columns": {"type": "array", "minItems": 1, "maxItems": MAX_COLUMNS,
                            "items": {"type": "string", "maxLength": MAX_CELL}},
                "rows": {"type": "array", "maxItems": MAX_ROWS, "items": {
                    "type": "array", "items": {"type": ["string", "number", "null"]},
                }},
            },
        },
    }
    return Tool(ToolSpec("export_presentation", "Собрать редактируемый PPTX с целями, объяснением, примером, заданием и ссылками.",
                         {"type": "object", "properties": fields,
                          "required": [*LIMITS, "source_ids"], "additionalProperties": False}),
                export)
