"""Воспроизводимый прогон одного запроса с заданной последовательностью шагов."""

import argparse
import json
import sys
from functools import partial
from pathlib import Path

from .courses import Catalog, course_tools
from .harness import Call, Observation, ToolSpec, run
from .presentation import presentation_tool
from .presentations import SQL_EXAMPLE


DATA_DIR = Path(__file__).resolve().parents[1] / "demo"
DEMO_DAY = "2026-12-02"


def lesson_slides(catalog, question, day, group, origin, save_file, assignment=None):
    """Run the jury's offline JOIN example against the current account's lesson and handout."""
    response = {"sources": [], "trace": [], "choices": []}

    def save(content, identifiers):
        response["presentation"] = save_file(content, identifiers)

    def step(_, _tools, observations):
        if not observations:
            filters = {"day": day}
            if group:
                filters["group"] = group
            return Call("get_schedule", filters)
        observation = observations[-1]
        if observation.error:
            return "Не удалось подготовить презентацию. Проверьте доступность расписания и материалов курса."
        if observation.call.name == "get_schedule":
            lessons = [row for row in observation.value if "join" in row["topic"].casefold()
                       and (not assignment or row["course_id"] == assignment["courseId"])]
            if len(lessons) > 1:
                response["choices"] = list(dict.fromkeys(row["group"] for row in lessons))
                return "Для какой группы подготовить слайды по JOIN?"
            if not lessons:
                return "На выбранную дату в доступном расписании нет подходящего занятия по JOIN."
            return Call("search_course", {"course_id": lessons[0]["course_id"], "query": lessons[0]["topic"]})
        if observation.call.name == "search_course":
            sources = observation.value
            if assignment:
                sources = [item for item in sources if item["source_id"] in assignment["sourceIds"]]
            if len(sources) != 1:
                return ("Выберите материал при подготовке задания и попросите слайды к этой практике." if sources
                        else "Для этой практики нет доступного материала с заданием.")
            response["sources"] = [{**s, "course_id": observation.call.arguments["course_id"]} for s in sources]
            exercise = assignment["body"] if assignment else sources[0]["text"]
            return Call("export_presentation", {
                "title": f"SQL JOIN · {group}" if group else "SQL JOIN",
                "goals": "Предсказать, какие строки сохранятся при INNER JOIN и LEFT JOIN.\nОбъяснить появление NULL.",
                "explanation": "INNER JOIN оставляет пары строк с совпадающими ключами.\n"
                               "LEFT JOIN также включает строки левой таблицы, которым не нашлось пары.",
                "example": SQL_EXAMPLE[1][1] + "\nLEFT JOIN вернёт три строки, включая (Борис, NULL).",
                "example_code": SQL_EXAMPLE[3][1].split("\n\n")[0],
                "exercise": exercise, "source_ids": [sources[0]["source_id"]],
            })
        return "Презентация по SQL JOIN готова. Файл PPTX можно скачать и редактировать."

    tools = (*course_tools(catalog), presentation_tool(lambda: response["sources"], origin, save))
    response["answer"] = run(question, step, tools, on_trace=response["trace"].append)
    return response


def join_requirements(
    _prompt: str,
    _specs: tuple[ToolSpec, ...],
    history: tuple[Observation, ...],
    *,
    group: str,
) -> Call | str:
    """В демо вопрос и группа заданы заранее, а курс определяется из расписания."""
    if not history:
        return Call("get_schedule", {"day": DEMO_DAY, "group": group})

    last = history[-1]
    if last.error:
        return f"Сбой вызова {last.call.name} ({last.error})."
    if last.call.name == "get_schedule":
        lessons = [lesson for lesson in last.value if "join" in lesson["topic"].casefold()]
        if not lessons:
            return f"В расписании группы {group} на {DEMO_DAY} нет занятия по JOIN."
        if len(lessons) > 1:
            options = ", ".join(f"{row['course']} ({row['start']})" for row in lessons)
            return f"Уточните занятие. Подходящие варианты: {options}."
        return Call("search_course", {"course_id": lessons[0]["course_id"], "query": "JOIN"})

    if not last.value:
        return "Требования к сдаче по JOIN в материалах курса не найдены."
    return "\n\n".join(
        f"{fragment['text']}\nИсточник: {fragment['document']}, "
        f"{fragment['section']} [{fragment['source_id']}]"
        for fragment in last.value
    )


def print_trace(event: dict[str, str]) -> None:
    print(json.dumps(event, ensure_ascii=False), file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", default="ИС-21", help="группа на демостенде")
    parser.add_argument("--trace", action="store_true", help="вывести события в stderr")
    args = parser.parse_args()
    catalog = Catalog(DATA_DIR, {"db", "analytics"})
    question = f"Что сдавать по JOIN для группы {args.group}?"
    print(question)
    answer = run(
        question,
        partial(join_requirements, group=args.group),
        course_tools(catalog),
        on_trace=print_trace if args.trace else None,
    )
    print(answer)


if __name__ == "__main__":
    main()
