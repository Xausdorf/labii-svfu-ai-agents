from io import BytesIO
import unittest

from pptx import Presentation

from teaching_assistant.edited_presentation import build_edited_presentation


class EditedPresentationTests(unittest.TestCase):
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
