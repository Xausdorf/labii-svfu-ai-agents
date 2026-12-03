"""Provider test double for the assignment, review and announcement workflows."""

import json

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
                return _call("get_schedule")
            lesson = results[0]
            if len(results) == 1:
                return _call("search_course", course_id=lesson["course_id"])
            sources = results[1]["sources"]
            exercise = sources[0]["text"] if sources else "Запишите решение и объясните его."
            minutes = lesson["duration_minutes"]
            intro = min(10, minutes // 2)
            plan = [{"title": "Практика", "activity": "Выполнить упражнение и обсудить решение.", "minutes": minutes - intro}]
            if intro:
                plan.insert(0, {"title": "Разбор условия", "activity": "Определить цель работы.", "minutes": intro})
            return _call("save_draft", lesson_id=lesson["id"], title=lesson["topic"], body=exercise, format="",
                         criteria=[], plan=plan,
                         learningOutcomes=[f"Решить упражнение по теме «{lesson['topic']}» и объяснить результат"])
        if not kwargs.get("json_mode"):
            return {"role": "assistant", "content": "Проверьте материал курса."}
        data = json.loads(messages[-1]["content"])
        if "lines" in data:
            comments = ["В строке 1 верный INNER JOIN. Добавьте пропущенный LEFT JOIN.",
                        "Сравнение результатов отсутствует. Объясните различия."]
            result = {"summary": "Проверьте решение.", "items": [
                {"comment": comments[min(i, 1)], "score": None, "lines": [1] if i == 0 else []}
                for i, _ in enumerate(data["criteria"])]}
        else:
            result = {"title": "Объявление", "body": data["request"]}
        return {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)}
