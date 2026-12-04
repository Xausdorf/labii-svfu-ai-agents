"""Shared layouts for editable PowerPoint slides."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from math import ceil

from PIL import ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Inches, Pt

from .harness import ToolFailure


WIDTH, HEIGHT = 40 / 3, 7.5
LEFT, BODY_WIDTH = .82, 11.69
BODY_TOP, BODY_HEIGHT = 1.8, 4.9
PAPER, INK, SUBTLE = "FFFFFF", "1B2540", "4A5876"
DEFAULT_THEME = "cobalt"


@dataclass(frozen=True)
class SlideTheme:
    cover: str
    cover_mark: str
    cover_subtitle: str
    accent: str
    tint: str


THEMES = {
    "cobalt": SlideTheme("203D8E", "ACC5FF", "D7E2FF", "294C9C", "ECF2FC"),
    "vermilion": SlideTheme("8B3E2C", "FFC9B2", "FFE7DB", "883C29", "FFF0E8"),
    "meadow": SlideTheme("204C42", "CDDF84", "E4EFDC", "245D49", "EDF5EF"),
}


@dataclass(frozen=True)
class TextSlide:
    title: str
    body: str
    field: str | None = None


@dataclass(frozen=True)
class CodeSlide:
    code: list[str]
    explanation: list[str]


@dataclass(frozen=True)
class TableSlide:
    title: str
    columns: list[str]
    rows: list[list[str]]


@dataclass(frozen=True)
class SourcesSlide:
    links: list[tuple[str, str]]


class PresentationError(ToolFailure):
    def __init__(self, field, problem):
        super().__init__("invalid_presentation", hint=f"{field}: {problem}")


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


def _style_text(shape, lines, field, preferred, minimum, color, *, bold=False, code=False, link=None,
                anchor=MSO_ANCHOR.TOP):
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
    frame.vertical_anchor = anchor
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


def _panel(slide, x, y, width, height, color):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(width), Inches(height))
    _fill(shape, color)
    shape.line.fill.background()
    shape.shadow.inherit = False


def _editable_text(shape, text, size, color, *, bold=False, anchor=MSO_ANCHOR.TOP):
    frame = shape.text_frame
    frame.text = text
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    frame.word_wrap = True
    frame.vertical_anchor = anchor
    for paragraph in frame.paragraphs:
        paragraph.alignment = PP_ALIGN.LEFT
        paragraph.font.name = "Arial"
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = RGBColor.from_string(color)


def _slide(deck, heading, theme, *, cover=False, heading_field="title"):
    # The title-only layout gives PowerPoint an actual title placeholder for navigation.
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    _fill(slide.background, theme.cover if cover else PAPER)
    title = slide.shapes.title
    title.left, title.top = Inches(LEFT), Inches(1.55 if cover else .6)
    title.width, title.height = Inches(BODY_WIDTH), Inches(3.35 if cover else .9)
    anchor = MSO_ANCHOR.BOTTOM if cover else MSO_ANCHOR.TOP
    size, color = (54, PAPER) if cover else (38, INK)
    if heading_field is None:
        _editable_text(title, heading, size, color, bold=True, anchor=anchor)
    else:
        _style_text(title, heading.splitlines(), heading_field, size, 35 if cover else 32,
                    color, bold=True, anchor=anchor)
    return slide


def _steps(slide, field, lines, theme):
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
        _panel(slide, LEFT, y, BODY_WIDTH, card_height, theme.tint)
        _box(slide, 1.14, y + .18, .56, .62, [str(index + 1)], field, 25, 22, theme.accent, bold=True)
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


def _example_slides(deck, code, explanation, theme):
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
        slide = _slide(deck, "Пример" if index == 0 else "Пример · продолжение", theme)
        panel_height = height / 72 + 2 * padding
        _panel(slide, LEFT, top, BODY_WIDTH, panel_height, theme.tint)
        _box(slide, 1.12, top + padding, code_width, height / 72, lines,
             "example_code", code_size, code_size, INK, code=True)
        if note_size and index == len(pages) - 1:
            note_top = top + panel_height + note_gap
            _box(slide, .86, note_top, note_width, label_height, [label], "example", 16, 16, theme.accent, bold=True)
            _box(slide, .86, note_top + label_height, note_width, note_height, explanation,
                 "example", note_size, note_size, INK)
    if not note_size:
        slide = _slide(deck, label, theme)
        _box(slide, .86, top, note_width, 4.9, explanation, "example", 28, 17, INK)


def _body(slide, field, lines):
    _box(slide, LEFT, BODY_TOP, BODY_WIDTH, BODY_HEIGHT, lines, field, 28, 21, INK)


def _table_slides(deck, heading, columns, rows, theme):
    width, available_height = BODY_WIDTH * 72, 4.95 * 72
    data = [columns, *rows]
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
        slide = _slide(deck, heading + (" · продолжение" if position > 1 else ""), theme,
                       heading_field="example_tables")
        indices = [0]
        height = heights[0]
        while position < len(data) and height + heights[position] <= available_height:
            indices.append(position)
            height += heights[position]
            position += 1
        if len(indices) == 1 and position < len(data):
            raise PresentationError("example_tables", "сократи значения, чтобы строка поместилась на слайде")
        table = slide.shapes.add_table(len(indices), len(columns), Inches(LEFT), Inches(BODY_TOP),
                                       Pt(width), Pt(height)).table
        for col, w in zip(table.columns, widths):
            col.width = Pt(w)
        for row_number, index in enumerate(indices):
            table.rows[row_number].height = Pt(heights[index])
            for col_number, value in enumerate(data[index]):
                cell = table.cell(row_number, col_number)
                _fill(cell, theme.accent if index == 0 else PAPER if index % 2 else theme.tint)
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
                paragraph.font.color.rgb = RGBColor.from_string(PAPER if index == 0 else INK)
        if not rows:
            _box(slide, .85, 2.65, 10, .6, ["0 строк"], "example", 20, 20, SUBTLE)
        if position == len(data):
            return


def _text_slide(deck, item, theme):
    slide = _slide(deck, item.title, theme, heading_field=None if item.field is None else "title")
    if item.field is None:
        body = slide.shapes.add_textbox(Inches(LEFT), Inches(BODY_TOP), Inches(BODY_WIDTH), Inches(BODY_HEIGHT))
        _editable_text(body, item.body, 23, INK)
    else:
        lines = item.body.splitlines()
        if item.field in {"goals", "exercise"} and 2 <= len(lines) <= 4:
            _steps(slide, item.field, lines, theme)
        else:
            _body(slide, item.field, lines)


def _sources_slide(deck, links, theme):
    slide = _slide(deck, "Источники", theme)
    for index, (label, url) in enumerate(links):
        y = BODY_TOP + index
        _panel(slide, LEFT, y, BODY_WIDTH, .88, theme.tint)
        _box(slide, 1.13, y + .15, 11, .65, [label], "source_ids", 20, 15, theme.accent, link=url)


def _cover_slide(deck, cover, theme):
    slide = _slide(deck, cover.title, theme, cover=True, heading_field=cover.field)
    if cover.field is None or cover.body:
        top, height = 5.18, 1.5
        if cover.body and not cover.title.strip():
            top, height = 1.55, 5.15
        elif cover.body and _text_height(cover.body.splitlines(), BODY_WIDTH * 72, 23) > height * 72:
            title = slide.shapes.title
            title.top, title.height = Inches(1.28), Inches(1.25)
            _editable_text(title, cover.title, 38, PAPER, bold=True)
            top, height = 2.7, 4.12
        subtitle = slide.shapes.add_textbox(Inches(LEFT), Inches(top), Inches(BODY_WIDTH), Inches(height))
        _editable_text(subtitle, cover.body, 23, theme.cover_subtitle)
    _panel(slide, LEFT, .94, BODY_WIDTH, .05, theme.cover_mark)


def render_presentation(cover: TextSlide, slides: Iterable[TextSlide | CodeSlide | TableSlide | SourcesSlide],
                        *, theme=DEFAULT_THEME):
    palette = THEMES[theme]
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(WIDTH), Inches(HEIGHT)
    title = cover.title if cover.field is None else " ".join(cover.title.splitlines())
    deck.core_properties.title = (title or "Презентация")[:255]
    _cover_slide(deck, cover, palette)

    for item in slides:
        if isinstance(item, TextSlide):
            _text_slide(deck, item, palette)
        elif isinstance(item, CodeSlide):
            _example_slides(deck, item.code, item.explanation, palette)
        elif isinstance(item, TableSlide):
            _table_slides(deck, item.title, item.columns, item.rows, palette)
        elif isinstance(item, SourcesSlide):
            _sources_slide(deck, item.links, palette)
    output = BytesIO()
    deck.save(output)
    return output.getvalue()
