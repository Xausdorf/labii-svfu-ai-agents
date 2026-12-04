"""Translate explicit schedule questions into calls grounded in the selected Yakutsk date."""

import re
from datetime import date, datetime, time, timedelta

from .calendar_dates import CLOCK_ZONE, RELATIVE, CalendarDateQuestion, WEEKDAY, calendar_date, clock_zone
from .calendar_dates import schedule_date_range
from .courses import YAKUTSK, CourseCatalog, name_words, reference_time, schedule_end
from .harness import Call


ROLLING_WEEK = re.compile(r"\b(?:(?:на|в)\s+(?:(?:ближайш|следующ)\w*\s+)?"
                          r"|за\s+ближайш\w*\s+)(?:семь|7)\s+дней\b")
GROUP_CODE = re.compile(r"\b(?:[а-яёa-z]+-)+\d+\b", re.I)
GROUP_LIST = re.compile(
    rf"{GROUP_CODE.pattern}(?:\s*(?:,\s*(?:(?:и|а также)\s+)?|(?:и|а также)\s+){GROUP_CODE.pattern})*",
    re.I,
)
NEAREST = re.compile(r"(?:ближайш|следующ)\w*\s+(?:у меня\s+)?(?:пар|заняти|лекци)|"
                     r"(?:пара|занятие|лекция)\s+(?:будет\s+)?(?:ближайш|следующ)|\bдальше\b")
LESSON_REFERENCE = re.compile(
    r"\b(?:(?:к|по|для|из|на основе)\s+(?:ней|не[её]|нему|него)\b|"
    r"(?:эт\w*|тому|той|сохран[её]нн\w*|составленн\w*)\s+(?:же\s+)?(?:пар|практик|план|заняти|задани|урок)\w*)",
    re.I,
)
CUTOFF = re.compile(
    r"\b(?P<bound>после|позже|начиная\s+с|не\s+(?:раньше|ранее)|с)\s+(?P<hour>\d+)"
    rf"(?::(?P<minute>\d+)|\s+час(?:а|ов)?\b|(?=\s+{CLOCK_ZONE}\b|\s+{RELATIVE.pattern}"
    rf"|\s+(?:в\s+)?{WEEKDAY.pattern}|,?\s+(?:для|по|у|групп[ыае]|или|либо|утра|дня|вечера|ночи)\b|\s*[?!.,]?\s*$))"
    r"(?:\s+(?P<daypart>утра|дня|вечера|ночи)\b)?"
    rf"(?:\s*(?P<zone>{CLOCK_ZONE}))?\b"
)
FOLLOWUP_WORDS = re.compile(r"[\s?!.]*(?:(?:а|если|тогда)\b[\s?!.]*)*")
BARE_CLOCK = re.compile(rf"\s*(\d{{1,2}}:\d{{2}}(?:\s*{CLOCK_ZONE})?)\s*[?!.]*\s*")


def cutoff_followup(words, history):
    """Keep the original lookup and replace its clock in adjacent time-only refinements."""
    if len(history) < 2 or history[-1]["role"] != "assistant" or history[-2]["role"] != "user":
        return words
    bare = BARE_CLOCK.fullmatch(words)
    candidate = "после " + bare[1] if bare else words
    clock = CUTOFF.search(candidate)
    if not clock or not FOLLOWUP_WORDS.fullmatch(candidate[:clock.start()] + candidate[clock.end():]):
        return words
    original = cutoff_followup(history[-2]["content"].casefold(), history[:-2])
    if not NEAREST.search(original):
        return words
    previous = list(CUTOFF.finditer(original))
    current = previous[0]["bound"] + " " + bare[1] if bare and previous else clock[0]
    zones = {match["zone"] for match in previous if match["zone"]}
    if not clock["zone"] and len(zones) > 1:
        raise CalendarDateQuestion("Уточните часовой пояс вместе со временем занятия.")
    if not clock["zone"] and zones:
        current += " " + zones.pop()
    return CUTOFF.sub("", original) + " " + current


def requested_cutoff(words, courses):
    clocks = list(CUTOFF.finditer(words))
    if not clocks:
        return None
    clock = clocks[0]
    remaining = words[clock.end():]
    if len(clocks) > 1 or re.match(r"[\s,]*(?:или|либо)\s+(?:в\s+)?\d+\b", remaining):
        raise CalendarDateQuestion("Уточните одно время, после которого искать занятие.")
    zone = clock["zone"] or ""
    qualifier = re.match(r"\s+по\s+(.+?)(?=\s+по\s+|[.!?,;]|$)", remaining)
    if re.match(r"\s*[:+-]\d", remaining) or (not zone and qualifier and not course_filter(qualifier[1], courses)):
        raise CalendarDateQuestion("Уточните время и часовой пояс, например «после 10:45 по Якутску» или «после 04:45 по Москве».")
    try:
        minute = clock["minute"] or "00"
        if len(minute) != 2:
            raise ValueError
        hour = int(clock["hour"])
        part = clock["daypart"]
        if part in ("дня", "вечера") and 1 <= hour < 12:
            hour += 12
        elif part == "ночи" and hour == 12:
            hour = 0
        elif (part in ("утра", "ночи") and hour >= 12) or (part == "вечера" and hour == 12):
            raise ValueError
        local_time = time(hour, int(minute), tzinfo=clock_zone(zone))
    except ValueError:
        raise CalendarDateQuestion("Уточните время занятия в формате ЧЧ:ММ, от 00:00 до 23:59.") from None
    # get_next_lesson includes a class starting exactly at 'after'.
    return local_time, timedelta(microseconds=int(clock["bound"] in ("после", "позже")))


def named_groups(text: str) -> tuple[str, ...]:
    match = GROUP_LIST.search(text.replace("‑", "-").replace("–", "-"))
    return tuple(dict.fromkeys(code.upper() for code in GROUP_CODE.findall(match[0]))) if match else ()


def visible_group_codes(text: str, catalog: CourseCatalog) -> tuple[str, ...]:
    candidates = GROUP_CODE.findall(text.replace("‑", "-").replace("–", "-"))
    if not candidates:
        return ()
    groups = {course["group"].upper() for course in catalog.list_courses() if course.get("group")}
    return tuple(dict.fromkeys(code.upper() for code in candidates if code.upper() in groups))


_ADJECTIVE_END = re.compile(r"(?<=[а-яё]{3})(?:ая|яя|ую|юю|ый|ий|ой|ей|ое|ее|ого|его|ому|ему|ые|ие|ыми|ими|ых|их)\b")


def _course_words(text):
    return name_words(_ADJECTIVE_END.sub("", text.casefold()))


def named_course_ids(question, courses):
    words = _course_words(question)
    matches = []
    ids = {course["id"]: course["name"] for course in courses}
    for identifier, label in ids.items():
        name = _course_words(label)
        if not name:
            continue
        for i in range(len(words) - len(name) + 1):
            if words[i:i + len(name)] == name:
                matches.append((i, i + len(name), identifier))
    # A full course name takes precedence over a shorter name contained at the same position.
    found = {key for start, end, key in matches if not any(
        a <= start and end <= b and b - a > end - start for a, b, _ in matches)}
    if not found:
        found = {key for key in ids if re.search(rf"(?<!\w){re.escape(key.casefold())}(?!\w)", question)}
    return found


def _unknown_course(question):
    # Явный, но неизвестный курс должен дать пустую выборку, в том числе после «по физике».
    requested = re.search(r"\b(?:курсу|курса|дисциплине|предмету)\s+[«\"]?([\w-]+)", question)
    if requested:
        return requested[1] if requested[1] not in {"на", "в", "за", "по", "до", "и", "для", "сегодня", "завтра"} else None
    requested = re.search(r"\b(?:расписание|пары|пара|занятия|занятие|неделю|дней|завтра|сегодня)\s+по\s+[«\"]?([\w-]+)", question)
    if requested and not requested[1].startswith(("расписани", "групп", "дням", "времени", "курс", "предмет", "дисциплин")):
        return requested[1]
    return None


def course_filter(question: str, courses) -> str | None:
    found = named_course_ids(question, courses)
    if len(found) == 1:
        return next(iter(found))
    return None if found else _unknown_course(question)


class CourseScopeError(ValueError):
    pass


def subject_scope(catalog, subject_id):
    if subject_id is None:
        return None
    course_id = catalog.subject_course(subject_id)
    if not course_id:
        raise CourseScopeError("Этот предмет недоступен. Выберите актуальный предмет в боковой панели.")
    return course_id


def canonical_choice(catalog, course_id):
    if isinstance(course_id, str) and course_id.startswith("personal:"):
        resolve = getattr(catalog, "canonical_course", None)
        if resolve is not None:
            return resolve(course_id) or course_id
    return course_id


def check_course_scope(active_course, named_courses, *selected_courses):
    if active_course and ((named_courses and active_course not in named_courses)
                          or any(course != active_course for course in selected_courses if course is not None)):
        raise CourseScopeError("Запрос относится к другому курсу. Выберите нужный предмет или откройте общий чат.")


def referenced_lesson(catalog, reference):
    message = "Выбранное занятие недоступно. Уточните занятие в расписании."
    if not isinstance(reference, dict) or not all(isinstance(reference.get(key), str) for key in ("day", "id")):
        raise CourseScopeError(message)
    try:
        day = date.fromisoformat(reference["day"])
    except ValueError:
        raise CourseScopeError(message) from None
    lesson = next((row for row in catalog.get_schedule(day=day.isoformat()) if row.get("id") == reference["id"]), None)
    if not lesson:
        raise CourseScopeError(message)
    return lesson


class ScheduleChoiceRequired(ValueError):
    def __init__(self, options, question="Для какого курса показать расписание?"):
        self.options = options
        super().__init__(question + "\n\n" + "\n".join("- " + o["label"] for o in options))


def course_options(courses, ids):
    options = []
    for identifier in sorted(ids):
        rows = [c for c in courses if c["id"] == identifier]
        groups = sorted({c["group"] for c in rows if c.get("group")})
        name = rows[0]["name"]
        options.append({"courseId": identifier, "label": " · ".join([name, *groups]), "aliases": [name, *groups]})
    return unique_option_labels(options, "courseId")


def unique_option_labels(options, id_key):
    labels = [o["label"] for o in options]
    for option in options:
        if labels.count(option["label"]) > 1:
            option["label"] += " · " + option[id_key]
    return options


def lesson_options(lessons):
    options = []
    for lesson in lessons:
        if not lesson.get("id"):
            continue
        aliases = [lesson[key] for key in ("course", "group", "topic", "kind", "room") if lesson.get(key)]
        label = " · ".join(value for value in (lesson["course"], lesson.get("group"), lesson.get("topic"), lesson.get("kind"),
                           ("ауд. " + lesson["room"]) if lesson.get("room") else "") if value)
        options.append({"lessonId": lesson["id"], "courseId": lesson["course_id"], "label": label, "aliases": aliases})
    return unique_option_labels(options, "lessonId")


def schedule_call(
    question: str, day: date, group: str | None, catalog: CourseCatalog, *, now: datetime | None = None, history=(),
    choice=None, active_course=None,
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
    window, period_words = schedule_date_range(period_words, day)
    course_words = period_words if window else words
    courses = catalog.list_courses()
    matches = named_course_ids(course_words, courses)
    unknown = _unknown_course(course_words) if not matches else None
    selected = choice and choice["courseId"]
    check_course_scope(active_course, matches or ({unknown} if unknown else set()), selected)
    if active_course:
        matches = {active_course}
    if len(matches) > 1 and group:
        compatible = {c["id"] for c in courses if c["id"] in matches and (c.get("group") or "").casefold() == group.casefold()}
        if compatible:
            matches = compatible
    if len(matches) > 1 and selected not in matches:
        raise ScheduleChoiceRequired(course_options(courses, matches))
    if selected and (matches and selected not in matches or not matches and not choice.get("lessonId")):
        raise ValueError("Этот вариант не относится к запросу. Повторите поиск расписания.")
    course_id = (selected or next(iter(matches))) if matches else unknown
    if course_id:
        filters["course_id"] = course_id
    try:
        cutoff = requested_cutoff(period_words if window else words, courses) if nearest else None
        period = ROLLING_WEEK.sub("", CUTOFF.sub("", period_words) if cutoff else period_words)
        anchor_day = day
        if cutoff and RELATIVE.search(period):
            anchor_day = reference_time(day, now).astimezone(cutoff[0].tzinfo).date()
        requested_day = calendar_date(period, anchor_day, allow_day_of_month=True)
        if window and requested_day:
            raise CalendarDateQuestion("Уточните один период расписания, указав начальную и конечную даты.")
        day = window[0] if window else requested_day or day
        if not window and ROLLING_WEEK.search(words):
            window = (day, schedule_end(day, 7))
            if re.search(r"\b(?:пары|занятия|лекции)\b", words):
                nearest = False
        if not window and "недел" in words and not WEEKDAY.search(words):
            day -= timedelta(days=day.weekday())
            if re.search(r"следующ\w*\s+недел", words):
                day += timedelta(days=7)
            if re.search(r"прошл\w*\s+недел", words):
                day -= timedelta(days=7)
            window = (day, schedule_end(day, 7))
        if nearest:
            after = reference_time(day, now)
            # An explicitly requested day or interval ends the search. A dated cutoff alone
            # ("после 17:00 2 декабря") is a starting instant and may lead to the next day.
            if window or (requested_day and (not cutoff or RELATIVE.search(period))):
                zone = cutoff[0].tzinfo if cutoff else YAKUTSK
                last = window[1] if window else day
                filters["until"] = datetime.combine(last, time.max, tzinfo=zone).isoformat()
                after = datetime.combine(day, time.min, tzinfo=zone)
                if now and day <= now.astimezone(zone).date() <= last:
                    after = max(after, now)
            if cutoff:
                local_time, adjustment = cutoff
                after = datetime.combine(day, local_time).astimezone(YAKUTSK) + adjustment
            return Call("get_next_lesson", {"after": after.isoformat(), **filters})
        if window:
            return Call("get_schedule", {"day": day.isoformat(), "days": (window[1] - day).days + 1, **filters})
    except OverflowError:
        raise ValueError("Период выходит за пределы календаря.") from None
    return Call("get_schedule", {"day": day.isoformat(), **filters})


def describe_schedule(call: Call, lessons: list[dict]) -> tuple[str, list[str]]:
    nearest = call.name == "get_next_lesson"
    days = call.arguments.get("days", 1)
    if nearest:
        after = datetime.fromisoformat(call.arguments["after"])
        heading = f"Ближайшее занятие с {after:%d.%m.%Y %H:%M}"
        if until := call.arguments.get("until"):
            end = datetime.fromisoformat(until).astimezone(YAKUTSK)
            heading += f" по {end:%d.%m.%Y %H:%M}"
    else:
        day = date.fromisoformat(call.arguments["day"])
        period = f"{day:%d.%m.%Y}"
        if days > 1:
            period += f" — {schedule_end(day, days):%d.%m.%Y}"
        heading = f"Расписание на {period}"
    if not lessons:
        return f"{heading} (Якутск). Занятий в расписании нет.", []
    rows = []
    for lesson in lessons:
        start, end = (datetime.fromisoformat(lesson[key]) for key in ("start", "end"))
        crosses_midnight = end.date() != start.date()
        start_label = start.strftime("%d.%m.%Y %H:%M" if days > 1 or nearest or crosses_midnight else "%H:%M")
        end_label = end.strftime("%d.%m.%Y %H:%M" if crosses_midnight else "%H:%M")
        subject = ", ".join(filter(None, (lesson["course"], lesson.get("group"))))
        row = f"{start_label}–{end_label} · {subject}"
        room = f"аудитория {lesson['room']}" if lesson.get("room") else ""
        details = " · ".join(filter(None, (lesson.get("topic"), lesson.get("kind"), room)))
        rows.append(f"{row}\n{details}" if details else row)
    if nearest and len(lessons) > 1 and not call.arguments.get("groups"):
        groups = list(dict.fromkeys(lesson["group"] for lesson in lessons if lesson.get("group")))
        clarify = "Для какой группы показать занятие?" if len(groups) > 1 else "Какое из этих занятий вас интересует?"
        details = "\n\n".join(rows)
        return f"В одно время начинаются несколько занятий (Якутск).\n\n{details}\n\n{clarify}", groups if len(groups) > 1 else []
    return f"{heading} (Якутск)\n\n" + "\n\n".join(rows), []
