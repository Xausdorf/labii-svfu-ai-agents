import json
import os
import sys
import unittest
from unittest.mock import Mock, call, patch

from teaching_assistant import web
from teaching_assistant.contest_model import (
    DEFAULT_CHAT_MODEL, MODEL_ID, TOKEN_ENV, WORKSTATION_MODEL, AccountModels, ContestHTTPError, ContestModel, ContestUnavailable,
)
from teaching_assistant.local_model import LocalModel, LocalModelError


class ContestModelTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {TOKEN_ENV: "test-placeholder"}))
        self.connection = self.enterContext(patch("teaching_assistant.contest_model.HTTPSConnection"))
        self.response = self.connection.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = json.dumps({
            "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3},
        }).encode()

    def test_gateway_body_tools_authorization_and_usage(self):
        self.enterContext(patch("teaching_assistant.contest_model.monotonic", return_value=0))
        report = Mock()
        model = ContestModel(MODEL_ID, on_completion=report)
        messages = [{"role": "user", "content": "тест"}]
        tools = [{"type": "function", "function": {"name": "read_slides"}}]
        message = model.complete(messages, tools, max_tokens=25, require_tool=True, timeout=3)
        self.connection.assert_called_once_with("contest.ctai.dev", timeout=3)
        method, path, body, headers = self.connection.return_value.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer test-placeholder")
        self.assertEqual(json.loads(body), {"model": MODEL_ID, "messages": messages, "tools": tools,
                                           "tool_choice": "required", "max_tokens": 25, "temperature": 0})
        self.assertEqual(message["content"], "ok")
        report.assert_called_with("ok", {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5})

    def test_new_web_request_gets_fresh_deadline_and_eval_keeps_its_budget(self):
        clock = self.enterContext(patch("teaching_assistant.contest_model.monotonic", return_value=0))
        directory = AccountModels()
        expired = directory.select(DEFAULT_CHAT_MODEL)
        clock.return_value = 200
        with self.assertRaises(TimeoutError):
            expired.complete([], [])
        self.connection.assert_not_called()
        current = directory.select(DEFAULT_CHAT_MODEL)
        current.complete([], [])
        payload = json.loads(self.connection.return_value.request.call_args.args[2])
        self.assertEqual(payload["max_tokens"], 3072)
        clock.return_value = 375
        current.complete([], [], timeout=180)
        self.connection.assert_called_with("contest.ctai.dev", timeout=5)

    def test_error_does_not_expose_upstream_body(self):
        self.response.status = 429
        self.response.read.return_value = b"private upstream detail"
        report = Mock()
        with (self.assertRaises(ContestHTTPError) as caught,
              self.assertLogs("teaching_assistant.contest_model", level="WARNING") as logs):
            ContestModel(DEFAULT_CHAT_MODEL, on_completion=report).complete(
                [{"role": "user", "content": "private request text"}], [])
        self.assertEqual([r.getMessage() for r in logs.records],
                         [f"Contest API returned HTTP 429 for model {DEFAULT_CHAT_MODEL}"])
        self.assertEqual(str(caught.exception), "http_429")
        report.assert_called_with("http_429", {})
        self.connection.return_value.close.assert_called_once()

    def test_gateway_retry_replays_only_the_completion_and_counts_both_http_attempts(self):
        messages = [{"role": "user", "content": "тест"}]
        tools = [{"type": "function", "function": {"name": "search_course"}}]
        usage = {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}
        for status in (502, 503, 504):
            with self.subTest(status=status), self.assertLogs("teaching_assistant.contest_model"):
                first, second = Mock(), Mock()
                first.getresponse.return_value.status = status
                second.getresponse.return_value = self.response
                self.connection.side_effect = [first, second]
                report = Mock()
                model = ContestModel(MODEL_ID, on_completion=report)
                reply = model.complete(messages, tools, max_tokens=25, require_tool=True)
                self.assertEqual(reply["content"], "ok")
                first.request.assert_called_once()
                second.request.assert_called_once_with(*first.request.call_args.args)
                self.assertEqual(first.request.call_args.args[:2], ("POST", "/v1/chat/completions"))
                for connection in (first, second):
                    connection.close.assert_called_once()
                self.assertEqual(report.call_args_list, [
                    call("in_flight", {}), call(f"http_{status}", {}), call("in_flight", {}), call("ok", usage),
                ])

    def test_retry_limit_returns_last_gateway_status(self):
        first, second = Mock(), Mock()
        first.getresponse.return_value.status = 502
        second.getresponse.return_value.status = 504
        self.connection.side_effect = [first, second]
        report = Mock()
        with self.assertRaises(ContestHTTPError) as caught, self.assertLogs("teaching_assistant.contest_model"):
            ContestModel(MODEL_ID, on_completion=report).complete([], [])
        self.assertEqual(caught.exception.status, 504)
        self.assertEqual(self.connection.call_count, 2)
        self.assertEqual(report.call_args_list, [
            call("in_flight", {}), call("http_502", {}), call("in_flight", {}), call("http_504", {}),
        ])

    def test_other_statuses_and_uncertain_transport_failures_are_not_retried(self):
        for status in (400, 401, 403, 429, 500):
            with self.subTest(status=status), self.assertLogs("teaching_assistant.contest_model"):
                self.connection.reset_mock()
                self.response.status = status
                with self.assertRaises(ContestHTTPError) as caught:
                    ContestModel(MODEL_ID).complete([], [])
                self.assertEqual(caught.exception.status, status)
                self.connection.assert_called_once()
        for failure, expected, label in ((TimeoutError(), TimeoutError, "timeout"),
                                         (ConnectionResetError(), LocalModelError, "transport_error")):
            with self.subTest(failure=failure):
                self.connection.reset_mock()
                self.connection.return_value.getresponse.side_effect = failure
                report = Mock()
                with self.assertRaises(expected):
                    ContestModel(MODEL_ID, on_completion=report).complete([], [])
                self.connection.assert_called_once()
                self.assertEqual(report.call_args_list, [call("in_flight", {}), call(label, {})])

    def test_gateway_retry_spends_only_the_remaining_request_or_workflow_budget(self):
        clock = self.enterContext(patch("teaching_assistant.contest_model.monotonic"))
        for workflow_budget, call_budget, spent, timeouts in (
            (100, 5, 3, [5, 2]), (5, 100, 4, [5, 1]), (5, 100, 4.5, [5]), (100, 5, 5, [5]),
        ):
            with self.subTest(workflow=workflow_budget, call=call_budget, spent=spent), self.assertLogs("teaching_assistant.contest_model"):
                clock.return_value = 10
                first, second = Mock(), Mock()
                first.getresponse.return_value.status = 503
                first.getresponse.return_value.read.side_effect = lambda: setattr(clock, "return_value", 10 + spent)
                second.getresponse.return_value = self.response
                self.connection.reset_mock()
                self.connection.side_effect = [first, second]
                model = ContestModel(MODEL_ID, timeout=workflow_budget)
                if len(timeouts) == 1:
                    with self.assertRaises(ContestHTTPError) as caught:
                        model.complete([], [], timeout=call_budget)
                    self.assertEqual(caught.exception.status, 503)
                else:
                    self.assertEqual(model.complete([], [], timeout=call_budget)["content"], "ok")
                self.assertEqual([args.kwargs["timeout"] for args in self.connection.call_args_list], timeouts)

    def test_public_startup_ignores_old_service_local_flags(self):
        args = ["web", "--public-origin", "https://teacher.example", "--local-model", "gigachat-teacher",
                "--local-base-url", "http://127.0.0.1:1234/v1"]
        with (patch.object(sys, "argv", args), patch.object(web, "ThreadingHTTPServer"),
              patch.object(web.Handler, "public_origin"), patch.object(web.Handler, "models"),
              patch.object(web.Handler, "clock_mode"), patch.dict(os.environ, clear=True), patch("builtins.print")):
            web.main()
            self.assertIsInstance(web.Handler.models, AccountModels)
            self.assertEqual(web.Handler.models.default_id, DEFAULT_CHAT_MODEL)
            self.assertEqual(web.Handler.clock_mode, "live")
        self.connection.assert_not_called()

    def test_explicit_mixed_startup_preserves_https_and_routes_identical_runtime_ids(self):
        config = {"TA_INFERENCE_MODE": "mixed", "TA_LOCAL_MODEL": DEFAULT_CHAT_MODEL,
                  "TA_LOCAL_MODEL_LABEL": "GigaChat 4 · 37B · на ПК", "TA_LOCAL_BASE_URL": "http://127.0.0.1:2345/v1",
                  TOKEN_ENV: "test-placeholder"}
        with (patch.dict(os.environ, config, clear=True), patch.object(sys, "argv", ["web", "--public-origin", "https://teacher.example"]),
              patch.object(web, "ThreadingHTTPServer"), patch.object(web.Handler, "public_origin"),
              patch.object(web.Handler, "models"), patch.object(web.Handler, "clock_mode"), patch("builtins.print")):
            web.main()
            self.assertTrue(web.Handler.public_origin)
            models = web.Handler.models
            self.assertEqual(models.mode, "mixed")
            directory = models.options("mixed")
            self.assertEqual(directory["defaultId"], DEFAULT_CHAT_MODEL)
            self.assertEqual(directory["models"][-1], {"id": WORKSTATION_MODEL, "label": config["TA_LOCAL_MODEL_LABEL"]})
            self.assertTrue(all("конкурсный API" in entry["label"] for entry in directory["models"][:-1]))
            local = models.select(WORKSTATION_MODEL)
            self.assertIs(type(local), LocalModel)
            self.assertEqual((local.identifier, local.port), (DEFAULT_CHAT_MODEL, 2345))
            self.assertIsInstance(models.select(models.user_choice(None)), ContestModel)

    def test_incomplete_or_external_local_configuration_cannot_start(self):
        for config in ({"TA_INFERENCE_MODE": "typo"}, {"TA_INFERENCE_MODE": "mixed"},
                       {"TA_LOCAL_MODEL": "pc"}, {"TA_INFERENCE_MODE": "local", "TA_LOCAL_MODEL": "pc",
                                                  "TA_LOCAL_BASE_URL": "http://example.test/v1"}):
            with self.subTest(config=config), patch.dict(os.environ, config, clear=True), self.assertRaises(ValueError):
                AccountModels.configured()
        with self.assertRaises(ContestUnavailable):
            AccountModels().user_choice(WORKSTATION_MODEL)

    def test_existing_workstation_chat_keeps_its_original_provider(self):
        models = AccountModels("old-local-id", hosted_mode="mixed")
        self.assertEqual(models.user_choice("old-local-id"), WORKSTATION_MODEL)
        option = next(row for row in models.options("mixed")["models"] if row["id"] == WORKSTATION_MODEL)
        self.assertIn("old-local-id", option["aliases"])

    def test_localhost_without_key_uses_account_policy_and_local_override_is_explicit(self):
        for args, mode in [([], "contest"), (["--local-model", "gigachat-teacher"], "local")]:
            with (patch.object(sys, "argv", ["web", *args]), patch.object(web, "ThreadingHTTPServer"),
                  patch.object(web.Handler, "public_origin"), patch.object(web.Handler, "models"),
                  patch.object(web.Handler, "clock_mode"), patch.dict(os.environ, clear=True), patch("builtins.print")):
                web.main()
                models = web.Handler.models
                self.assertIsInstance(models, AccountModels)
                self.assertEqual(models.mode, mode)
                handler = object.__new__(web.Handler)
                handler.headers = {}
                handler.catalog = Mock()
                profile = handler.catalog.return_value.request_profile
                profile.return_value = {"guest": False, "demo": True}
                data = {"model": "forged"}
                handler.assign_model(data)
                self.assertEqual(data["model"], models.default_id)
                if mode == "local":
                    self.assertIs(models.select(data["model"]), models.local)
                profile.return_value = {"guest": False, "demo": False}
                handler.assign_model(data)
                self.assertEqual(data["model"], models.default_id)
                if mode == "local":
                    self.assertIsInstance(models.select(data["model"]), LocalModel)
