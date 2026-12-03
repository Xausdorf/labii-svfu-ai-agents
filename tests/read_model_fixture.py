"""Transport double for calendar/material integration tests. Reads only the tool observations it receives."""
import json
import re

from teaching_assistant.local_model import LocalModel
from teaching_assistant.schedule_chat import named_groups


def tool_message(name, args):
    return {"role": "assistant", "tool_calls": [{"id": name, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}


class ReadModel(LocalModel):
    def __init__(self):
        super().__init__("read-fixture")

    def complete(self, messages, tools, **options):
        if options.get("json_mode"):
            request = json.loads(messages[-1]["content"])
            sources = request["sources"]
            if fields := request.get("verified_conflicts"):
                explanation = ", ".join(fields) + ": " + " / ".join(s["text"] for s in sources)
                return {"content": json.dumps({"status": "conflict", "answer": explanation,
                                               "source_ids": [s["source_id"] for s in sources]}, ensure_ascii=False)}
            return {"content": json.dumps({"status": "answer" if sources else "missing",
                                           "answer": "\n".join(s["text"] for s in sources) or "Требования не указаны.",
                                           "source_ids": [s["source_id"] for s in sources]}, ensure_ascii=False)}
        if options.get("require_tool"):
            request = json.loads(messages[-1]["content"])
            name = tools[0]["function"]["name"]
            args = {"query": request["topic"]}
            if name == "search_course":
                args["course_id"] = request["course_id"]
            return tool_message(name, args)

        observations = [m for m in messages if m["role"] == "tool"]
        if observations:
            data = json.loads(observations[-1]["content"])
            if isinstance(data, dict):
                return {"content": data["schedule"]}
            if observations[-1]["tool_call_id"] == "get_schedule" and data:
                row = data[0]
                return tool_message("search_course", {"course_id": row["course_id"], "query": row["topic"]})
            return {"content": "\n".join(s["text"] for s in data) or "Сведений нет."}

        request = messages[-1]["content"]
        if len(tools) == 1 and (scope := re.search(r"фильтров: (\{[^\n]*\})", request)):
            return tool_message(tools[0]["function"]["name"], json.loads(scope[1]))
        day = re.search(r"Дата: ([\d-]+)", request)[1]
        groups = named_groups(request)
        return tool_message("get_schedule", {"day": day, **({"group": groups[0]} if groups else {})})
