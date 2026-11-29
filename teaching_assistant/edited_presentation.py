"""Export the current contents of a slide editor without invoking a model."""

from io import BytesIO
import re

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.util import Inches, Pt

from .presentation import HEIGHT, WIDTH


_PAPER_INK = {
    "cobalt": ("283FAB", "FBFBFF"),
    "vermilion": ("FFE8DA", "422319"),
    "meadow": ("204C42", "FAF8E5"),
}
_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _place_text(shape, text, top, height, size, ink, *, bold=False):
    shape.left, shape.top = Inches(0.85), Inches(top)
    shape.width, shape.height = Inches(WIDTH - 1.7), Inches(height)
    frame = shape.text_frame
    frame.text = text
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE if bold else MSO_ANCHOR.TOP
    for paragraph in frame.paragraphs:
        paragraph.font.name = "Arial"
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = RGBColor.from_string(ink)


def build_edited_presentation(payload):
    if not isinstance(payload, dict) or set(payload) != {"theme", "slides"}:
        raise ValueError("Передайте тему оформления и слайды.")
    theme, slides = payload["theme"], payload["slides"]
    if not isinstance(theme, str) or theme not in _PAPER_INK:
        raise ValueError("Неизвестная тема оформления.")
    if not isinstance(slides, list) or not 1 <= len(slides) <= 256:
        raise ValueError("В файле должно быть от 1 до 256 слайдов.")
    for slide in slides:
        if (not isinstance(slide, dict) or set(slide) != {"title", "body"}
                or not all(isinstance(value, str) and not _INVALID.search(value) for value in slide.values())
                or not (slide["title"].strip() or slide["body"].strip())):
            raise ValueError("Проверьте заголовок и текст каждого слайда.")

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(WIDTH), Inches(HEIGHT)
    deck.core_properties.title = (slides[0]["title"] or "Презентация")[:255]
    for index, content in enumerate(slides):
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        paper, ink = _PAPER_INK[theme] if index == 0 else ("FFFFFF", "202628")
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = RGBColor.from_string(paper)
        _place_text(slide.shapes.title, content["title"], 0.45, 1.9, 34, ink, bold=True)
        body = slide.shapes.add_textbox(0, 0, 1, 1)
        _place_text(body, content["body"], 2.58, 4.42, 22, ink)
    stream = BytesIO()
    deck.save(stream)
    return stream.getvalue()
