"""Prepare a calendar change for review. Only the confirmation endpoint may write it."""

import json
import re
from datetime import date, datetime, time

from .calendar_dates import CalendarDateQuestion, calendar_date
from .courses import YAKUTSK, reference_time
from .local_model import LocalModelError
from .tool_journal import ToolTrace
from .schedule_chat import CourseScopeError, check_course_scope, course_filter, named_course_ids


_VERBS = {
    "create": r"добав(?:ь(?:те)?|ить)|созда(?:й(?:те)?|ть)|запланир(?:уй(?:те)?|овать)|постав(?:ь(?:те)?|ить)|внес(?:и(?:те)?|ти)|запиш(?:и(?:те)?)",
    "update": r"перене(?:си(?:те)?|сти)|перенес[ие](?:те)?|(?:с|пере)двин(?:ь(?:те)?|уть)|измени(?:те|ть)?|поменя(?:й(?:те)?|ть)|обнови(?:те|ть)?",
    "delete": r"удали(?:те|ть)?|отмени(?:те|ть)?|убер(?:и(?:те)?|ать)|сними(?:те)?",
}
_LESSON = re.compile(r"\b(?:пар[ауыуе]|заняти\w*|лекци\w*|семинар\w*|практик[ауеи]|"
                     r"консультаци\w*|лабораторн\w*|расписани\w*|календар\w*)\b", re.I)
_CLOCK = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
_CODE = re.compile(r"(?<![\w-])[а-яёa-z][\w]*(?:-[\w]+)*-\d[\w-]*(?![\w-])", re.I)
_GROUP = re.compile(r"\bгрупп(?:а|ы|е|у|ой)?\s+([\w-]+)", re.I)
_ROOM = re.compile(r"\b(?:аудитори[июяе]|ауд\.)\s*[:№]?\s*([\w-]+)", re.I)
_QUOTED = re.compile(r'«([^»]+)»|"([^"]+)"|“([^”]+)”')
_TIME_OR_DATE = r"\d|(?:по[сз]ле)?завтра|сегодня|понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье|следующ"
_OPTIONS = ("course", "group", "room", "kind", "topic")
_FIELDS = (*_OPTIONS, "start", "end")


def _operation(text):
    words = text.casefold()
    if not _LESSON.search(words) or re.search(r"\b(?:как|зачем|почему|если|не)\s+(?:(?:мне|можно|нужно|надо)\s+)*"
                                              r"(?:удал|отмен|созда|добав|перен|передвин|сдвин|измен|заплан|уб[еи]р|постав)", words):
        return None
    actions = []
    for action, pattern in _VERBS.items():
        for match in re.finditer(r"\b(?:" + pattern + r")\b", words):
            if re.search(r"\b(?:не|чтобы|как)\s*$", words[:match.start()]):
                continue
            if re.match(r"\s+(?:презентаци|объявлен|письмо|черновик|сообщени|материал|задани)", words[match.end():]):
                continue
            actions.append(action)
    bulk = re.search(r"\b(?:все|всю|еженедельно|кажд[уыо]\w*|оба|обе|несколько)\b|"
                     r"\b(?:два|две|три|[2-9])\s+(?:пары|занятия|лекции)\b", words)
    if len(actions) > 1 or (actions and bulk):
        return "multiple"
    return actions[0] if actions else None


def _reply(answer, *, changes=None, tools=(), clarification=False):
    trace = ToolTrace()
    for name in tools:
        trace.append({"tool": name, "status": "ok"})
    result = {"answer": answer, "sources": [], "choices": [], "trace": trace}
    if changes:
        result["calendarChanges"] = changes
    if clarification:
        result["calendarClarification"] = True
    return result


def _followup(question, history):
    """Recover only the consecutive replies to our own clarification prompts."""
    supplements = []
    for i in range(len(history) - 1, 0, -2):
        prompt, previous = history[i], history[i - 1]
        if (prompt["role"] != "assistant" or previous["role"] != "user"
                or not prompt["content"].startswith("Уточните") or "для изменения календаря" not in prompt["content"]):
            break
        supplements.insert(0, (prompt["content"], question))
        question = previous["content"]
        if _operation(question):
            return question, supplements
    return None, []


def _times(text):
    try:
        return [time(int(hour), int(minute)) for hour, minute in _CLOCK.findall(text)]
    except ValueError:
        raise CalendarDateQuestion("время в формате ЧЧ:ММ") from None


def _group(text, courses):
    explicit = _GROUP.search(text)
    if explicit:
        return explicit[1]
    without_room = _ROOM.sub("", text)
    codes = [m[0] for m in _CODE.finditer(without_room)]
    if len(codes) == 1:
        return codes[0]
    known = {row["group"].casefold(): row["group"] for row in courses if row.get("group")}
    return next((known[code.casefold()] for code in codes if code.casefold() in known), "")


def _course(text, courses):
    quoted = _QUOTED.search(text)
    if quoted and not re.search(r"\bтем[аеуы]\s*:?\s*$", text[:quoted.start()], re.I):
        return next(part.strip() for part in quoted.groups() if part)
    ident = course_filter(text.casefold(), courses)
    for row in courses:
        if row["id"] == ident:
            return row["name"]
    named = re.search(r"\b(?:предмет(?:у)?|дисциплин[аеуы]|по)\s+(.+?)(?=\s+(?:для|с|в|на|у|по|"
                      r"групп\w*|завтра|сегодня|послезавтра|аудитори\w*|\d)|[,;.!?\n]|$)", text, re.I)
    if named and named[1].strip() and not named[1].casefold().startswith("расписани"):
        return named[1].strip()
    return ident or ""


def _details(text, courses):
    kind = re.search(r"\b(лекци[юяи]|семинар|практик[ау]|консультаци[юя])\b", text, re.I)
    room = _ROOM.search(text)
    topic = re.search(r"\bтем[аеуы]\s*[:«\"]\s*([^»\";\n]+)", text, re.I)
    return {"course": _course(text, courses), "group": _group(text, courses),
            "room": room[1] if room else "", "topic": topic[1].strip() if topic else "",
            "kind": kind[1] if kind else ""}


def _model_fields(model, action, question, fixed, proposed, editable):
    """Let the model extract only literal fields; validate all grounded references server-side."""
    name = "propose_calendar_" + action
    if model is None:
        raise LocalModelError("Для подготовки изменения календаря подключите языковую модель.")
    properties = {key: {"type": "string", "enum": [value]} for key, value in fixed.items()}
    for key in editable:
        properties[key] = {"type": "string", "description": "Дословное значение из запроса преподавателя."}
    schema = {"type": "object", "properties": properties, "required": list(fixed), "additionalProperties": False}
    tool = {"type": "function", "function": {"name": name, "description": "Предложить правку для подтверждения преподавателем.",
                                             "parameters": schema}}
    prompt = ("Ты составляешь одно предложение об изменении расписания. Вызови предоставленную функцию. "
              "Скопируй обязательные аргументы из схемы. Сведения о предмете (course), группе (group), "
              "аудитории (room), виде (kind), теме (topic) указывай только дословно из просьбы преподавателя. "
              "Пропусти неизвестные поля. Окончательное подтверждение выполнит преподаватель.")
    message = model.complete([{"role": "system", "content": prompt},
                              {"role": "user", "content": question}], [tool])
    try:
        calls = message["tool_calls"]
        if len(calls) != 1 or calls[0]["function"]["name"] != name:
            raise ValueError
        args = json.loads(calls[0]["function"]["arguments"])
        if not isinstance(args, dict) or set(args) - properties.keys() or any(args.get(k) != v for k, v in fixed.items()):
            raise ValueError
        result = dict(proposed)
        for key in editable:
            if key not in args:
                continue
            value = args[key]
            if not isinstance(value, str) or len(value) > 300 or value.casefold() not in question.casefold():
                raise ValueError
            if value.strip() and not result.get(key):
                result[key] = value.strip()
        return result
    except (KeyError, TypeError, IndexError, ValueError) as exc:
        raise LocalModelError("Модель вернула неподтверждённые параметры правки. Повторите запрос.") from exc


def _split_move(text):
    for pattern in (r"\s+на\s+(?=" + _TIME_OR_DATE + r")",
                    r"\s+(?=(?:в|с)\s+\d{1,2}:\d{2})", r"\s+(?=в\s+аудитори[юи]\s+)"):
        match = re.search(pattern, text, flags=re.I)
        if match:
            return text[:match.start()], text[match.end():]
    return text, ""


def _stamp(day, clock):
    return datetime.combine(day, clock, tzinfo=YAKUTSK)


def _option(row):
    start = datetime.fromisoformat(row["start"]).astimezone(YAKUTSK)
    return " · ".join(filter(None, (start.strftime("%H:%M"), row["course"], row.get("group"), row.get("room"))))


def _matching_lessons(source, source_day, nearest, select_text, group, now, catalog, active_course):
    filters = {}
    courses = catalog.list_courses()
    source_group = _group(source, courses) or group
    if source_group:
        filters["group"] = source_group
    named = named_course_ids(source.casefold(), courses)
    course = "" if named else _course(source, courses)
    check_course_scope(active_course, named or ({course} if course else set()))
    if active_course or len(named) == 1:
        filters["course_id"] = active_course or next(iter(named))
    if nearest:
        rows = catalog.get_next_lesson(after=reference_time(source_day, now).isoformat(), **filters)
    else:
        rows = catalog.get_schedule(day=source_day.isoformat(), **filters)
    if named:
        rows = [row for row in rows if row["course_id"] in named]
    elif course:
        rows = [row for row in rows if course.casefold() in (row["course"].casefold(), row["course_id"].casefold())]
    source_room = _ROOM.search(source)
    if source_room:
        rows = [row for row in rows if row["room"].casefold() == source_room[1].casefold()]
    clocks = _times(source)
    if clocks:
        rows = [row for row in rows if datetime.fromisoformat(row["start"]).astimezone(YAKUTSK).time() == clocks[0]]
    if select_text:
        tokens = [v for v in re.findall(r"[\w:-]+", select_text.casefold()) if v not in {
            "у", "в", "с", "для", "группа", "группы", "которая", "пара", "занятие"}]
        rows = [row for row in rows if tokens and all(token in _option(row).casefold() for token in tokens)]
    return rows


def calendar_mutation(question, day: date, catalog, model=None, *, history=(), group=None, now=None,
                      select_model=None, active_course=None):
    """Resolve the user's target, then propose a change; never change the calendar here."""
    question = question.replace("‑", "-").replace("–", "-")
    command, supplements = question, []
    action = _operation(command)
    if not action:
        if len(question) > 300 or "?" in question or re.match(r"\s*(?:покажи|расскажи|напиши|объясни|не надо|отмена)\b", question, re.I):
            return None
        command, supplements = _followup(question, history)
        if not command:
            return None
        action = _operation(command)
    if action == "multiple":
        return _reply("Опишите изменение одного занятия, указав дату, предмет или группу. "
                      "Для добавления расписания целиком прикрепите файл.")

    def clarify(detail):
        return _reply(f"Уточните {detail} для изменения календаря.", clarification=True)

    source, destination = _split_move(command) if action == "update" else (command, "")
    details_text = command if action == "create" else destination
    source_override = None
    destination_override = None
    interval_override = None
    select_text = ""
    for prompt, answer in supplements:
        if "исходную дату" in prompt:
            source_override = answer
        elif "новую дату" in prompt:
            destination_override = answer
        elif "какое занятие" in prompt:
            select_text = answer
        elif action == "create":
            if "время" in prompt and len(_CLOCK.findall(answer)) == 2:
                interval_override = answer
            details_text += " " + answer
        else:
            destination += " " + answer
            details_text = destination
    if action == "create":
        source = details_text
    try:
        source_day = calendar_date(source_override if source_override is not None else source, day)
    except CalendarDateQuestion:
        return clarify("исходную дату занятия")
    nearest = bool(re.search(r"\b(?:ближайш|следующ)\w*\s+(?:пар|заняти|лекци)", source, re.I))
    if not source_day and not (nearest and action != "create"):
        return clarify("исходную дату занятия")
    tool_name = "propose_calendar_" + action
    transcript = "\n".join([command, *(answer for _, answer in supplements)])
    try:
        if action == "create":
            clocks = _times(interval_override or details_text)
            if len(clocks) != 2 or clocks[1] <= clocks[0]:
                return clarify("время начала и окончания, например 10:00–11:30")
            start, end = [_stamp(source_day, clock).isoformat() for clock in clocks]
            courses = catalog.list_courses()
            details = _details(details_text, courses)
            if not details["course"] and supplements and "название предмета" in supplements[-1][0]:
                details["course"] = supplements[-1][1].strip()
            named = named_course_ids(details["course"].casefold(), courses)
            check_course_scope(active_course, named or ({details["course"]} if details["course"] else set()))
            if len(named) > 1 and not active_course and details["group"]:
                compatible = {row["id"] for row in courses if row["id"] in named
                              and row["group"].casefold() == details["group"].casefold()}
                named = compatible or named
            if len(named) > 1 and not active_course:
                return clarify("название предмета и группу")
            course_id = active_course or next(iter(named), None)
            if course_id:
                details["course"] = next(row["name"] for row in courses if row["id"] == course_id)
            editable = tuple(key for key in _OPTIONS if key != "course" or not course_id)
            details = _model_fields(select_model() if select_model else model, action, transcript,
                                    {"start": start, "end": end}, details, editable)
            if not details["course"]:
                return clarify("название предмета")
            lesson = {**details, "start": start, "end": end}
            if course_id:
                lesson["courseId"] = course_id
        else:
            rows = _matching_lessons(source, source_day or day, nearest, select_text, group, now, catalog, active_course)
            if not rows:
                return _reply("По этим условиям занятий не найдено. Проверьте дату, предмет и группу.")
            if len(rows) > 1:
                options = "\n".join("• " + _option(row) for row in rows[:12])
                return _reply("Уточните, какое занятие выбрать для изменения календаря. Напишите группу, время или предмет.\n\n"
                              + options, clarification=True)
            row = rows[0]
            if "id" not in row or "revision" not in row:
                return _reply("Для правки откройте чат со своим календарём.")
            lesson = {key: row[key] for key in ("id", "revision", *_FIELDS)}
            if row.get("course_id"):
                lesson["courseId"] = row["course_id"]
            fixed = {"lesson_id": lesson["id"]}
            if action == "update":
                try:
                    target_day = calendar_date(destination_override if destination_override is not None else destination, day)
                except CalendarDateQuestion:
                    return clarify("новую дату занятия")
                target_times = _times(destination)
                room = _ROOM.search(destination)
                if not target_day and not target_times and not room:
                    return clarify("новое время, дату или аудиторию")
                old_start, old_end = (datetime.fromisoformat(lesson[k]).astimezone(YAKUTSK) for k in ("start", "end"))
                new_start = _stamp(target_day or old_start.date(), target_times[0] if target_times else old_start.time())
                new_end = (_stamp(new_start.date(), target_times[1]) if len(target_times) == 2 else new_start + (old_end - old_start))
                if len(target_times) > 2 or new_end <= new_start:
                    return clarify("новое время начала и окончания")
                lesson.update(start=new_start.isoformat(), end=new_end.isoformat())
                if room:
                    lesson["room"] = room[1]
                fixed.update(start=lesson["start"], end=lesson["end"])
            _model_fields(select_model() if select_model else model, action, transcript, fixed, {}, ())
    except CourseScopeError as error:
        return _reply(str(error), clarification=True)
    except CalendarDateQuestion:
        return clarify("время занятия в формате ЧЧ:ММ")
    except OverflowError:
        return clarify("дату и время в пределах календаря")
    change = {"action": action, "lesson": lesson}
    if action == "update":
        change["before"] = {key: row[key] for key in ("id", "revision", *_FIELDS)}
        if "courseId" in lesson:
            change["before"]["courseId"] = lesson["courseId"]
    return _reply("Проверьте предложенное изменение расписания.", changes=[change], tools=[tool_name])
