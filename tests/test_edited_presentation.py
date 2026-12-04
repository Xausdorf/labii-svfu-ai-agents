from io import BytesIO
import unittest

from pptx import Presentation
from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches

from teaching_assistant.edited_presentation import build_edited_presentation
from teaching_assistant.presentation import build_presentation


class EditedPresentationTests(unittest.TestCase):
    def test_course_and_editor_exports_share_the_accent_layout(self):
        edited = build_edited_presentation({"theme": "cobalt", "slides": [
            {"title": "Свет и линзы", "body": "Оптические приборы"},
            {"title": "Объяснение", "body": "Собирающая линза преломляет свет."},
        ]})
        course = build_presentation(
            "Свет и линзы", "Найти фокус линзы.", "Собирающая линза преломляет свет.",
            "Луч преломляется к фокусу.", "Постройте ход лучей.",
            sources=[({"document": "Оптика", "section": "Линзы"}, "https://teacher.example/optics")],
        )
        editor_deck, course_deck = (Presentation(BytesIO(content)) for content in (edited, course))
        for deck in (editor_deck, course_deck):
            cover = deck.slides[0]
            self.assertEqual(str(cover.background.fill.fore_color.rgb), "203D8E")
            accent, = [shape for shape in cover.shapes if not shape.has_text_frame or not shape.text]
            self.assertEqual(accent.auto_shape_type, MSO_AUTO_SHAPE_TYPE.RECTANGLE)
            self.assertLess(accent.top + accent.height, cover.shapes.title.top)
            self.assertEqual(str(accent.fill.fore_color.rgb), "ACC5FF")
        for editor_slide, course_slide in ((editor_deck.slides[0], course_deck.slides[0]),
                                           (editor_deck.slides[1], course_deck.slides[2])):
            a, b = editor_slide.shapes.title, course_slide.shapes.title
            self.assertEqual((a.left, a.top, a.width, a.height), (b.left, b.top, b.width, b.height))
            self.assertEqual(a.text_frame.paragraphs[0].alignment, PP_ALIGN.LEFT)
            self.assertEqual(b.text_frame.paragraphs[0].alignment, PP_ALIGN.LEFT)
            self.assertEqual(editor_slide.background.fill.fore_color.rgb, course_slide.background.fill.fore_color.rgb)

    def test_pptx_contains_current_editable_text_in_order(self):
        slides = [
            {"title": "Рёбра и вершины", "body": "A < B\nДоказательство & пример"},
            {"title": "", "body": "Только текст"},
            {"title": "Вывод", "body": ""},
        ]
        content = build_edited_presentation({"theme": "meadow", "slides": slides})
        deck = Presentation(BytesIO(content))
        self.assertEqual(deck.core_properties.title, slides[0]["title"])
        self.assertEqual(len(deck.slides), len(slides))
        for slide, expected in zip(deck.slides, slides):
            self.assertEqual(slide.shapes.title.text, expected["title"])
            self.assertEqual(slide.shapes[1].text, expected["body"])
        self.assertEqual(str(deck.slides[0].background.fill.fore_color.rgb), "204C42")
        self.assertEqual(str(deck.slides[1].background.fill.fore_color.rgb), "FFFFFF")

    def test_existing_text_heavy_first_slide_uses_the_available_cover_space(self):
        body = "\n".join(f"Строка текста {number} с примером для студентов." for number in range(1, 9))
        for title in ("", "План исследования"):
            with self.subTest(title=title):
                content = build_edited_presentation({"theme": "meadow", "slides": [{"title": title, "body": body}]})
                slide = Presentation(BytesIO(content)).slides[0]
                self.assertEqual(slide.shapes[1].text, body)
                self.assertGreaterEqual(slide.shapes[1].height, Inches(4))
                if title:
                    self.assertLessEqual(slide.shapes.title.top + slide.shapes.title.height, slide.shapes[1].top)

    def test_rejects_unexportable_and_empty_slides(self):
        valid = {"title": "Заголовок", "body": ""}
        for payload in (
            None,
            {"theme": "unknown", "slides": [valid]},
            {"theme": "meadow", "slides": []},
            {"theme": "meadow", "slides": [valid] * 257},
            {"theme": "meadow", "slides": [{"title": "", "body": " \n"}]},
            {"theme": "meadow", "slides": [{"title": [], "body": "текст"}]},
            {"theme": "meadow", "slides": [{"title": "текст", "body": "\x03"}]},
        ):
            with self.subTest(payload_type=type(payload).__name__), self.assertRaises(ValueError):
                build_edited_presentation(payload)
