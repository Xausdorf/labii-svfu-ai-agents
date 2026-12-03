"""Compile bounded teaching content to native, editable PowerPoint shapes."""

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

from .harness import Tool, ToolFailure, ToolSpec


WIDTH, HEIGHT = 40 / 3, 7.5
INK, DARK, GREEN = "142E2A", "12352F", "236758"
MINT, PAPER, WHITE = "CFE7D8", "F1F7F3", "FFFFFF"
SUBTLE = "486861"
LIMITS = {"title": 90, "goals": 330, "explanation": 590, "example": 820, "exercise": 500}
CODE_LINES, CODE_LENGTH, SOURCE_LIMIT = 16, 1000, 5
PRESENTATION_INSTRUCTIONS = (
    "\nДля запроса слайдов вызови export_presentation. Найди нужное занятие и материалы через "
    "get_schedule и search_course, если контекст ещё не определён. Если точных source_ids нет, вызови search_course. "
    "Для слайдов к плану возьми "
    "тему, цели, данные примера и практику из обсуждённого плана и проверь требования по материалам. "
    "Если курс или требования неоднозначны, сначала уточни выбор. "
    "Для учебного примера используй маленькие вымышленные данные и покажи ожидаемый результат. "
    "Код помести в example_code. В example дай две короткие фразы о данных и результате, без повторения кода. "
    "Сверь пояснение с кодом: названия таблиц, полей или переменных должны совпадать, а результат должен "
    "следовать из указанных входных значений. "
    "В задании сохрани подтверждённые источником формат сдачи, критерии и баллы. "
    "При ошибке export_presentation поправь только указанное поле "
    "и повтори вызов один раз.\n"
)


def material_url(origin: str, source_id: str) -> str:
    return origin + "/api/materials?" + urlencode({"source": source_id})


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
    for index, line in enumerate(lines):
        y = 1.8 + index * (height + .18)
        _panel(slide, .82, y, 11.69, height, MINT if field == "goals" else WHITE)
        _box(slide, 1.14, y + .18, .56, .62, [str(index + 1)], field, 25, 22, GREEN, bold=True)
        step = re.sub(r"^(?:\d+[.)]|[-•])\s+", "", line)
        _box(slide, 1.94, y + .19, 10.17, height - .35, [step], field, 26, 18, INK)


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


def build_presentation(title, goals, explanation, example, exercise, *, sources, example_code=None):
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
            _example_slides(deck, code, content[field])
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


def presentation_tool(available_sources, origin, on_artifact):
    """Accept only catalog identifiers and assemble the only supported artifact type."""
    def export(title, goals, explanation, example, exercise, source_ids, example_code=None):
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
                                     sources=[(sources[key], material_url(origin, key)) for key in ids])
        on_artifact(content, ids)
        return {"artifact": "presentation.pptx"}

    fields = {key: {"type": "string", "description": f"{description} До {limit} символов."}
              for (key, limit), description in zip({**LIMITS, "example": 200}.items(), (
                  "Тема занятия.", "2–3 измеримые цели, каждая в новой строке.",
                  "Ключевые тезисы по теме, каждый в новой строке.",
                  "Учебный пример: конкретные входные данные и ожидаемый результат. Две короткие фразы. Код только в example_code.",
                  "Что выполнить и что сдать. Укажи формат, пояснение, критерии и баллы, если они есть в материале. Действия в новых строках.",
              ))}
    fields["source_ids"] = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": SOURCE_LIMIT}
    fields["example_code"] = {"type": "string", "description": (
        "Короткий фрагмент кода примера без ограды Markdown. Для SQL достаточно запросов SELECT/JOIN. "
        "Опусти поле или передай пустую строку для примера без кода."
    )}
    return Tool(ToolSpec("export_presentation", "Собрать редактируемый PPTX с целями, объяснением, примером, заданием и ссылками.",
                         {"type": "object", "properties": fields,
                          "required": [name for name in fields if name != "example_code"], "additionalProperties": False}),
                export)
