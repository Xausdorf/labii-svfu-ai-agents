"""Translate explicit schedule questions into calls grounded in the selected Yakutsk date."""

import re
from datetime import date, datetime, time, timedelta

from .calendar_dates import CLOCK_ZONE, CalendarDateQuestion, WEEKDAY, calendar_date, clock_zone
from .courses import YAKUTSK, CourseCatalog, name_words, reference_time, schedule_end
from .harness import Call


ROLLING_WEEK = re.compile(r"\b(?:(?:на|в)\s+(?:(?:ближайш|следующ)\w*\s+)?"
                          r"|за\s+ближайш\w*\s+)(?:семь|7)\s+дней\b")
GROUP_CODE = re.compile(r"\b[а-яёa-z]+-\d+\b", re.I)
GROUP_LIST = re.compile(
    rf"{GROUP_CODE.pattern}(?:\s*(?:,\s*(?:(?:и|а также)\s+)?|(?:и|а также)\s+){GROUP_CODE.pattern})*",
    re.I,
)
NEAREST = re.compile(r"(?:ближайш|следующ)\w*\s+(?:у меня\s+)?(?:пар|заняти|лекци)|"
                     r"(?:пара|занятие|лекция)\s+(?:будет\s+)?(?:ближайш|следующ)|\bдальше\b")
CUTOFF = re.compile(
    r"\b(?P<bound>после|позже|начиная\s+с|не\s+(?:раньше|ранее)|с)\s+(?P<hour>\d+)"
    rf"(?::(?P<minute>\d+)|\s+час(?:а|ов)?\b|(?=\s+{CLOCK_ZONE}\b|\s*[?!.,]?\s*$))"
    rf"(?:\s*(?P<zone>{CLOCK_ZONE}))?\b"
)
FOLLOWUP_WORDS = re.compile(r"[\s?!.]*(?:(?:а|если|тогда)\b[\s?!.]*)*")


def cutoff_followup(words, history):
    """Keep the original lookup and replace its clock in adjacent time-only refinements."""
    clock = CUTOFF.search(words)
    if not clock or not FOLLOWUP_WORDS.fullmatch(words[:clock.start()] + words[clock.end():]):
        return words
    current = clock[0]
    zone = clock["zone"]
    for index in range(len(history) - 1, 0, -2):
        answer, request = history[index], history[index - 1]
        if answer["role"] != "assistant" or request["role"] != "user":
            break
        original = request["content"].casefold()
        previous = CUTOFF.search(original)
        if previous:
            if not zone and previous["zone"]:
                zone = previous["zone"]
                current += " " + zone
            original = original[:previous.start()] + original[previous.end():]
        if NEAREST.search(original):
            return f"{original} {current}"
        if not previous or not FOLLOWUP_WORDS.fullmatch(original):
            break
    return words


def next_lesson_start(words, day, now, course_id):
    clocks = list(CUTOFF.finditer(words))
    if not clocks:
        return reference_time(day, now)
    if len(clocks) > 1:
        raise CalendarDateQuestion("Уточните одно время, после которого искать занятие.")
    clock = clocks[0]
    zone = clock["zone"] or ""
    remaining = words[clock.end():]
    if re.match(r"\s*[:+-]\d", remaining) or (not zone and not course_id and re.match(r"\s+по\s+\w+", remaining)):
        raise CalendarDateQuestion("Уточните время и часовой пояс, например «после 10:45 по Якутску» или «после 04:45 по Москве».")
    try:
        minute = clock["minute"] or "00"
        if len(minute) != 2:
            raise ValueError
        local_time = time(int(clock["hour"]), int(minute), tzinfo=clock_zone(zone))
        start = datetime.combine(day, local_time).astimezone(YAKUTSK)
    except ValueError:
        raise CalendarDateQuestion("Уточните время занятия в формате ЧЧ:ММ, от 00:00 до 23:59.") from None
    return start + timedelta(microseconds=1) if clock["bound"] in ("после", "позже") else start


def named_groups(text: str) -> tuple[str, ...]:
    match = GROUP_LIST.search(text.replace("‑", "-").replace("–", "-"))
    return tuple(dict.fromkeys(code.upper() for code in GROUP_CODE.findall(match[0]))) if match else ()


def course_filter(question: str, courses) -> str | None:
    words = name_words(question)
    for course in courses:
        name = name_words(course["name"])
        if any(words[i:i + len(name)] == name for i in range(len(words))):
            return course["id"]
        if re.search(rf"(?<!\w){re.escape(course['id'].casefold())}(?!\w)", question):
            return course["id"]
    # Явный, но неизвестный курс должен дать пустую выборку, в том числе после «по физике».
    requested = re.search(r"\b(?:курсу|курса|дисциплине|предмету)\s+[«\"]?([\w-]+)", question)
    if requested:
        return requested[1]
    requested = re.search(r"\b(?:расписание|пары|пара|занятия|занятие|неделю|дней|завтра|сегодня)\s+по\s+[«\"]?([\w-]+)", question)
    if requested and not requested[1].startswith(("расписани", "групп", "дням", "времени")):
        return requested[1]
    return None


def schedule_call(
    question: str, day: date, group: str | None, catalog: CourseCatalog, *, now: datetime | None = None, history=()
) -> Call | None:
    words = cutoff_followup(question.casefold(), history)
    period_words = words
    requested_groups = named_groups(words)
    if (len(history) >= 2 and history[-1]["role"] == "assistant"
            and history[-1]["content"].startswith(("Уточните дату", "Уточните одну дату"))
            and history[-2]["role"] == "user" and not re.search(r"расписани|пар[аыу]|заняти", words)):
        replacement = calendar_date(words, day, allow_day_of_month=True)
        if replacement:
            day = replacement
            original = history[-2]["content"].casefold()
            for earlier in reversed(history[:-2]):
                if earlier["role"] == "user" and re.search(r"расписани|пар[аыу]|заняти", earlier["content"].casefold()):
                    if not re.search(r"расписани|пар[аыу]|заняти", original):
                        original = earlier["content"].casefold()
                    break
            words, period_words = original, ""
            requested_groups = requested_groups or named_groups(original)
    nearest = bool(NEAREST.search(words))
    if not re.search(r"расписани|что у меня|(?:каки[ех]|какая|какое|когда|есть ли|будут ли|ближайш\w*|следующ\w*)\b.*?\b(?:пар[аыу]?|заняти\w*|лекци\w*)"
                     r"|\b(?:пара|занятие|лекция)\b.*(?:ближайш|следующ)|(?:пары|занятия)\s+(?:на |сегодня|завтра)"
                     r"|^\s*(?:пары|занятия|лекции)\b", words):
        return None
    if len(requested_groups) > 1:
        filters = {"groups": list(requested_groups)}
    else:
        group = group or next(iter(requested_groups), None)
        filters = {"group": group.strip()} if group else {}
    course_id = course_filter(words, catalog.list_courses())
    if course_id:
        filters["course_id"] = course_id
    try:
        day = calendar_date(ROLLING_WEEK.sub("", CUTOFF.sub("", period_words) if nearest else period_words),
                            day, allow_day_of_month=True) or day
        if ROLLING_WEEK.search(words):
            schedule_end(day, 7)
            return Call("get_schedule", {"day": day.isoformat(), "days": 7, **filters})
        if nearest:
            after = next_lesson_start(words, day, now, course_id).isoformat()
            return Call("get_next_lesson", {"after": after, **filters})
        if "недел" in words and not WEEKDAY.search(words):
            day -= timedelta(days=day.weekday())
            if re.search(r"следующ\w*\s+недел", words):
                day += timedelta(days=7)
            if re.search(r"прошл\w*\s+недел", words):
                day -= timedelta(days=7)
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
    if nearest and len(lessons) > 1 and not call.arguments.get("groups"):
        groups = list(dict.fromkeys(lesson["group"] for lesson in lessons))
        clarify = "Для какой группы показать занятие?" if len(groups) > 1 else "Какое из этих занятий вас интересует?"
        details = "\n\n".join(rows)
        return f"В одно время начинаются несколько занятий (Якутск).\n\n{details}\n\n{clarify}", groups if len(groups) > 1 else []
    return f"{heading} (Якутск)\n\n" + "\n\n".join(rows), []
