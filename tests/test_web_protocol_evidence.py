import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from evals import web_protocol
from teaching_assistant.contest_model import ContestModel, TOKEN_ENV


class WebProtocolEvidenceTest(unittest.TestCase):
    def test_completion_reports_only_observed_gateway_metadata(self):
        build_record = getattr(web_protocol, "completion_record", None)
        self.assertTrue(callable(build_record), "completion evidence needs a metadata-only record")
        with patch.dict(os.environ, {TOKEN_ENV: "synthetic-test-secret"}):
            model = ContestModel("GigaChat/requested-model")
            tool = {"id": "call-fixture", "type": "function", "function": {
                "name": "get_schedule", "arguments": '{"private":"tool payload"}'}}
            message = {"role": "assistant", "content": "private completion text", "tool_calls": [tool]}
            response = {"model": "GigaChat/returned-model", "id": "chatcmpl-fixture", "created": 1780000000,
                        "usage": {"total_tokens": 9}, "choices": [{"message": message}]}
            record = build_record(model, response, model._assistant_message(response))
            missing = build_record(model, {"id": "synthetic-test-secret", "model": "private prose"},
                                   {"tool_calls": []})

        self.assertEqual(record, {"provider": "contest", "host": "contest.ctai.dev", "http_status": 200,
                                  "requested_model": "GigaChat/requested-model", "returned_model": "GigaChat/returned-model",
                                  "response_id": "chatcmpl-fixture", "response_created_unix": 1780000000,
                                  "tokens": 9, "tools": ["get_schedule"]})
        self.assertNotIn("returned_model", missing)
        self.assertNotIn("response_id", missing)
        self.assertNotIn("response_created_unix", missing)

    def test_browser_response_is_linked_to_the_server_trace_by_request_reference(self):
        observe_browser = getattr(web_protocol, "observe_browser_response", None)
        self.assertTrue(callable(observe_browser), "browser responses need explicit correlation")
        request = {"request_ref": "fixture-ref", "path": "/api/ask"}
        handler = web_protocol.DemoHandler.__new__(web_protocol.DemoHandler)
        handler.server = SimpleNamespace(tool_events=[])
        active = web_protocol.EVIDENCE_REQUEST.set(request)
        try:
            handler.log_message("request_id=%s trace_id=%s tool=%s status=%s",
                                "request-fixture", "trace-fixture", "get_schedule", "ok")
        finally:
            web_protocol.EVIDENCE_REQUEST.reset(active)
        base = "http://127.0.0.1:8765"
        headers = {"x-eval-request-ref": "fixture-ref", "set-cookie": "private cookie"}
        requests = {"fixture-ref": request}
        observe_browser(SimpleNamespace(url="https://third-party.invalid/api/ask", headers=headers, status=502),
                        base, requests, 9)
        self.assertNotIn("scenario", request)
        observe_browser(SimpleNamespace(url=base + "/api/ask", headers=headers, status=200), base, requests, 3)
        self.assertEqual(request, {"request_ref": "fixture-ref", "path": "/api/ask", "scenario": 3,
                                   "browser_http_status": 200, "request_id": "request-fixture", "trace_id": "trace-fixture"})

    def test_draft_evidence_records_only_facts_from_the_selected_trace_and_assignment(self):
        build_record = getattr(web_protocol, "draft_chain_record", None)
        self.assertTrue(callable(build_record), "draft trace requires a sanitized chain record")
        browser_request = {"request_ref": "fixture-ref", "request_id": "request-fixture", "trace_id": "trace-fixture"}
        lesson = {"lesson_id": "lesson-fixture", "start": "2026-12-02T09:00:00+09:00",
                  "end": "2026-12-02T10:30:00+09:00", "group": "ИС-21"}
        sources = [web_protocol.PRACTICE]
        trace = [{"tool": "get_schedule", "status": "ok", **lesson},
                 {"tool": "search_course", "status": "ok", "source_ids": sources, "course_id": "db"},
                 {"tool": "save_draft", "status": "ok", "source_ids": sources}]
        draft = {"id": "draft-fixture", "lessonId": "lesson-fixture", "sourceIds": sources, "courseId": "db",
                 "group": "ИС-21", "dueAt": None, "publicationId": None, "body": "private draft text",
                 "plan": [{"minutes": 90}], "criteria": [{"max": 6}, {"max": 4}]}
        completions = [{"sequence": 7, "request_ref": "other"}, {"sequence": 8, "request_ref": "fixture-ref"}]
        record = build_record(trace, draft, browser_request, completions)
        self.assertEqual(record, {"scenario": 3, **browser_request, "completion_sequences": [8],
                                  "lesson": lesson, "course_id": "db", "source_ids": sources,
                                  "draft": {"id": "draft-fixture", "duration_minutes": 90, "criteria_max_points": [6, 4],
                                            "due_at": None, "publication_id": None}})
        with self.assertRaises(AssertionError):
            build_record(trace, {**draft, "lessonId": "unrelated-lesson"}, browser_request, completions)
