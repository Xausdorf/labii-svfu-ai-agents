"""Воспроизводимый прогон одного запроса с заданной последовательностью шагов."""

import argparse
import json
import sys
from functools import partial
from pathlib import Path

from .catalog_db import PostgresCatalog
from .courses import course_tools
from .db import database_url
from .harness import Call, Observation, ToolSpec, run


DATA_DIR = Path(__file__).resolve().parents[1] / "demo"
DEMO_DAY = "2026-12-02"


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
    catalog = PostgresCatalog(database_url())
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
