"""Resolve the recipient of an explicit deadline or publication command in an ordinary chat."""

import re
from .account_errors import AccountError
from .schedule_chat import (GROUP_CODE, CourseScopeError, canonical_choice, check_course_scope, course_filter,
                            named_course_ids, referenced_lesson, subject_scope, unique_option_labels)


def _reply(answer, **fields):
    return {"answer": answer, "sources": [], "choices": [], **fields}


def _string(value, size):
    if not isinstance(value, str) or not value.strip() or len(value) > size or "\x00" in value:
        raise AccountError("Проверьте контекст выбранного задания.")
    return value.strip()


def _material_context(payload):
    raw = payload.get("materialContext")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise AccountError("Проверьте контекст материалов.")
    context = {k: _string(raw[k], limit) for k, limit in
               (("question", 2000), ("topic", 2000), ("course_id", 180), ("source_id", 500))
               if raw.get(k) is not None}
    ids = raw.get("source_ids", [])
    if not isinstance(ids, list) or len(ids) > 12:
        raise AccountError("Выберите до 12 источников задания.")
    context["source_ids"] = list(dict.fromkeys(_string(item, 500) for item in ids))
    if context.get("source_id"):
        if context["source_ids"] and context["source_id"] not in context["source_ids"]:
            raise AccountError("Выбранный раздел отсутствует в источниках ответа.")
        context["source_ids"] = [context["source_id"]]
    return context


def _previous_question(payload):
    history = payload.get("history", [])
    if not isinstance(history, list):
        raise AccountError("Проверьте историю диалога.")
    for turn in reversed(history):
        if not isinstance(turn, dict) or turn.get("role") != "user":
            continue
        message = turn.get("content")
        if isinstance(message, str) and message != payload["question"]:
            if "\n" not in message and re.search(r"срок|дедлайн|сда[тчв]|задани|практик|черновик", message, re.I):
                return message
            break
    return ""


def _named_groups(question):
    words = question.translate(str.maketrans("‑–—", "---"))
    return list(dict.fromkeys(code.upper() for code in GROUP_CODE.findall(words)))


def resolve_draft_target(catalog, payload, homework_action, *, kind="assignment"):
    """Return ({id, version}, None) or (None, reply). Only the caller may initiate a write."""
    context = _material_context(payload)
    question = payload["question"]
    previous = context.get("question") or _previous_question(payload)
    courses = catalog.list_courses()
    conflict = _reply("Курс, группа или источник расходятся с выбранным контекстом. Уточните нужное задание.")
    groups = _named_groups(question) or _named_groups(previous)
    if payload.get("group"):
        selected_group = _string(payload["group"], 80)
        if groups and selected_group not in groups:
            return None, conflict
        groups = [selected_group]
    words = question.casefold()
    course_ids = named_course_ids(words, courses)
    course_hint = course_filter(words, courses) if not course_ids else None
    if course_hint:
        course_ids = {course_hint}
    if not course_ids and previous:
        course_ids = named_course_ids(previous.casefold(), courses)
    linked = canonical_choice(catalog, context.get("course_id"))
    if linked:
        context["course_id"] = linked
    try:
        active_course = subject_scope(catalog, payload.get("subjectId"))
        check_course_scope(active_course, course_ids, linked)
    except CourseScopeError as error:
        return None, _reply(str(error))
    if active_course:
        course_ids = {active_course}
    if linked:
        if course_ids and linked not in course_ids:
            return None, conflict
        course_ids = {linked}
    lesson = None
    if payload.get("scheduleLesson") is not None:
        try:
            lesson = referenced_lesson(catalog, payload["scheduleLesson"])
        except CourseScopeError as error:
            return None, _reply(str(error))
        if ((course_ids and lesson["course_id"] not in course_ids)
                or (groups and groups != [lesson["group"]])):
            return None, conflict
        course_ids, groups = {lesson["course_id"]}, [lesson["group"]]
    topic = context.get("topic", "")
    source_ids = context.get("source_ids", [])
    scope = {"kind": kind, "subjectId": payload.get("subjectId"), "courseIds": sorted(course_ids),
             "groups": groups, "sourceIds": source_ids, "lesson": lesson["id"] if lesson else "",
             "topicWords": re.findall(r"\w+", topic.casefold().replace("ё", "е")) if not lesson else []}
    result = homework_action("draft_targets", scope)
    if result.get("unavailable"):
        return None, _reply("Предмет или источник больше недоступен. Выберите актуальные материалы задания.")
    rows = result["drafts"]
    drafts = [row for row in rows if not row["published"]]
    options = []
    for row in drafts[:20]:
        label = f"«{row['title']}» · {row['course']} · {row['group']}"
        if row["dueAt"]:
            label += " · до " + row["dueAt"].split("T", 1)[0]
        options.append({"id": row["id"], "version": row["version"], "label": label})
    unique_option_labels(options, "id")
    choice = payload.get("homeworkChoice")
    require_choice = payload.get("homeworkReviewUnbound") is True
    if choice is not None:
        if not isinstance(choice, dict) or not isinstance(choice.get("id"), str) or type(choice.get("version")) is not int:
            raise AccountError("Выберите черновик из списка.")
        match = next((o for o in options if o["id"] == choice["id"] and o["version"] == choice["version"]), None)
        if match:
            return {"id": match["id"], "version": match["version"]}, None
        message = "Выбранный черновик изменился или больше недоступен."
        if options:
            message += " Выберите актуальную версию."
    elif options:
        scoped = any((scope["subjectId"], source_ids, groups, course_ids, topic, lesson))
        if len(options) == 1 and scoped and not require_choice and len(groups) <= 1 and len(course_ids) <= 1:
            return {"id": options[0]["id"], "version": options[0]["version"]}, None
        message = "Выберите черновик, к которому относится команда."
        if len(drafts) > len(options):
            message += " Показаны первые 20. Можно уточнить предмет или группу."
    elif rows:
        return None, _reply("Подходящие записи уже опубликованы. Для изменений создайте новый черновик.")
    else:
        message = ("Сначала подготовьте черновик или выберите существующий в разделе заданий. "
                   "По указанным условиям черновиков не найдено.")
        sources = result["sources"]
        if not require_choice and kind == "assignment" and (sources or lesson):
            course = sources[0]["course_id"] if sources else lesson["course_id"]
            recipients = {row["group"] for row in courses if row["id"] == course and row.get("group")
                          and (not groups or row["group"] in groups)}
            if len(recipients) == 1 and len(groups) <= 1:
                new = {"courseId": course, "group": recipients.pop(), "sources": sources, "sourceIds": source_ids,
                       "topic": topic or (lesson["topic"] if lesson else sources[0]["section"])}
                if lesson:
                    new["lesson"] = lesson
                return None, _reply(message, newDraftContext=new)
            if recipients:
                reply = _reply("Для какой группы подготовить черновик по выбранным материалам?",
                              homeworkOptions=[{"group": g, "label": g} for g in sorted(recipients)],
                              materialContext=context)
                if lesson:
                    reply["scheduleLesson"] = payload["scheduleLesson"]
                return None, reply
            message = "У выбранного материала нет доступной группы для публикации. Проверьте курс и группу в расписании."
    reply = _reply(message, homeworkOptions=options)
    if context:
        reply["materialContext"] = context
    return None, reply
