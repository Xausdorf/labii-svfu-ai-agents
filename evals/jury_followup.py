"""Verify lesson continuity and a teacher's saved example in the actual downloaded deck."""

import re
from urllib.parse import urlsplit

from playwright.sync_api import expect
from pptx import Presentation

from evals.web_protocol import JOIN_TABLE_REQUEST, PRACTICE, check_pptx


def run(s):
    nearest = s.ask("Какая у меня ближайшая пара?")
    answer = nearest["answer"].casefold().replace("‑", "-").replace("–", "-")
    assert "ис-21" in answer and re.search(r"\b(?:баз\w*\s+данных|бд)\b", answer), nearest["answer"]
    assert any(step["tool"] == "get_next_lesson" and step["status"] == "ok" for step in nearest["trace"])
    s.page.wait_for_load_state("networkidle")
    s.page.reload()
    prepared = s.ask("Подготовь к ней план и практическое задание.")
    assert prepared.get("homeworkId"), prepared["answer"]
    calls = [step["tool"] for step in prepared["trace"] if step["status"] == "ok"]
    ordered = iter(calls)
    assert all(tool in ordered for tool in ("get_schedule", "search_course", "save_draft")), calls
    draft = s.post_homework("detail", {"id": prepared["homeworkId"]})["assignment"]
    assert draft["lessonId"] == nearest["scheduleLesson"]["id"]
    assert (draft["courseId"], draft["group"], draft["sourceIds"]) == ("db", "ИС-21", [PRACTICE])
    assert sum(stage["minutes"] for stage in draft["plan"]) == 90 and draft["publicationId"] is None
    assert [item["max"] for item in draft["criteria"]] == [6, 4]
    latest = s.page.locator(".chat-message.assistant").last
    chat_url = s.page.url
    latest.get_by_role("button", name="Открыть задание").click()
    body = ("Сравните INNER JOIN и LEFT JOIN на примере таблиц маяков beacons и обходов visits. "
            "Оставьте один маяк без обходов и объясните отличие результатов. "
            "Сдайте оба запроса и пояснение в одном файле .sql.")
    s.page.get_by_label("Условие задания", exact=True).fill(body)
    with s.page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/save") as saved:
        s.page.get_by_role("button", name="Сохранить черновик").click()
    assert saved.value.status == 200 and saved.value.json()["assignment"]["body"] == body
    s.page.goto(chat_url)
    deck = s.ask("Сделай слайды к этой практике. " + JOIN_TABLE_REQUEST)
    assert deck.get("presentation"), deck["answer"]
    calls = [step["tool"] for step in deck["trace"] if step["status"] == "ok"]
    assert "search_course" in calls and calls[-1] == "export_presentation", calls
    assert {item["source_id"] for item in deck["sources"]} == {PRACTICE}
    link = latest.get_by_role("link", name="Скачать презентацию PPTX")
    expect(link).to_be_visible()
    with s.page.expect_download() as downloading:
        link.click()
    path = s.output / "edited-practice.pptx"
    downloading.value.save_as(path)
    count = check_pptx(path, s.context, s.base, s.artifact_origin)
    slides = Presentation(path).slides
    inputs = {match[1].casefold() for slide in slides
              if (match := re.fullmatch(r"Исходные данные · (.+)", slide.shapes.title.text))}
    assert {"beacons", "visits"} <= inputs, f"Нужны таблицы исправленного примера; получены {inputs}"
    exercise = " ".join(shape.text for slide in slides if slide.shapes.title.text.startswith("Задание")
                        for shape in slide.shapes if shape.has_text_frame).casefold()
    assert re.search(r"\.sql\b|sql.{0,3}файл|файл.{0,15}sql", exercise), exercise
    assert re.search(r"\b6\b", exercise) and re.search(r"\b4\b", exercise), exercise
    return (f"После перезагрузки чата создан план на 90 минут для ИС-21. В PPTX ({count} слайдов) "
            "воспроизведены результаты двух JOIN на таблицах beacons и visits из правки преподавателя. "
            "Ссылка открыла «Практику 4».")
