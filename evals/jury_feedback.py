"""Review two synthetic submissions against the same explicit marking scheme."""

import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect


RUBRIC = [
    {"title": "Первый запрос: INNER JOIN с верной связью o.station_id = s.id — 3 балла, иначе 0.", "max": 3},
    {"title": "Второй запрос: LEFT JOIN с верной связью o.station_id = s.id — 3 балла, иначе 0.", "max": 3},
]
INNER = "SELECT o.id, s.name FROM observations o\nINNER JOIN stations s ON o.station_id = s.id;"
WRONG = "SELECT o.id, s.name FROM observations o\nLEFT JOIN stations s ON o.id = s.id;"


def run(s):
    task = s.post_homework("save", {
        "id": str(uuid4()), "version": 0, "title": "Наблюдения и станции", "courseId": "db", "group": "ИС-21",
        "body": "В observations(id, station_id) и stations(id, name) идентификатор станции хранится в "
                "observations.station_id. Выведите o.id и s.name сначала для наблюдений с известной станцией, "
                "затем для всех наблюдений, включая записи без станции. Сдайте два запроса в таком порядке.",
        "format": ".sql", "criteria": RUBRIC,
    })["assignment"]
    s.page.goto(f"{s.base}/?view=homework&assignment={task['id']}&review=1")
    ui = s.page.get_by_role("region", name="Проверка работы")
    for name, second in (("duplicate", INNER), ("wrong-key", WRONG)):
        filename = name + ".sql"
        ui.locator('input[type="file"]').set_input_files({
            "name": filename, "mimeType": "text/plain", "buffer": (INNER + "\n\n" + second).encode(),
        })
        if s.provider == "contest":
            ui.get_by_role("checkbox", name=re.compile("синтетическ", re.I)).check()
        with s.page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/analyze") as analyzed:
            ui.get_by_role("button", name="Проверить работу").click()
        assert analyzed.value.status == 200, analyzed.value.text()
        review = analyzed.value.json()["review"]
        (s.output / (name + "-review.json")).write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
        first, last = review["items"]
        assert [first["score"], last["score"]] == [3, 0], review["items"]
        assert 2 in first["lines"] and "Доработать" in last["comment"], review["items"]
        expect(ui.get_by_role("heading", name="Черновик отзыва")).to_be_visible()
        expect(ui.locator(".hw-total")).to_contain_text("3 из 6")
        if name == "duplicate":
            assert re.search(r"left\s+(?:outer\s+)?join|лев\w*\s+соедин", last["comment"], re.I), last
        if name == "wrong-key":
            assert 5 in last["lines"] and "station_id" in last["comment"].lower(), last
            ui.locator(".hw-feedback-item").last.get_by_role("button", name="Строка 5").click()
            expect(ui.locator("#homework-line-5")).to_be_focused()
        assert review["version"] == 0
        detail = s.post_homework("detail", {"id": task["id"]})
        assert not detail["assignment"]["publicationId"] and all(r["id"] != review["id"] for r in detail["reviews"])
        revised = "Преподаватель проверил связь станций."
        ui.get_by_role("spinbutton").last.fill("1")
        ui.get_by_role("textbox", name=re.compile("Комментарий к критерию")).last.fill(revised)
        with s.page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/save-review") as edited:
            ui.get_by_role("button", name="Сохранить отзыв").click()
        assert edited.value.status == 200, edited.value.text()
        saved = edited.value.json()["review"]
        loaded = s.post_homework("get-review", {"assignmentId": task["id"], "id": saved["id"]})["review"]
        assert loaded == saved and loaded["items"][1]["score"] == 1 and loaded["items"][1]["comment"] == revised
        ui.get_by_role("button", name="К работам").click()
        expect(ui.get_by_role("button", name=re.compile(re.escape(filename)))).to_be_visible()
    return ("В двух работах проверены неверный ключ и повтор верного запроса. Обе получили 3 из 6. "
            "В отзыве о неверном ключе указана строка 5. Исправленные преподавателем балл и текст сохранены в БД.")
