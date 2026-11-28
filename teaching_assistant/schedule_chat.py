"""Translate explicit schedule questions into calls grounded in the selected Yakutsk date."""

import re
from datetime import date, datetime, timedelta

from .courses import CourseCatalog, reference_time, schedule_end
from .harness import Call


def _course_filter(question: str, catalog: CourseCatalog) -> str | None:
    def name_words(text: str) -> list[str]:
        return [re.sub(r"(ами|ями|ам|ям|ах|ях|ом|ой|[аеиуыюя])$", "", word)
                for word in re.findall(r"\w+", text.casefold())]

    words = name_words(question)
    for course in catalog.list_courses():
        name = name_words(course["name"])
        if any(words[i:i + len(name)] == name for i in range(len(words))):
            return course["id"]
        if re.search(rf"(?<!\w){re.escape(course['id'].casefold())}(?!\w)", question):
            return course["id"]
    # Явный, но неизвестный курс должен дать пустую выборку, в том числе после «по физике».
    requested = re.search(r"\b(?:курсу|курса|дисциплине|предмету)\s+[«\"]?([\w-]+)", question)
    if requested:
        return requested[1]
    requested = re.search(r"\b(?:расписание|пары|пара|занятия|занятие|неделю|завтра|сегодня)\s+по\s+[«\"]?([\w-]+)", question)
    if requested and not requested[1].startswith(("расписани", "групп", "дням", "времени")):
        return requested[1]
    return None


def schedule_call(
    question: str, day: date, group: str | None, catalog: CourseCatalog, *, now: datetime | None = None
) -> Call | None:
    words = question.casefold()
    nearest = bool(re.search(r"\b(?:ближайш|следующ)\w*\b(?!\s+(?:недел|дн))|\bдальше\b", words))
    if not re.search(r"расписани|что у меня|(?:каки[ех]|какая|какое|когда|есть ли|будут ли|ближайш\w*|следующ\w*)\b.*?\b(?:пар[аыу]?|заняти\w*|лекци\w*)"
                     r"|\b(?:пара|занятие|лекция)\b.*(?:ближайш|следующ)|(?:пары|занятия)\s+(?:на |сегодня|завтра)", words):
        return None
    if "месяц" in words:
        return None
    filters = {"group": group.strip()} if group else {}
    course_id = _course_filter(words, catalog)
    if course_id:
        filters["course_id"] = course_id
    try:
        if "завтра" in words:
            day += timedelta(days=1)
        if nearest:
            after = reference_time(day, now).isoformat()
            return Call("get_next_lesson", {"after": after, **filters})
        if "недел" in words:
            day -= timedelta(days=day.weekday())
            if re.search(r"следующ\w*\s+недел", words):
                day += timedelta(days=7)
            schedule_end(day, 7)
            return Call("get_schedule", {"day": day.isoformat(), "days": 7, **filters})
    except OverflowError:
        raise ValueError("Период выходит за пределы календаря.") from None
    return Call("get_schedule", {"day": day.isoformat(), **filters})


def describe_schedule(call: Call, lessons: list[dict]) -> tuple[str, list[str]]:
    nearest = call.name == "get_next_lesson"
    weekly = call.arguments.get("days") == 7
    if nearest:
        after = datetime.fromisoformat(call.arguments["after"])
        heading = f"Ближайшее занятие с {after:%d.%m.%Y %H:%M}"
    else:
        day = date.fromisoformat(call.arguments["day"])
        period = f"{day:%d.%m.%Y}"
        if weekly:
            period += f" — {schedule_end(day, 7):%d.%m.%Y}"
        heading = f"Расписание на {period}"
    if not lessons:
        return f"{heading} (Якутск). Занятий в расписании нет.", []
    rows = []
    for lesson in lessons:
        start, end = (datetime.fromisoformat(lesson[key]) for key in ("start", "end"))
        crosses_midnight = end.date() != start.date()
        start_label = start.strftime("%d.%m.%Y %H:%M" if weekly or nearest or crosses_midnight else "%H:%M")
        end_label = end.strftime("%d.%m.%Y %H:%M" if crosses_midnight else "%H:%M")
        subject = ", ".join(filter(None, (lesson["course"], lesson["group"])))
        row = f"{start_label}–{end_label} · {subject}"
        room = f"аудитория {lesson['room']}" if lesson["room"] else ""
        details = " · ".join(filter(None, (lesson["topic"], lesson["kind"], room)))
        rows.append(f"{row}\n{details}" if details else row)
    if nearest and len(lessons) > 1:
        groups = list(dict.fromkeys(lesson["group"] for lesson in lessons))
        clarify = "Для какой группы показать занятие?" if len(groups) > 1 else "Какое из этих занятий вас интересует?"
        details = "\n\n".join(rows)
        return f"В одно время начинаются несколько занятий (Якутск).\n\n{details}\n\n{clarify}", groups if len(groups) > 1 else []
    return f"{heading} (Якутск)\n\n" + "\n\n".join(rows), []
