import json
import unittest
from unittest.mock import patch

from teaching_assistant.local_model import LocalModel, LocalModelError, ModelDirectory
from teaching_assistant.presentations import (
    MAX_BODY, MAX_BRIEF, MAX_SLIDES, MAX_TITLE, PresentationFormatError, generate_presentation,
)


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.models = ModelDirectory(default_id="local-test", discover=False)
        self.slides = [
            {"title": "Закон Ома", "body": "Напряжение, ток и сопротивление"},
            {"title": "Расчёт силы тока", "body": "I = U/R. При 12 В и 6 Ом ток равен 2 А."},
        ]
        self.request = {"brief": "Объясни закон Ома первокурсникам на численном примере.", "model": "local-test"}

    def test_selected_model_receives_brief_and_returns_editable_slides(self):
        message = {"tool_calls": [{"type": "function", "id": "deck", "function": {
            "name": "submit_presentation", "arguments": json.dumps({"slides": self.slides})}}]}
        with patch.object(LocalModel, "complete", autospec=True, return_value=message) as complete:
            deck = generate_presentation(self.request, self.models)
        self.assertEqual(deck, {"title": "Закон Ома", "slides": self.slides})
        complete.assert_called_once()
        model, messages, tools = complete.call_args.args
        self.assertEqual(model.identifier, self.request["model"])
        self.assertEqual(messages[-1], {"role": "user", "content": self.request["brief"]})
        self.assertEqual([tool["function"]["name"] for tool in tools], ["submit_presentation"])

    def test_accepts_valid_json_content_from_model_without_tool_call(self):
        with patch.object(LocalModel, "complete", return_value={"content": json.dumps({"slides": self.slides})}):
            self.assertEqual(generate_presentation(self.request, self.models)["slides"], self.slides)

    def test_offline_mode_only_serves_marked_sql_example(self):
        with patch.object(LocalModel, "complete") as complete:
            example = generate_presentation({"brief": "  Sql   JOIN ", "model": "demo"}, self.models)
            self.assertIn("демонстрационный пример", example["slides"][0]["body"])
            self.assertTrue(all(slide["body"] for slide in example["slides"]))
            with self.assertRaisesRegex(ValueError, "Для своей темы выберите"):
                generate_presentation({**self.request, "model": "demo"}, self.models)
            complete.assert_not_called()

    def test_validates_request_before_generation(self):
        invalid = [None, [], {}, {"brief": "Тема"}, {**self.request, "extra": "n/a"},
                   {**self.request, "model": "other"}, {**self.request, "model": None}]
        invalid.extend({**self.request, "brief": brief} for brief in (True, None, " ", "а" * (MAX_BRIEF + 1), "\ud800"))
        with patch.object(LocalModel, "complete") as complete:
            for request in invalid:
                with self.subTest(request=request), self.assertRaises(ValueError):
                    generate_presentation(request, self.models)
            complete.assert_not_called()

    def test_invalid_model_output_does_not_create_partial_or_demo_deck(self):
        invalid = [{"content": "Обычный текст"}, {"content": "[]"},
                   {"tool_calls": [{"function": {"name": "other", "arguments": "{}"}}]}]
        for slides in ([self.slides[0]], self.slides * (MAX_SLIDES // 2 + 1),
                       [self.slides[0], {"title": "a", "body": " "}],
                       [self.slides[0], {"title": "a" * (MAX_TITLE + 1), "body": "b"}],
                       [self.slides[0], {"title": "a", "body": "b" * (MAX_BODY + 1)}],
                       [self.slides[0], {**self.slides[1], "id": "injected"}]):
            invalid.append({"content": json.dumps({"slides": slides})})
        for message in invalid:
            with (self.subTest(message=message), patch.object(LocalModel, "complete", return_value=message),
                  self.assertRaises(PresentationFormatError)):
                generate_presentation(self.request, self.models)

    def test_offline_selected_model_does_not_fall_back_even_for_sql(self):
        with (patch.object(LocalModel, "complete", side_effect=LocalModelError("offline")) as complete,
              self.assertRaisesRegex(LocalModelError, "offline")):
            generate_presentation({**self.request, "brief": "SQL JOIN"}, self.models)
        complete.assert_called_once()
