"""Provider test double for the assignment, review and announcement workflows."""

import json
import re

from .dry_model import DryModel, _call


class ClassroomFixtureModel:
    identifier = "classroom-test-fixture"

    def complete(self, messages, tools, **kwargs):
        if tools:
            names = {t["function"]["name"] for t in tools}
            if names == {"search_course"}:
                return _call("search_course", course_id="db", query="JOIN")
            if "save_draft" not in names:
                return DryModel().complete(messages, tools)
            results = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
            if not results:
                schedule = next(tool["function"] for tool in tools if tool["function"]["name"] == "get_schedule")
                question = next(m["content"] for m in reversed(messages) if m["role"] == "user")
                args = {"include_lesson_plan": bool(re.search(r"\bплан\b|подготовь практику", question, re.I))}
                if "use_previous_lesson" in schedule["parameters"]["properties"]:
                    args["use_previous_lesson"] = True
                return _call("get_schedule", **args)
            lesson = results[0]
            if len(results) == 1:
                return _call("search_course", course_id=lesson["course_id"])
            sources = results[1]["sources"]
            exercise = "Запишите решение и объясните его."
            if sources:
                sentences = re.split(r"(?<=[.!?])\s+|\n+", sources[0]["text"])
                exercise = " ".join(line for line in sentences if not re.search(r"\d+\s+балл", line, re.I)) or exercise
            file_format = ", ".join(results[1]["required_formats"]) or "Письменное решение с пояснением"
            draft = dict(lesson_id=lesson["id"], title=lesson["topic"], body=exercise, format=file_format,
                         criteria=[{"title": "Обоснование решения", "max": 4}])
            return _call("save_draft", **draft)
        if not kwargs.get("json_mode"):
            return {"role": "assistant", "content": "Проверьте материал курса."}
        data = json.loads(messages[-1]["content"])
        if "duration_minutes" in data:
            minutes = data["duration_minutes"]
            intro = min(10, minutes // 2)
            plan = [{"title": "Практика", "activity": "Выполнить упражнение и обсудить решение.", "minutes": minutes - intro}]
            if intro:
                plan.insert(0, {"title": "Разбор условия", "activity": "Определить цель работы.", "minutes": intro})
            result = {"plan": plan, "learningOutcomes": [f"Решить упражнение по теме «{data['topic']}» и объяснить результат"]}
        elif "submission" in data:
            received = "\n".join(line.partition("\t")[2] for line in data["submission"]["numbered_text"].splitlines())
            result = {"items": [{"criterion": i, "strengths": [
                {"finding": "В работе корректно записан INNER JOIN.", "quote": received}] if i == 1 else [],
                "shortcomings": "Запрос с LEFT JOIN отсутствует." if i == 1 else "Сравнение результатов отсутствует.",
                "score": criterion["max"] // 2 if i == 1 else 0} for i, criterion in enumerate(data["criteria"], 1)]}
        else:
            result = {"title": "Объявление", "body": data["request"]}
        return {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)}
