"""Check time cutoffs and follow-up questions on the synthetic Yakutsk timetable."""
import re
from datetime import datetime

from teaching_assistant.calendar_dates import MONTHS
from teaching_assistant.courses import YAKUTSK
from teaching_assistant.db import connect
from teaching_assistant.demo import DEMO_DAY


def check_next(session, question, start, group, room):
    reply = session.ask(question)
    assert any(step["tool"] == "get_next_lesson" and step["status"] == "ok" for step in reply["trace"]), reply["answer"]
    with connect(session.dsn) as db:
        lesson = db.execute("SELECT starts_at FROM catalog_lessons WHERE 'catalog:' || id=%s",
                            (reply["scheduleLesson"]["id"],)).fetchone()
    assert lesson, reply
    expected_start = datetime.strptime(start, "%d.%m.%Y %H:%M")
    assert lesson["starts_at"].astimezone(YAKUTSK).replace(tzinfo=None) == expected_start
    numeric = rf"\b0?{expected_start.day}\.{expected_start.month:02}(?:\.{expected_start.year})?\b(?!\.\d)"
    written = rf"\b0?{expected_start.day}(?:-го)?\s+{MONTHS[expected_start.month - 1]}(?:\s+{expected_start.year})?\b(?!\s+\d{{4}})"
    days_from_today = (expected_start.date() - datetime.fromisoformat(DEMO_DAY).date()).days
    labels = [numeric, written, rf"\b{expected_start:%Y-%m-%d}\b"]
    if relative := {0: "сегодня", 1: "завтра", 2: "послезавтра"}.get(days_from_today):
        labels.append(rf"\b{relative}\b")
    assert re.search("|".join(labels), reply["answer"], re.I), reply["answer"]
    for expected in (start.split()[1], group, room):
        assert expected in reply["answer"], (question, expected, reply["answer"])


def run(s):
    check_next(s, "Какая ближайшая пара после 10:45 по Якутску?", "02.12.2026 11:00", "ПИ-22", "Б-204")
    check_next(s, "А если после 12:45?", "04.12.2026 14:00", "ИС-21", "А-305")
    s.new_chat()
    check_next(s, "Какая следующая пара после 04:45 по Москве?", "02.12.2026 11:00", "ПИ-22", "Б-204")
    return ("В расписании после 10:45 по Якутску найдена пара в 11:00. После уточнения 12:45 "
            "найдено следующее занятие 4 декабря в 14:00. Отсчёт от 04:45 по Москве дал ту же пару в 11:00.")
