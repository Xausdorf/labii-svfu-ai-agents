"""Use the production homework agent with traced fixture reads and SQLite writes."""

import json
from uuid import NAMESPACE_OID, uuid4, uuid5

from teaching_assistant.harness import ToolFailure
from teaching_assistant.homework_agent import draft_reply
from teaching_assistant.homework_store import normalized_content
from teaching_assistant.source_links import render_source_links

from .dry_model import DryModel


class HomeworkCatalog:
    def __init__(self, catalog, invoke):
        self.catalog = catalog
        self.invoke = invoke

    def list_courses(self):
        return self.catalog.list_courses()

    def get_schedule(self, **filters):
        return self._schedule(self.catalog.get_schedule, **filters)

    def schedule_between(self, start, end, **filters):
        return self._schedule(self.catalog.schedule_between, start=start, end=end, **filters)

    def _schedule(self, read, **filters):
        rows = self.invoke("get_schedule", read, **filters)
        # PostgreSQL lessons have an ID. File fixtures need a stable reference for the same contract.
        return [
            {**row, "id": row.get("id") or uuid5(NAMESPACE_OID, json.dumps(row, sort_keys=True)).hex}
            for row in rows
        ]

    def search_course(self, **query):
        return self.invoke("search_course", self.catalog.search_course, **query)


def ask_homework(catalog, question, model, tools, trace):
    request_id, trace_id = uuid4().hex, uuid4().hex

    def invoke(tool, handler, **arguments):
        status = "ok"
        try:
            return handler(**arguments)
        except ToolFailure as error:
            status = error.status
            raise
        except ValueError:
            status = "invalid_arguments"
            raise
        except Exception:
            status = "tool_error"
            raise
        finally:
            trace({"request_id": request_id, "trace_id": trace_id, "actor": "model",
                   "tool": tool, "status": status})

    save_draft = next(tool.handler for tool in tools if tool.spec.name == "save_draft")

    def save(data):
        homework = normalized_content(data)
        saved = invoke(
            "save_draft", save_draft, kind="assignment", course_id=data["courseId"], group=data["group"],
            text=homework["body"], due_at=homework["dueAt"], source_ids=homework["sourceIds"],
            plan=data["plan"], criteria=homework["criteria"],
        )
        return {**data, **homework, "version": saved["version"]}

    # In a dry run, the production homework demo generates the assignment from the same retrieved data.
    # The scripted model serves the chat harness protocol and does not implement homework generation.
    homework_model = None if isinstance(model, DryModel) else model
    result = draft_reply(
        HomeworkCatalog(catalog, invoke), {"question": question}, homework_model,
        catalog.now.date().isoformat(), save,
    )
    if result["sources"]:
        # Assignment detail displays these returned source references outside the chat answer.
        references = "\n\n".join(f"{source['document']}, {source['section']}" for source in result["sources"])
        result["answer"] = render_source_links(result["answer"] + "\n\n" + references, result["sources"])
    return result
