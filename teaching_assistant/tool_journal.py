"""Publish tool metadata at execution time and retain the same events for the HTTP response."""

from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4


_record_event = ContextVar("record_tool_event", default=None)


@contextmanager
def journal_tool_calls(log):
    request_id, trace_id = uuid4().hex, uuid4().hex

    def record(event):
        event.setdefault("request_id", request_id)
        event.setdefault("trace_id", trace_id)
        # Tool names and statuses come from the server dispatchers. Arguments and observations stay out of logs.
        log("request_id=%s trace_id=%s tool=%s status=%s",
            event["request_id"], event["trace_id"], event["tool"], event["status"])

    token = _record_event.set(record)
    try:
        yield
    finally:
        _record_event.reset(token)


class ToolTrace(list):
    def append(self, event):
        if record := _record_event.get():
            record(event)
        super().append(event)
