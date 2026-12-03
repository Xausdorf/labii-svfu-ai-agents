"""Resolve a short submission question against courses with matching, visible evidence."""

import re
from collections import Counter, defaultdict

from .calendar_dates import calendar_date
from .courses import course_tools, name_words, search_terms, submission_formats
from .harness import Call, run
from .schedule_chat import GROUP_CODE, named_groups
from .source_links import material_citation, render_source_links


SUBMISSION = re.compile(
    r"^(?:(?:подскажите|подскажи)[, ]+)?(?:что\s+(?:(?:нужно|надо|следует)\s+)?(?:сдать|сдавать|сда[её]м)"
    r"|(?:какие|каковы)\s+(?:требования(?:\s+к\s+сдаче)?|критерии(?:\s+сдачи)?))"
    r"\s+(?:по|для|про)\s+(?:(?:теме|темы|практике)\s+)?(?P<topic>[^?!;\n]+)[?!.]*$", re.I,
)
CHOOSE_COURSE = "По какому курсу нужны требования?"
QUOTE_PAIRS = {"«": "»", "“": "”", "„": "“", '"': '"', "'": "'"}
GROUP_QUALIFIER = re.compile(r"(?:\bдля\s+(?:группы\s+)?|\bгруппе\s+)?" + GROUP_CODE.pattern, re.I)


def _unquote_question(text):
    text = text.strip()
    if len(text) > 1 and QUOTE_PAIRS.get(text[0]) == text[-1]:
        return text[1:-1].strip()
    return text


def _options(catalog, matches, lessons):
    groups = defaultdict(list)
    scheduled = defaultdict(set)
    for row in lessons:
        scheduled[row["course_id"]].add(row["group"])
    for row in catalog.list_courses():
        if row["group"] and (not scheduled[row["id"]] or row["group"] in scheduled[row["id"]]):
            groups[row["id"]].append(row["group"])
    options = []
    for course in matches:
        group_names = sorted(set(groups[course["id"]]))
        label = " · ".join(filter(None, (course["name"], ", ".join(group_names))))
        options.append({**course, "label": label, "groups": group_names})
    labels = Counter(option["label"] for option in options)
    for option in options:
        if labels[option["label"]] > 1:
            option["label"] += f" ({option['id']})"
    return options


def _matches_reply(reply, option):
    value = reply.casefold().strip(" .!")
    value = re.sub(r"[, ]+пожалуйста$", "", value)
    value = re.sub(r"^(?:(?:давайте|выбираю|по|для|курс|курсу|предмету|группы)\s+)+", "", value)
    if any(name_words(value) == name_words(label) for label in (option["name"], option["label"], *option["groups"])):
        return True
    before_group, separator, group = value.rpartition(" для ")
    return bool(separator and group.upper() in option["groups"] and name_words(before_group) == name_words(option["name"]))


def _submission_query(question):
    original = _unquote_question(question).replace("‑", "-").replace("–", "-")
    groups = named_groups(original)
    if len(groups) > 1:
        return original, None, None
    cleaned = GROUP_QUALIFIER.sub("", original) if groups else original
    return original, SUBMISSION.fullmatch(" ".join(cleaned.split())), groups[0] if groups else None


def submission_requirements(catalog, payload, question, history, day, origin, load_material_course=None):
    previous = (len(history) >= 2 and history[-1]["role"] == "assistant"
                and history[-1]["content"].startswith(CHOOSE_COURSE) and history[-2]["role"] == "user")
    original, match, group = _submission_query(question)
    reply = None
    if not match and previous:
        original, match, group = _submission_query(history[-2]["content"])
        choice, separator, repeated = question.partition(". ")
        reply = choice if separator and _unquote_question(repeated).casefold() == original.casefold() else question
    if not match:
        return None
    group = group or payload.get("group")
    if calendar_date(original, day):
        return None
    topic = match["topic"].strip(" .«»\"")
    if not re.search(r"\w", topic):
        return None
    result = {"sources": [], "choices": [], "trace": []}

    def next_step(_, _specs, observations):
        if not observations:
            return Call("get_schedule", {"day": day.isoformat(), **({"group": group} if group else {})})
        last = observations[-1]
        if last.error:
            if last.call.name == "search_course" and last.error == "invalid_arguments":
                return "Материалы выбранного курса недоступны."
            return "Не удалось прочитать данные курса. Повторите запрос."
        if last.call.name == "search_course":
            course = last.call.arguments["course_id"]
            sources = [{**s, "course_id": course} for s in last.value]
            chosen = payload.get("materialSource")
            if chosen is not None:
                sources = [s for s in sources if s["source_id"] == chosen]
                if not sources:
                    return "Выбранный раздел больше недоступен для этого курса и темы. Запросите материалы заново."
            formats = [(s, f) for s in sources if (f := submission_formats(s["text"]))]
            if len(formats) > 1 and not set.intersection(*(f for _, f in formats)):
                result["sources"] = [s for s, _ in formats]
                result["materialOptions"] = [
                    {"id": course, "source": s["source_id"], "question": original, "label": f"{s['document']} · {s['section']}",
                     "formats": sorted(f)} for s, f in formats
                ]
                details = ["- " + material_citation(s) + " — " + ", ".join(sorted(x.upper() for x in f)) for s, f in formats]
                return "В методичках указаны разные форматы сдачи. Какой источник использовать?\n\n" + "\n".join(details)
            # Keep the existing group-specific model route when its sources agree.
            if group and not payload.get("materialCourse") and chosen is None:
                return ""
            result["sources"] = sources
            if not sources:
                return "В материалах выбранного курса требований по этой теме не найдено."
            answer = "\n\n".join(f"{s['document']}, {s['section']}\n\n{s['text']}" for s in sources)
            return render_source_links(answer, sources, origin=origin)

        selected = payload.get("materialCourse")
        if not selected and load_material_course and payload.get("subjectId"):
            selected = load_material_course(payload["subjectId"])
        if group:
            matching_ids = {row["id"] for row in catalog.list_courses() if row["group"].casefold() == group.casefold()}
            if selected and selected not in matching_ids:
                return "Для этой группы выбранный курс недоступен."
            if len(matching_ids) == 1:
                selected = next(iter(matching_ids))
        if selected and not reply:
            return Call("search_course", {"course_id": selected, "query": topic})
        terms = search_terms(topic)
        lessons = [row for row in last.value if terms.issubset(re.findall(r"\w+", row["topic"].casefold()))]
        candidates = {c["id"]: c for c in catalog.matching_material_courses(topic)}
        for lesson in lessons:
            key = lesson["course_id"]
            candidates.setdefault(key, {"id": key, "name": lesson["course"]})
        if selected:
            candidates = {key: c for key, c in candidates.items() if key == selected}
        options = _options(catalog, candidates.values(), lessons)
        if group:
            options = [o for o in options if any(g.casefold() == group.casefold() for g in o["groups"])]
            if not options and not selected:
                return ""
        if reply:
            options = [o for o in options if _matches_reply(reply, o)]
            if not options:
                return ""  # A new question after clarification follows the usual chat route.
        if not options:
            return "Не нашёл доступного занятия или материала с требованиями по этой теме."
        if len(options) > 1:
            result["materialOptions"] = options
            return CHOOSE_COURSE + " " + " / ".join(o["label"] for o in options)
        return Call("search_course", {"course_id": options[0]["id"], "query": topic})

    answer = run(question, next_step, course_tools(catalog), on_trace=result["trace"].append)
    return {**result, "answer": answer} if answer else None
