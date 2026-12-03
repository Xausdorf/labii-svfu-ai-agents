"""Compile bounded teaching content to native, editable PowerPoint shapes."""

import json
import re
from functools import lru_cache
from io import BytesIO
from math import ceil
from urllib.parse import urlencode

from PIL import ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Inches, Pt

from .courses import NUMBERED_LESSON
from .harness import Tool, ToolFailure, ToolSpec
from .homework_sql import incomplete_joins
from .sql_example import (MAX_COLUMNS, MAX_INPUT_ROWS, MAX_RESULTS, MAX_TABLES, SqlExampleError, display_sql_cell,
                          prepare_sql_example, suggest_comparison_edit)


WIDTH, HEIGHT = 40 / 3, 7.5
INK, DARK, GREEN = "142E2A", "12352F", "236758"
MINT, PAPER, WHITE = "CFE7D8", "F1F7F3", "FFFFFF"
SUBTLE = "486861"
LIMITS = {"title": 90, "goals": 330, "explanation": 590, "example": 820, "exercise": 500}
CODE_LINES, CODE_LENGTH, SOURCE_LIMIT = 16, 1000, 5
DRAFT_SOURCE_LIMIT, DRAFT_EXCERPT_LIMIT, DRAFT_TEXT_BUDGET = 6, 3200, 9000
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
    "Для SQL SELECT передай входные таблицы через example_tables, по одной строке массива rows на запись. "
    "При сравнении запросов выбери данные, на которых видно изучаемое различие. "
    "В example сформулируй вопрос к этим данным. Таблицы результатов построит SQLite. "
    "Для остальных примеров в example объясни результат на конкретных данных. "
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
    "Для SQL SELECT передай example_tables — массив объектов с name, columns и rows для входных таблиц из FROM и JOIN. "
    "В rows передай массивы значений в порядке columns. При сравнении запросов выбери небольшие данные, "
    "на которых видно изучаемое различие. Результат запросов вычислит сервер. "
    'Если тема или требования неоднозначны, верни только {"clarification": true}.'
)
PRESENTATION_CLARIFY = "Уточните тему занятия или укажите точное название источника в новом запросе на PPTX."
PRESENTATION_CODE_REPAIR = (
    "Вызови repair_sql_example с исполняемыми запросами SQLite. Сверяй имена таблиц и столбцов с previous_tables "
    "и заданием. Передай каждый SELECT отдельным элементом queries, без комментариев и ограды Markdown. "
    "Если нужно сравнить INNER JOIN и LEFT JOIN, первым передай INNER JOIN, вторым LEFT JOIN. "
    "Используй строки из previous_tables без изменений. Если входных данных нет, передай example_tables с данными задания."
)
PRESENTATION_TABLE_REPAIR = (
    "Исправь входные данные демонстрационного SQL-примера. Верни JSON с единственным полем "
    "example_tables: массив объектов {name, columns, rows}. Для КАЖДОЙ таблицы из FROM и JOIN "
    "во всех запросах укажи её настоящее имя, все используемые столбцы и несколько строк. "
    "rows — массив массивов в порядке columns. Сохрани данные задания. Когда нужно показать "
    "разницу между INNER и LEFT JOIN, начни с двух разных ключей в таблице слева от LEFT JOIN. "
    "В правую таблицу добавь ключ только первой строки. Обе левые строки должны пройти WHERE/HAVING: "
    "сверь даты, числа и текст с условиями запросов. При повторной ошибке используй проверенную подсказку "
    "из error для твоих вымышленных данных. Если значения заданы преподавателем или источником, сохрани их. "
    "Если при этих значениях показать требуемую разницу нельзя, верни единственное поле clarification "
    "с коротким вопросом преподавателю. Сервер выполнит исходные запросы без изменений."
)


EXAMPLE_TABLES = {
    "type": "array", "maxItems": MAX_TABLES,
    "description": ("Для SELECT передай входные таблицы с именами из запроса. "
                    "rows — массив массивов значений в порядке columns."),
    "items": {
        "type": "object", "required": ["name", "columns", "rows"], "additionalProperties": False,
        "properties": {
            "name": {"type": "string"},
            "columns": {"type": "array", "maxItems": MAX_COLUMNS, "items": {"type": "string"}},
            "rows": {"type": "array", "maxItems": MAX_INPUT_ROWS, "items": {
                "type": "array", "items": {"type": ["string", "number", "null"]},
            }},
        },
    },
}


def sql_repair_tool(has_tables):
    properties = {"queries": {"type": "array", "minItems": 1, "maxItems": MAX_RESULTS,
                              "items": {"type": "string", "minLength": 1, "maxLength": CODE_LENGTH}}}
    if not has_tables:
        properties["example_tables"] = EXAMPLE_TABLES
    return {"type": "function", "function": {
        "name": "repair_sql_example",
        "description": "Передать отдельные запросы SELECT и при необходимости недостающие входные таблицы.",
        "parameters": {"type": "object", "properties": properties, "required": ["queries"],
                       "additionalProperties": False},
    }}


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


def presentation_fields(message, *, tool_name=None):
    text = message.get("content")
    if calls := message.get("tool_calls"):
        if tool_name is None or not isinstance(calls, list) or len(calls) != 1:
            return None
        try:
            function = calls[0]["function"]
            if function["name"] != tool_name:
                return None
            text = function["arguments"]
        except (KeyError, TypeError):
            return None
    if not isinstance(text, str):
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


class PresentationError(ToolFailure):
    def __init__(self, field, problem):
        super().__init__("invalid_presentation", hint=f"{field}: {problem}")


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


@lru_cache(maxsize=48)
def _font(size, bold):
    names = ("arialbd.ttf", "LiberationSans-Bold.ttf") if bold else ("arial.ttf", "LiberationSans-Regular.ttf")
    for filename in (*names, *("/usr/share/fonts/truetype/liberation2/" + name for name in names)):
        try:
            return ImageFont.truetype(filename, size * 4)
        except OSError:
            continue
    return None


def _line_count(text, width, size, bold, code):
    font = None if code else _font(size, bold)

    def measure(fragment):
        if font:
            return font.getlength(fragment) / 4
        return len(fragment) * size * (0.6 if code else 1.05)

    if measure(text) <= width:
        return 1
    count, line = 1, ""
    for word in re.findall(r"\s+|\S+", text):
        if not word.isspace() and measure(word) > width:
            return float("inf")
        candidate = line + word
        if not word.isspace() and measure(candidate) > width:
            count, line = count + 1, word
        else:
            line = candidate
    return count


def _text_height(lines, width, size, *, bold=False, code=False):
    gap = 2 if code else 8
    rows = sum(_line_count(line, width * .92, size, bold, code) for line in lines)
    return rows * size * 1.27 + (len(lines) - 1) * gap + 6


def _style_text(shape, lines, field, preferred, minimum, color, *, bold=False, code=False, link=None):
    for size in range(preferred, minimum - 1, -1):
        if _text_height(lines, shape.width.pt, size, bold=bold, code=code) <= shape.height.pt:
            break
    else:
        raise PresentationError(field, "сократи текст или разбей длинные строки")

    gap = 2 if code else 8
    frame = shape.text_frame
    frame.clear()
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.word_wrap = True
    for index, line in enumerate(lines):
        paragraph = frame.add_paragraph() if index else frame.paragraphs[0]
        paragraph.alignment = PP_ALIGN.LEFT
        paragraph.space_after = Pt(gap if index < len(lines) - 1 else 0)
        paragraph.space_before = Pt(0)
        paragraph.line_spacing = Pt(size * 1.27)
        run = paragraph.add_run()
        run.text = line
        run.font.name = "Courier New" if code else "Arial"
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = RGBColor.from_string(color)
        if link:
            run.hyperlink.address = link
            run.font.underline = True


def _box(slide, x, y, width, height, lines, *style, **options):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(height))
    _style_text(shape, lines, *style, **options)


def _fill(shape, color):
    shape.fill.solid()
    shape.fill.fore_color.rgb = RGBColor.from_string(color)


def _panel(slide, x, y, width, height, color, *, oval=False):
    shape = slide.shapes.add_shape(MSO_SHAPE.OVAL if oval else MSO_SHAPE.RECTANGLE,
                                  Inches(x), Inches(y), Inches(width), Inches(height))
    _fill(shape, color)
    shape.line.fill.background()
    shape.shadow.inherit = False


def _slide(deck, heading, *, cover=False):
    # The title-only layout gives PowerPoint an actual title placeholder for navigation.
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    _fill(slide.background, DARK if cover else PAPER)
    title = slide.shapes.title
    title.left, title.top = Inches(0.82), Inches(1.75 if cover else 0.6)
    title.width, title.height = Inches(8.0 if cover else 11.65), Inches(2.75 if cover else 0.88)
    _style_text(title, heading, "title", 54 if cover else 38, 35 if cover else 32,
                WHITE if cover else INK, bold=True)
    return slide


def _steps(slide, field, lines):
    height = (4.9 - (len(lines) - 1) * .18) / len(lines)
    steps = [re.sub(r"^(?:\d+[.)]|[-•])\s+", "", line) for line in lines]
    minimums = [max(.8, _text_height([step], 10.17 * 72, 18) / 72 + .35) for step in steps]
    remaining = 4.9 - (len(lines) - 1) * .18 - sum(minimums)
    if remaining < 0:
        _body(slide, field, lines)
        return
    uniform = all(value <= height for value in minimums)
    y = 1.8
    for index, step in enumerate(steps):
        card_height = height if uniform else minimums[index] + remaining / len(steps)
        _panel(slide, .82, y, 11.69, card_height, MINT if field == "goals" else WHITE)
        _box(slide, 1.14, y + .18, .56, .62, [str(index + 1)], field, 25, 22, GREEN, bold=True)
        _box(slide, 1.94, y + .19, 10.17, card_height - .35, [step], field, 26, 18, INK)
        y += card_height + .18


def _paginate_code(code, width, size, capacity, last_capacity):
    # Keep blank lines within a code block, and skip them at slide boundaries.
    nonblank = [i for i, line in enumerate(code) if line.strip()]

    @lru_cache(maxsize=None)
    def split(start):
        if start == len(nonblank):
            return (0, 0, 0, 0), []

        best = None
        for end in range(start + 1, len(nonblank) + 1):
            lines = code[nonblank[start]:nonblank[end - 1] + 1]
            height = _text_height(lines, width, size, code=True)
            if height > capacity:
                break
            height = ceil(height)
            last = end == len(nonblank)
            if last and height > last_capacity:
                continue
            rest = split(end)
            if rest is None:
                continue

            # Prefer fewer slides, avoid one-line tails and keep complete blocks together.
            splits_block = not last and nonblank[end] == nonblank[end - 1] + 1 and not lines[-1].rstrip().endswith(";")
            (count, singles, splits, height_squared), pages = rest
            score = (count + 1, singles + (end == start + 1), splits + splits_block, height_squared + height ** 2)
            if best is None or score < best[0]:
                best = score, [(lines, height), *pages]
        return best

    return split(0)


def _example_slides(deck, code, explanation):
    top, padding, code_width = 1.8, .22, 11.03
    capacity = int((7.02 - top - 2 * padding) * 72)
    label, label_height, note_gap, note_width = "Данные и результат", .37, .24, 11.55
    note_sizes = [(0, 0)]  # A separate result slide takes no space on the code slides.
    for size in range(20, 16, -1):
        height = _text_height(explanation, note_width * 72, size)
        if height <= 1.5 * 72:
            note_sizes.append((size, ceil(height) / 72))

    best = None
    for size in range(19, 15, -1):
        for note_size, note_height in note_sizes:
            last_capacity = capacity - (note_gap + label_height + note_height) * 72 if note_size else capacity
            layout = _paginate_code(code, code_width * 72, size, capacity, last_capacity)
            if layout is None:
                continue
            (count, singles, splits, _), pages = layout
            score = (count + (not note_size), singles, count, splits, -size, -note_size)
            if best is None or score < best[0]:
                best = score, size, note_size, note_height, pages
    if best is None:
        raise PresentationError("example_code", "сократи текст или разбей длинные строки")

    _, code_size, note_size, note_height, pages = best
    for index, (lines, height) in enumerate(pages):
        slide = _slide(deck, ["Пример" if index == 0 else "Пример · продолжение"])
        panel_height = height / 72 + 2 * padding
        _panel(slide, .82, top, 11.69, panel_height, DARK)
        _box(slide, 1.12, top + padding, code_width, height / 72, lines,
             "example_code", code_size, code_size, WHITE, code=True)
        if note_size and index == len(pages) - 1:
            note_top = top + panel_height + note_gap
            _box(slide, .86, note_top, note_width, label_height, [label], "example", 16, 16, GREEN, bold=True)
            _box(slide, .86, note_top + label_height, note_width, note_height, explanation,
                 "example", note_size, note_size, INK)
    if not note_size:
        slide = _slide(deck, [label])
        _box(slide, .86, top, note_width, 4.9, explanation, "example", 28, 17, INK)


def _body(slide, field, lines):
    _panel(slide, .82, 1.8, 11.69, 4.9, WHITE if field in {"explanation", "example"} else MINT)
    _box(slide, 1.22, 2.14, 10.87, 4.16, lines, field, 28, 21, INK)


def _table_slides(deck, heading, columns, rows):
    width, available_height = 11.69 * 72, 4.95 * 72
    data = [columns, *[tuple(map(display_sql_cell, row)) for row in rows]]
    for size in (20, 18, 16):
        # Reserve enough width for the widest single word, then distribute the rest.
        font = _font(size, True)
        widths = []
        for column in zip(*data):
            words = [word for cell in column for word in cell.split()] or [""]
            widest = max(font.getlength(word) / 4 if font else len(word) * size * 1.05 for word in words)
            widths.append(max(76, widest + 26))
        if sum(widths) <= width:
            break
    else:
        raise PresentationError("example_tables", "сократи имена столбцов или длинные значения для показа на слайде")
    extra = (width - sum(widths)) / len(widths)
    widths = [item + extra for item in widths]
    heights = []
    for index, row in enumerate(data):
        lines = max(_line_count(cell, w - 20, size, index == 0, False) for cell, w in zip(row, widths))
        heights.append(max(35, ceil(lines * size * 1.27 + 13)))
    position = 1
    while True:
        slide = _slide(deck, [heading + (" · продолжение" if position > 1 else "")])
        indices = [0]
        height = heights[0]
        while position < len(data) and height + heights[position] <= available_height:
            indices.append(position)
            height += heights[position]
            position += 1
        if len(indices) == 1 and position < len(data):
            raise PresentationError("example_tables", "сократи значения, чтобы строка поместилась на слайде")
        table = slide.shapes.add_table(len(indices), len(columns), Inches(.82), Inches(1.8),
                                       Pt(width), Pt(height)).table
        for col, w in zip(table.columns, widths):
            col.width = Pt(w)
        for row_number, index in enumerate(indices):
            table.rows[row_number].height = Pt(heights[index])
            for col_number, value in enumerate(data[index]):
                cell = table.cell(row_number, col_number)
                _fill(cell, DARK if index == 0 else WHITE if index % 2 else MINT)
                cell.margin_left = cell.margin_right = Pt(8)
                cell.margin_top = cell.margin_bottom = Pt(3)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.text = value
                frame = cell.text_frame
                frame.word_wrap = True
                paragraph = frame.paragraphs[0]
                paragraph.space_before = paragraph.space_after = Pt(0)
                paragraph.font.name, paragraph.font.size = "Arial", Pt(size)
                paragraph.font.bold = index == 0
                paragraph.font.color.rgb = RGBColor.from_string(WHITE if index == 0 else INK)
        if not rows:
            _box(slide, .85, 2.65, 10, .6, ["0 строк"], "example", 20, 20, SUBTLE)
        if position == len(data):
            return


def _sql_slides(deck, example):
    for table in example.tables:
        _table_slides(deck, "Исходные данные · " + table.name, table.columns, table.rows)
    for number, result in enumerate(example.results, 1):
        code = result.query.expandtabs(4).splitlines()
        layout = _paginate_code(code, 11.03 * 72, 18, 330, 330)
        if layout is None:
            raise PresentationError("example_code", "разбей длинную строку запроса")
        for page, (lines, height) in enumerate(layout[1]):
            slide = _slide(deck, [f"Запрос {number}" + (" · продолжение" if page else "")])
            _panel(slide, .82, 1.8, 11.69, height / 72 + .48, DARK)
            _box(slide, 1.13, 2.04, 11.03, height / 72, lines, "example_code", 18, 18, WHITE, code=True)
        _table_slides(deck, f"Результат {number}", result.columns, result.rows)


def build_presentation(title, goals, explanation, example, exercise, *, sources, example_code=None, sql_example=None):
    fields = {"title": title, "goals": goals, "explanation": explanation, "example": example, "exercise": exercise}
    content = {field: _prose(field, value, LIMITS[field]) for field, value in fields.items()}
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

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(WIDTH), Inches(HEIGHT)
    deck.core_properties.title = " ".join(content["title"])
    cover = _slide(deck, content["title"], cover=True)
    _panel(cover, 9.35, 1.97, 2.7, 2.7, GREEN, oval=True)
    _panel(cover, 10.32, 3.17, 2.3, 2.3, MINT, oval=True)

    for label, field in (("Цели", "goals"), ("Объяснение", "explanation"),
                         ("Пример", "example"), ("Задание", "exercise")):
        if field == "example" and code:
            if sql_example is None:
                _example_slides(deck, code, content[field])
            else:
                _sql_slides(deck, sql_example)
            continue
        slide = _slide(deck, [label])
        if field in {"goals", "exercise"} and 2 <= len(content[field]) <= 4:
            _steps(slide, field, content[field])
        else:
            _body(slide, field, content[field])

    slide = _slide(deck, ["Источники"])
    for index, (source, url) in enumerate(sources):
        label = f"{source['document']} · {source['section']}"
        y = 1.78 + index
        _panel(slide, .82, y, 11.69, .88, WHITE)
        _box(slide, 1.13, y + .15, 11, .65, [label], "source_ids", 20, 15, GREEN, link=url)

    output = BytesIO()
    deck.save(output)
    return output.getvalue()


def _check_assignment_example(assignment, sources, sql, question):
    task = "\n".join([assignment or "", *(source.get("text", "") for source in sources)])
    required = incomplete_joins(task, "")
    if not required:
        return
    indices = {}
    for i, result in enumerate(sql.results if sql else ()):
        evidence = incomplete_joins(task, result.query)
        if evidence and len(evidence.present) == 1:
            kind = next(iter(evidence.present))
            indices.setdefault(kind, []).append(i)
    if set(indices) != set(required.missing):
        raise PresentationError("example_code", "в задании нужно сравнить запросы: передай отдельный исполнимый "
                                "SELECT для каждого варианта — " + " и ".join(required.missing))
    # A comparison may legitimately illustrate equality. Require unmatched rows only for a lesson
    # that asks why the results differ and which rows survived.
    different_rows = re.search(r"строк\w*", task, re.I) and re.search(
        r"результат\w*\s+(?:различа|отлича)|(?:различи|отличи|разниц)\w*\s+(?:между\s+)?результат", task, re.I)
    equal_results = re.search(r"(?:одинаков|равн|равенств|совпадени)\w*\s+(?:(?:числ|количеств|набор)\w*\s+строк|результат|выборок)"
                              r"|(?:результат|выборк)\w*(?:\s+(?!(?:не|без)\b)[\w-]+){0,4}\s+(?:совпад|одинаков|равн|равен)"
                              r"|один и тот же результат",
                              question + "\n" + (assignment or ""), re.I)
    sizes = {kind: [len(sql.results[i].rows) for i in positions] for kind, positions in indices.items()}
    if different_rows and not equal_results and not any(
        0 < inner < left for inner in sizes["INNER JOIN"] for left in sizes["LEFT JOIN"]
    ):
        candidate = suggest_comparison_edit(sql, indices["INNER JOIN"], indices["LEFT JOIN"])
        raise PresentationError("example_tables", f"После выполнения SQL число строк: INNER JOIN {sizes['INNER JOIN']}, "
                                f"LEFT JOIN {sizes['LEFT JOIN']}. Покажи хотя бы одно совпадение и дополнительную "
                                "строку LEFT JOIN. Добавь запись в левую таблицу со значением ключа, "
                                "для которого нет соответствия в правой таблице и который проходит WHERE. " + candidate)


def presentation_tool(available_sources, origin, on_artifact, *, assignment_body=None, question=""):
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
        if (not example_code and isinstance(example, str)
                and re.search(r"```sql\s+select\b|(?:^|\n)\s*SELECT\s+(?:\*|\w+\.\w+).*?\bFROM\s", example, re.I | re.S)):
            raise PresentationError("example_code", "передай SELECT в example_code, а входные данные в example_tables")
        try:
            sql = prepare_sql_example(example_code, example_tables)
        except SqlExampleError as error:
            raise PresentationError(error.field, str(error)) from None
        _check_assignment_example(assignment_body, [sources[key] for key in ids], sql, question)
        content = build_presentation(title, goals, explanation, example, exercise, example_code=example_code,
                                     sql_example=sql,
                                     sources=[(sources[key], material_url(origin, key)) for key in ids])
        on_artifact(content, ids)
        return {"artifact": "presentation.pptx"}

    fields = {key: {"type": "string", "description": f"{description} До {limit} символов."}
              for (key, limit), description in zip({**LIMITS, "example": 200}.items(), (
                  "Тема занятия.", "2–3 измеримые цели, каждая в новой строке.",
                  "Ключевые тезисы по теме, каждый в новой строке.",
                  "Учебный пример. Для SELECT сформулируй вопрос к данным, для иных примеров поясни результат.",
                  "Что выполнить и что сдать. Укажи формат, пояснение, критерии и баллы, если они есть в материале. Действия в новых строках.",
              ))}
    fields["source_ids"] = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": SOURCE_LIMIT}
    fields["example_code"] = {"type": "string", "description": (
        "Короткий фрагмент кода примера без ограды Markdown. Для SQL передай исполнимые SELECT SQLite "
        "через точку с запятой. Поле обязательно, если заполнено example_tables."
    )}
    fields["example_tables"] = EXAMPLE_TABLES
    return Tool(ToolSpec("export_presentation", "Собрать редактируемый PPTX с целями, объяснением, примером, заданием и ссылками.",
                         {"type": "object", "properties": fields,
                          "required": [*LIMITS, "source_ids"], "additionalProperties": False}),
                export)
