"""Export the current contents of a slide editor without invoking a model."""

import re

from .presentation_layout import THEMES, TextSlide, render_presentation


_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def build_edited_presentation(payload):
    if not isinstance(payload, dict) or set(payload) != {"theme", "slides"}:
        raise ValueError("Передайте тему оформления и слайды.")
    theme, slides = payload["theme"], payload["slides"]
    if not isinstance(theme, str) or theme not in THEMES:
        raise ValueError("Неизвестная тема оформления.")
    if not isinstance(slides, list) or not 1 <= len(slides) <= 256:
        raise ValueError("В файле должно быть от 1 до 256 слайдов.")
    for slide in slides:
        if (not isinstance(slide, dict) or set(slide) != {"title", "body"}
                or not all(isinstance(value, str) and not _INVALID.search(value) for value in slide.values())
                or not (slide["title"].strip() or slide["body"].strip())):
            raise ValueError("Проверьте заголовок и текст каждого слайда.")

    cover, *content = (TextSlide(**slide) for slide in slides)
    return render_presentation(cover, content, theme=theme)
