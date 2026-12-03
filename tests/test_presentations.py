import json
import os
import unittest
from unittest.mock import patch

from teaching_assistant.contest_model import CHAT_MODELS, DEFAULT_CHAT_MODEL, TOKEN_ENV, AccountModels, ContestHTTPError
from teaching_assistant.local_model import LocalModel, LocalModelError, LocalModelTruncated, ModelDirectory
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
        self.assertTrue(complete.call_args.kwargs["require_tool"])
        self.assertEqual(model.identifier, self.request["model"])
        self.assertEqual(messages[-1], {"role": "user", "content": self.request["brief"]})
        self.assertEqual([tool["function"]["name"] for tool in tools], ["submit_presentation"])

    def test_accepts_valid_json_content_from_model_without_tool_call(self):
        with patch.object(LocalModel, "complete", return_value={"content": json.dumps({"slides": self.slides})}):
            self.assertEqual(generate_presentation(self.request, self.models)["slides"], self.slides)

    def test_contest_drafts_with_the_presentation_tool_subject_and_memories(self):
        tool_call = {"type": "function", "id": "draft", "function": {
            "name": "submit_presentation", "arguments": json.dumps({"slides": self.slides})}}
        notes = [{"text": "Использовать вольты и омы", "subjectId": "physics"}]
        for selected in CHAT_MODELS:
            with (self.subTest(model=selected), patch.dict(os.environ, {TOKEN_ENV: "test-placeholder"}),
                  patch("teaching_assistant.contest_model.HTTPSConnection") as https):
                reply = https.return_value.getresponse.return_value
                reply.status = 200
                reply.read.return_value = json.dumps({"choices": [{"message": {
                    "role": "assistant", "tool_calls": [tool_call]}}]}).encode()
                deck = generate_presentation({"brief": self.request["brief"], "model": selected}, AccountModels(),
                                             subject_name="Физика", memories=notes)
                self.assertEqual(deck["slides"], self.slides)
                https.return_value.request.assert_called_once()
                payload = json.loads(https.return_value.request.call_args.args[2])
                self.assertEqual(payload["model"], selected)
                self.assertEqual(payload["max_tokens"], 3072)
                self.assertEqual([tool["function"]["name"] for tool in payload["tools"]], ["submit_presentation"])
                self.assertEqual(payload["tool_choice"], "required")
                self.assertEqual([msg["role"] for msg in payload["messages"]], ["system", "user"])
                prompt = payload["messages"][1]["content"]
                for expected in [self.request["brief"], "Физика", notes[0]["text"]]:
                    self.assertIn(expected, prompt)

    def test_gateway_retry_exhaustion_does_not_start_a_repair_generation(self):
        with (patch.dict(os.environ, {TOKEN_ENV: "test-placeholder"}),
              patch("teaching_assistant.contest_model.HTTPSConnection") as https):
            https.return_value.getresponse.return_value.status = 502
            with self.assertRaises(ContestHTTPError) as caught, self.assertLogs("teaching_assistant.contest_model"):
                generate_presentation({**self.request, "model": DEFAULT_CHAT_MODEL}, AccountModels())
            self.assertEqual(caught.exception.status, 502)
            attempts = https.return_value.request.call_args_list
            self.assertEqual(len(attempts), 2)
            self.assertEqual(attempts[0], attempts[1])

    def test_lm_studio_fenced_content_receives_the_same_slide_validation(self):
        payload = json.dumps({"slides": self.slides}, ensure_ascii=False, indent=2)
        for opening in ("```json", "```JSON", "```"):
            with (self.subTest(opening=opening), patch.object(LocalModel, "complete", return_value={
                    "content": f"\n{opening}\r\n{payload}\r\n```\n", "tool_calls": [],
            }) as complete):
                self.assertEqual(generate_presentation(self.request, self.models)["slides"], self.slides)
                complete.assert_called_once()

        block = f"```json\n{payload}\n```"
        for malformed in (block + "\n" + block, block + "\nКомментарий", block[:-3],
                          '```json\n{"slides":[{"title":"Один слайд","body":"Нет других"}]}\n```'):
            with (self.subTest(malformed=malformed), patch.object(LocalModel, "complete", return_value={"content": malformed}),
                  self.assertRaises(PresentationFormatError)):
                generate_presentation(self.request, self.models)

    def test_old_demo_selection_uses_the_configured_model_for_every_topic(self):
        for brief in ("SQL JOIN", "Птицы Якутии"):
            with self.subTest(brief=brief), patch.object(LocalModel, "complete", autospec=True,
                    return_value={"content": json.dumps({"slides": self.slides})}) as complete:
                deck = generate_presentation({"brief": brief, "model": "demo"}, self.models)
                complete.assert_called_once()
                self.assertEqual(complete.call_args.args[0].identifier, "local-test")
                self.assertEqual(deck["slides"], self.slides)
        with self.assertRaises(LocalModelError):
            generate_presentation({"brief": "SQL JOIN", "model": "demo"}, ModelDirectory(discover=False))

    def test_unescaped_formula_in_tool_arguments_recovers_using_same_model(self):
        broken = {"tool_calls": [{"function": {"name": "submit_presentation",
                  "arguments": r'{"slides":[{"title":"Ток","body":"I = \frac{U}{R}"},{"title":"Пример","body":"3 А"}]}'}}]}
        text = "СЛАЙД: Закон Ома\r\n\r\nТЕКСТ: I = U / R\r\n\r\nСЛАЙД: Пример\r\nТЕКСТ: 12 В / 4 Ом = 3 А"
        with patch.object(LocalModel, "complete", autospec=True, side_effect=[broken, {"content": text}]) as complete:
            slides = generate_presentation(self.request, self.models)["slides"]
        self.assertEqual([s["body"] for s in slides], ["I = U / R", "12 В / 4 Ом = 3 А"])
        first, retry = complete.call_args_list
        self.assertIs(first.args[0], retry.args[0])
        self.assertEqual(retry.args[1][-1]["content"], self.request["brief"])
        self.assertEqual(retry.args[2], [])

    def test_recovery_cannot_return_an_incomplete_or_oversized_deck(self):
        for text in ("СЛАЙД: Один\nТЕКСТ: Без второго слайда", "СЛАЙД: А\nТЕКСТ: а\nСЛАЙД: Б\nНет маркера",
                     "СЛАЙД: А\nТЕКСТ: а\nСЛАЙД: Б\nТЕКСТ: " + "б" * (MAX_BODY + 1)):
            with (self.subTest(text=text), patch.object(LocalModel, "complete", side_effect=[
                    {"content": "Ошибка"}, {"content": text},
            ]) as complete, self.assertRaises(PresentationFormatError)):
                generate_presentation(self.request, self.models)
            self.assertEqual(complete.call_count, 2)

    def test_truncated_draft_uses_the_plain_slide_retry(self):
        response = {"content": "СЛАЙД: Закон Ома\nТЕКСТ: I = U/R\nСЛАЙД: Пример\nТЕКСТ: 12 В / 6 Ом = 2 А"}
        with patch.object(LocalModel, "complete", side_effect=[LocalModelTruncated("лимит"), response]):
            deck = generate_presentation(self.request, self.models)
        self.assertEqual([slide["body"] for slide in deck["slides"]], ["I = U/R", "12 В / 6 Ом = 2 А"])

    def test_validates_request_before_generation(self):
        invalid = [None, [], {}, {"brief": "Тема"}, {**self.request, "extra": "n/a"},
                   {**self.request, "model": "other"}, {**self.request, "model": []}]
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
