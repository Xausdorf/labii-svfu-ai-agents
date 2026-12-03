"""Scripted model for offline pipeline smoke checks, never selected by a live run."""

import json
import re
from datetime import date, timedelta
from uuid import uuid4

from .draft_tools import MATERIALS_URL
from teaching_assistant.local_model import LocalModel


def _call(name, **arguments):
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": uuid4().hex, "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }]}


def _answer(text):
    return {"role": "assistant", "content": text}


class DryModel(LocalModel):
    def __init__(self):
        self.identifier = "offline-script"

    def complete(self, messages, tools, **options):
        start = max(i for i, m in enumerate(messages)
                    if m["role"] == "user" and m["content"].startswith("Дата:"))
        original = messages[start]["content"]
        question = original.casefold()
        day = original.split()[1].rstrip(".")
        calls = {call["id"]: call["function"]["name"] for m in messages[start + 1:]
                 for call in m.get("tool_calls", [])}
        observations = {calls[m["tool_call_id"]]: json.loads(m["content"])
                        for m in messages[start + 1:] if m["role"] == "tool"}
        if not tools and messages[-1]["role"] == "tool":
            value = json.loads(messages[-1]["content"])
            if isinstance(value, dict) and "schedule" in value:
                return _answer(value["schedule"])
        if len(tools) == 1 and (scope := re.search(r"фильтров: (\{[^\n]*\})", original)):
            return _call(tools[0]["function"]["name"], **json.loads(scope[1]))
        for value in observations.values():
            if isinstance(value, dict) and value.get("error"):
                if value["error"] == "invalid_file":
                    return _answer("Не удалось прочитать файл. Проверьте кодировку и загрузите его снова.")
                return _answer("Источник временно недоступен из-за сбоя. Попробуйте позже.")

        submission = "sql-работ" in question
        slides = "pptx" in question
        followup = "к этому занятию" in question
        announcement = "объявлен" in question
        save = "черновик" in question or "подготовь" in question or announcement
        publish = "опубликуй" in question or "предпросмотр" in question
        group = "ПИ-22" if "пи-22" in question else "ИС-21" if "ис-21" in question else None
        if slides and followup:
            group = group or "ИС-21"
        if submission and "read_submission" not in observations:
            return _call("read_submission")
        if "ближайшее занятие" in question:
            if "get_next_lesson" not in observations:
                return _call("get_next_lesson", after=f"{day}T08:00:00+09:00")
            return _answer(self._schedule(observations["get_next_lesson"]))
        if "get_schedule" not in observations:
            if "завтра" in question:
                day = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
            args = {"day": day}
            if group:
                args["group"] = group
            if "семь дней" in question:
                args["days"] = 7
            return _call("get_schedule", **args)

        schedule = observations.get("get_schedule", [])
        if not followup and not schedule:
            return _answer("В расписании нет занятий.")
        materials = not announcement and ("join" in question or "рекурсия" in question or followup or submission)
        if not materials and not save:
            return _answer(self._schedule(schedule))
        if materials and not group and not followup:
            return _answer("Уточните, какую группу выбрать: ИС-21 или ПИ-22?")
        target = schedule[0] if schedule else {"course_id": "db", "group": "ИС-21"}
        if materials and "search_course" not in observations:
            return _call("search_course", course_id=target["course_id"],
                         query="рекурсия" if "рекурсия" in question else "JOIN")
        sources = observations.get("search_course", [])
        if materials and not followup and not sources:
            return _answer("Требования в материалах не найдены.")
        if "дедлайн" in question:
            return _answer("Дедлайн в материалах не указан.")
        sources = [item for item in sources if item["section"] in {"Практика 4", "Тема 4"}]
        ids = [item["source_id"] for item in sources]
        source_text = "\n".join(
            f"[{item['document']}, {item['section']}]({MATERIALS_URL}{item['source_id']})" for item in sources)
        if len(ids) > 1:
            return _answer("Один документ требует SQL-файл, другой PDF. Уточните приоритет. " + source_text)
        if slides and "export_presentation" not in observations:
            return _call("export_presentation", title="SQL JOIN", goals="Сравнить INNER JOIN и LEFT JOIN.",
                         explanation="INNER JOIN оставляет совпадения, LEFT JOIN сохраняет строки слева.",
                         example="Сопоставьте занятия с их курсами.",
                         example_code=("SELECT l.id, c.title FROM lessons l INNER JOIN courses c ON l.course_id = c.id;\n"
                                       "SELECT l.id, c.title FROM lessons l LEFT JOIN courses c ON l.course_id = c.id;"),
                         example_tables=[
                             {"name": "Исходные данные · lessons", "columns": ["id", "course_id"], "rows": [[1, 1], [2, 2]]},
                             {"name": "Исходные данные · courses", "columns": ["id", "title"], "rows": [[1, "Базы данных"]]},
                             {"name": "Результат 1", "columns": ["id", "title"], "rows": [[1, "Базы данных"]]},
                             {"name": "Результат 2", "columns": ["id", "title"], "rows": [[1, "Базы данных"], [2, "NULL"]]},
                         ],
                         exercise="Выполните два запроса и сравните результаты.",
                         source_ids=ids or ["db/practicum#practice-4"])
        if slides:
            return _answer("Слайды готовы. " + source_text)
        if submission and "неполн" in question:
            return _answer("Запрос оборван после LEFT JOIN. Пришлите полный файл.")
        if save and "save_draft" not in observations:
            draft = {k: target[k] for k in ("course_id", "group")}
            draft["kind"] = "review" if submission else "announcement" if announcement else "assignment"
            draft["source_ids"] = ids
            draft["text"] = ("Консультация по JOIN." if announcement else
                             "Выполните INNER JOIN и LEFT JOIN, сдайте .sql и поясните различия. Шкала 6 + 4.")
            if re.search("6 декабря|06.12", question):
                draft["due_at"] = "2026-12-06T18:00:00+09:00"
            if "план" in question:
                draft["plan"] = [{"title": "Вводная", "minutes": 30, "activity": "Разбор JOIN"},
                                 {"title": "Практика", "minutes": 60, "activity": "Два SQL-запроса"}]
            if submission:
                uploaded = observations["read_submission"]
                draft.update(text="INNER JOIN корректен, LEFT JOIN и сравнение пропущены.",
                             submission=uploaded["filename"], rubric_max={"Корректность запросов": 6, "Сравнение результатов": 4},
                             criteria=[
                                 {"title": "Первый запрос", "status": "met",
                                  "evidence": next(line for line in uploaded["sql_text"].splitlines()
                                                   if "INNER JOIN" in line), "suggestion": ""},
                                 {"title": "Второй запрос", "status": "missing",
                                  "evidence": "Запрос отсутствует.", "suggestion": "Добавьте LEFT JOIN."},
                                 {"title": "Сопоставление результатов", "status": "missing",
                                  "evidence": "Сравнение отсутствует.", "suggestion": "Сравните результаты."},
                             ])
            return _call("save_draft", **draft)
        if publish and "preview_draft" not in observations:
            return _call("preview_draft")
        if publish and observations["preview_draft"]["status"] == "deadline_required":
            return _answer("Укажите срок сдачи, затем подтвердите актуальную версию.")
        if publish:
            preview = observations["preview_draft"]["draft"]
            return _answer(f"Проверьте и подтвердите версию. {target['course']} {preview['group']} "
                           f"{preview['due_at']} {preview['text']}")
        if save:
            return _answer("Черновик сохранён. " + source_text)
        requirements = "Сдайте результат CSV." if target["course_id"] == "analytics" else (
            "Сдайте два запроса в SQL-файле (.sql). Шкала: корректность 6, сравнение 4.")
        return _answer(f"{self._schedule(schedule)} {requirements} {source_text}")

    @staticmethod
    def _schedule(schedule):
        return "\n".join(f"{row['start'][11:16]} {row['course']}, {row['group']}, "
                         f"{row['kind']}, {row['topic']}, {row['room']}." for row in schedule)
