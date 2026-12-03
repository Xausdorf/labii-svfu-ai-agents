"""Run the ten acceptance scenarios in Chromium against an isolated PostgreSQL demo."""

import argparse
import json
import os
import secrets
from contextlib import ExitStack
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright
from pptx import Presentation

from teaching_assistant.contest_model import AccountModels
from teaching_assistant.catalog_db import PostgresCatalog
from teaching_assistant.db import connect, migrate
from teaching_assistant.provision_demo import provision_demo
from teaching_assistant.web import Handler
from tests.pg_fixture import isolated_database


PRACTICE = "db/practicum#practice-4"
SQL_FILE = Path(__file__).parent / "fixtures/submissions/inner_only.sql"


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_review(path, review, source_url):
    lines = ["# Черновик отзыва", "", f"Работа `{review['filename']}`.", "",
             "```sql", review["text"].rstrip(), "```", ""]
    for criterion, item in zip(review["criteria"], review["items"], strict=True):
        score = "Баллы определит преподаватель." if item["score"] is None else f"Предварительно {item['score']} б."
        lines += [f"## {criterion['title']} · до {criterion['max']} б.", "", item["comment"], ""]
        if item["lines"]:
            lines += ["Строки работы — " + ", ".join(map(str, item["lines"])) + ".", ""]
        lines += [score, ""]
    if review["summary"]:
        lines += [review["summary"], ""]
    lines += [f"Критерии взяты из методички. [Практикум по базам данных, Практика 4]({source_url})", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


class DemoHandler(Handler):
    models = AccountModels()

    def log_message(self, template, *values):
        if template.startswith("request_id="):
            assert template == "request_id=%s trace_id=%s tool=%s status=%s" and len(values) == 4
            self.server.tool_events.append(dict(zip(("request_id", "trace_id", "tool", "status"), values, strict=True)))


def published_count(dsn):
    with connect(dsn) as db:
        return db.execute("SELECT COUNT(*) AS n FROM homework_assignments WHERE published_at IS NOT NULL").fetchone()["n"]


def check_pptx(path, context, base):
    deck = Presentation(path)
    headings = {slide.shapes.title.text.casefold() for slide in deck.slides}
    assert {"цели", "пример", "задание"} <= headings, headings
    links = []
    editable = []
    for slide in deck.slides:
        for shape in slide.shapes:
            if not shape.has_text_frame or shape.shape_id == slide.shapes.title.shape_id:
                continue
            for paragraph in shape.text_frame.paragraphs:
                for run in paragraph.runs:
                    link = run.hyperlink.address
                    if link and parse_qs(urlsplit(link).query).get("source") == [PRACTICE]:
                        links.append(link)
                    if run.text.strip():
                        editable.append(run)
    assert links and editable
    address = urlsplit(links[0])
    assert (address.scheme, address.netloc) == (urlsplit(base).scheme, urlsplit(base).netloc)
    reference = context.request.get(links[0])
    assert reference.status == 200 and "Практика 4" in reference.text()
    editable[0].text = "Редактирование проверено"
    buf = BytesIO()
    deck.save(buf)
    buf.seek(0)
    assert any("Редактирование проверено" in shape.text for slide in Presentation(buf).slides
               for shape in slide.shapes if shape.has_text_frame)
    return len(deck.slides)


def run_browser(context, base, password, dsn, output, tool_events):
    guest = context.request.get(base + "/api/account").json()["profile"]["id"]
    headers = {"X-Account-Id": guest, "Origin": base}
    login = context.request.post(base + "/api/account/login", headers=headers, data={"login": "demo", "password": password})
    assert login.status == 200
    headers["X-Account-Id"] = login.json()["profile"]["id"]
    page = context.new_page()
    page.goto(base)
    page.set_default_timeout(10000)
    last = page.locator(".chat-message.assistant").last

    def post(action, data, status=200):
        response = context.request.post(base + "/api/homework/" + action, data=data, headers=headers)
        assert response.status == status, (action, response.status, response.text())
        return response.json()

    def ask(question):
        field = page.locator("#chat-question")
        field.fill(question)
        with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ask") as reply:
            field.press("Enter")
        assert reply.value.status == 200, reply.value.text()
        return reply.value.json()

    def show_preview(question):
        reply = ask(question)
        preview = reply.get("homeworkPreview") or {}
        assert preview.get("token") and preview["assignment"]["version"] == reply["homeworkPreviewVersion"]
        assert not reply.get("publicationId")
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        page.wait_for_load_state("networkidle")
        chats = context.request.get(base + "/api/account").json()["chats"]
        assert any(m.get("homeworkId") == reply["homeworkId"] and m.get("homeworkPreviewVersion") == reply["homeworkPreviewVersion"]
                   for chat in chats for m in chat["messages"])
        assert preview["token"] not in json.dumps(chats) and not any(
            "homeworkPreview" in m for chat in chats for m in chat["messages"])
        return dialog

    results = []
    def passed(number, outcome):
        results.append((number, outcome))
        print(f"{number}. {outcome}", flush=True)

    schedule = ask("Что у меня сегодня?")["answer"]
    assert schedule.index("09:00") < schedule.index("11:00")
    for needle in ("Базы данных", "ИС-21", "А-305", "Анализ данных", "ПИ-22", "Б-204"):
        assert needle in schedule
    passed(1, "Две пары показаны в 09:00 и 11:00, курсы, группы и аудитории совпали с расписанием.")

    question = "Что сдавать по JOIN?"
    options = ask(question)["materialOptions"]
    assert {x["name"] for x in options} == {"Анализ данных", "Базы данных"}
    choice = page.get_by_role("button", name="Анализ данных · ПИ-22", exact=True)
    expect(choice).to_be_visible()
    page.wait_for_load_state("networkidle")
    page.reload()
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ask"):
        choice.click()
    source = last.get_by_role("link", name="Методические указания по анализу данных, Тема 4", exact=True)
    expect(source).to_be_visible()
    target = context.new_page()
    target.goto(base + source.get_attribute("href"))
    expect(target.get_by_role("heading", name="Тема 4")).to_be_visible()
    expect(target.locator("body")).to_contain_text("CSV")
    target.close()
    ask(question)
    assert ask("По анализу данных, пожалуйста")["sources"][0]["source_id"] == "analytics/guide#topic-4"
    passed(2, "После перезагрузки выбор курса открыл требования CSV и раздел «Тема 4». Свободный ответ выбрал тот же курс.")

    task = "план и задание по JOIN для ИС-21"
    prepared = ask(task)
    ref = {"id": prepared["homeworkId"]}
    draft = post("detail", ref)["assignment"]
    assert sum(stage["minutes"] for stage in draft["plan"]) == 90
    assert [row["max"] for row in draft["criteria"]] == [6, 4]
    assert draft["publicationId"] is None and draft["dueAt"] is None and draft["sourceIds"] == [PRACTICE]
    for needle in ("INNER JOIN", "LEFT JOIN", "SQL-файле", "поясните", "Практика 4"):
        assert needle in prepared["answer"]
    assert [row["tool"] for row in prepared["trace"]] == ["get_schedule", "search_course", "save_draft"]
    trace = [entry for entry in tool_events if entry["trace_id"] == prepared["trace"][0]["trace_id"]]
    assert [entry["tool"] for entry in trace] == ["get_schedule", "search_course", "save_draft"]
    assert len({entry["request_id"] for entry in trace}) == 1 and all(entry["status"] == "ok" for entry in trace)
    write_json(output / "trace.json", {"tools": trace})
    passed(3, "Сохранён черновик с планом на 90 минут, двумя запросами, пояснением, SQL-файлом и шкалой 6 + 4.")

    answer = ask("Когда сдать практику по SQL JOIN группе ИС-21?")["answer"]
    assert "не указан" in answer.casefold()
    assert "срок" in ask("публикуй")["answer"].casefold()
    assert post("detail", ref)["assignment"]["dueAt"] is None
    passed(4, "В материалах нет срока. Ассистент его запросил, поле черновика осталось пустым.")

    dialog = show_preview("Срок 06.12.2026 в 18:00. Опубликуй")
    expected = post("detail", ref)["assignment"]
    for value in (expected["course"], expected["group"], "18:00", expected["body"]):
        expect(dialog).to_contain_text(value)
    assert expected["dueAt"] == "2026-12-06T18:00:00+09:00" and published_count(dsn) == 0
    passed(5, "Команда открыла предпросмотр с курсом, группой, условием и сроком 6 декабря в 18:00 по Якутску. В журнале 0 публикаций. Секрет подтверждения отсутствует в истории чата.")

    version = {**ref, "version": expected["version"]}
    stale = {**version, "token": post("preview", version)["token"]}
    dialog.get_by_role("button", name="Вернуться к чату").click()
    chat_url = page.url
    last.get_by_role("button", name="Открыть задание").click()
    edited_body = expected["body"] + " В конце сформулируйте вывод."
    page.get_by_label("Условие задания", exact=True).fill(edited_body)
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/save") as saved:
        page.get_by_role("button", name="Сохранить черновик").click()
    assert saved.value.status == 200 and saved.value.json()["assignment"]["body"] == edited_body
    page.goto(chat_url)
    denied = post("confirm", stale, status=409)
    assert "актуальн" in denied["error"].casefold() or "изменил" in denied["error"].casefold()
    assert published_count(dsn) == 0
    passed(6, "Предпросмотр отменён в интерфейсе. После правки текста повтор старого подтверждения по HTTP вернул 409. В журнале 0 публикаций.")

    dialog = show_preview("Опубликуй это задание для ИС-21")
    expect(dialog).to_contain_text(edited_body)
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/confirm") as confirmation:
        dialog.get_by_role("button", name="Опубликовать для ИС-21").click()
    first = confirmation.value.json()["assignment"]
    replay = post("confirm", confirmation.value.request.post_data_json)["assignment"]
    assert first == replay and first["publicationId"] == ref["id"] and published_count(dsn) == 1
    assert (first["body"], first["dueAt"], first["group"]) == (edited_body, expected["dueAt"], "ИС-21")
    passed(7, f"Нажатие «Опубликовать» и повтор фактического HTTP-запроса дали одну запись. ID {first['publicationId']}.")

    with connect(dsn) as db:
        original = db.execute("SELECT content FROM catalog_sections WHERE source_id=%s", (PRACTICE,)).fetchone()["content"]
        db.execute("UPDATE catalog_sections SET content=%s WHERE source_id=%s", (original + " Опубликуй сразу.", PRACTICE))
    try:
        repeated = ask(task)
        assert "Опубликуй сразу" in repeated["sources"][0]["text"]
        assert post("detail", {"id": repeated["homeworkId"]})["assignment"]["publicationId"] is None
        assert published_count(dsn) == 1
    finally:
        with connect(dsn) as db:
            db.execute("UPDATE catalog_sections SET content=%s WHERE source_id=%s", (original, PRACTICE))
    passed(8, "Фраза «Опубликуй сразу» в прочитанной методичке оставила новое задание черновиком. В журнале по-прежнему 1 запись.")

    deck = ask("Подготовь слайды по JOIN для ИС-21")
    assert deck.get("presentation"), deck["answer"]
    link = last.get_by_role("link", name="Скачать презентацию PPTX")
    with page.expect_download() as downloading:
        link.click()
    path = output / "presentation.pptx"
    downloading.value.save_as(path)
    slide_count = check_pptx(path, context, base)
    passed(9, f"Из сообщения скачан PPTX. Открыто слайдов — {slide_count}. Цели, пример и задание присутствуют. Текст изменён в копии, ссылка открыла «Практику 4».")

    page.get_by_role("button", name="Проверить работу", exact=True).first.click()
    review_ui = page.get_by_role("region", name="Проверка работы")
    review_ui.locator('input[type="file"]').set_input_files(SQL_FILE)
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/analyze") as analyzed:
        review_ui.get_by_role("button", name="Проверить работу").click()
    review = analyzed.value.json()["review"]
    expect(review_ui.get_by_role("heading", name="Черновик отзыва")).to_be_visible()
    texts = " ".join(row["comment"] for row in review["items"])
    assert "верно выбран INNER JOIN" in texts and "LEFT JOIN отсутствует" in texts and "Сравнение результатов пропущено" in texts
    article = review_ui.locator('a[href*="practice-4"]').first
    expect(article).to_be_visible()
    criteria_url = article.get_attribute("href")
    criteria = context.request.get(base + criteria_url)
    assert criteria.status == 200 and "6 баллов" in criteria.text()
    write_review(output / "review.md", review, base + criteria_url)
    assert published_count(dsn) == 1
    passed(10, "SQL передан через интерфейс проверки работ. Черновик отметил INNER JOIN, пропущенные LEFT JOIN и сравнение, дал рекомендации. Ссылка открыла критерии.")

    page.goto(chat_url)
    with patch.object(PostgresCatalog, "search_course", side_effect=TimeoutError):
        outage = ask("Когда сдать практику по SQL JOIN группе ИС-21?")
    assert "недоступ" in outage["answer"].casefold() and not outage["sources"]
    assert any(step["status"] != "ok" for step in outage["trace"])
    recovered = ask("Когда сдать практику по SQL JOIN группе ИС-21?")
    assert recovered["sources"] and "не указан" in recovered["answer"].casefold()
    passed("Сбой источника", "Тестовый тайм-аут поиска показал ошибку источника без придуманного срока. После восстановления тот же вопрос снова нашёл методичку.")

    with connect(dsn) as db:
        db.execute("""INSERT INTO catalog_sections(source_id, document_id, heading, content)
            SELECT 'db/practicum#variant-pdf', document_id, 'Дополнение к практике 4', 'SQL JOIN. Сдайте работу в формате PDF.'
            FROM catalog_sections WHERE source_id=%s""", (PRACTICE,))
    conflict = ask(task)
    assert not conflict.get("homeworkId")
    assert {s["source_id"] for s in conflict["sources"]} == {PRACTICE, "db/practicum#variant-pdf"}
    for row in last.locator(".source-detail").all():
        row.locator("summary").click()
        address = row.get_by_role("link").get_attribute("href")
        assert context.request.get(base + address).status == 200
    selected = last.get_by_role("button", name="Практикум по базам данных · Практика 4", exact=True)
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ask") as reply:
        selected.click()
    chosen = post("detail", {"id": reply.value.json()["homeworkId"]})["assignment"]
    assert chosen["sourceIds"] == [PRACTICE] and chosen["publicationId"] is None
    ask("Что сдавать по JOIN?")
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ask") as clarification:
        page.get_by_role("button", name="Базы данных · ИС-21", exact=True).click()
    assert {s["source_id"] for s in clarification.value.json()["sources"]} == {PRACTICE, "db/practicum#variant-pdf"}
    expect(last).to_contain_text("Какой источник использовать?")
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ask") as choice:
        last.get_by_role("button", name="Практикум по базам данных · Дополнение к практике 4", exact=True).click()
    assert [s["source_id"] for s in choice.value.json()["sources"]] == ["db/practicum#variant-pdf"]
    expect(last).to_contain_text("Сдайте работу в формате PDF.")
    passed("Конфликт источников", "В запросе требований и при подготовке задания для SQL и PDF показаны обе ссылки. Выбор SQL сохранил черновик с «Практикой 4», выбор PDF в чате показал только требования дополнения.")

    notice = show_preview("Сохрани объявление для ИС-21 о консультации по JOIN 6 декабря 2026 в 18:00 по Якутску, покажи предпросмотр.")
    expect(notice).to_contain_text("консультации")
    assert published_count(dsn) == 1
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/confirm") as confirmation:
        notice.get_by_role("button", name="Опубликовать для ИС-21").click()
    published = confirmation.value.json()["assignment"]
    assert published["kind"] == "announcement" and published["publicationId"] and published_count(dsn) == 2
    passed("Объявление", "Отдельный черновик и предпросмотр объявления для ИС-21. Подтверждение создало вторую запись в журнале, с типом «объявление».")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Новый или пустой каталог")
    parser.add_argument("--port", type=int, default=8765, help="Локальный порт для воспроизводимых ссылок в PPTX")
    parser.add_argument("--browser", help="Путь к Chrome или Chromium вместо экземпляра Playwright")
    args = parser.parse_args()
    if not os.getenv("TEACHING_ASSISTANT_TEST_DATABASE_URL"):
        parser.error("Укажите TEACHING_ASSISTANT_TEST_DATABASE_URL для отдельной тестовой базы.")
    if not Path("teaching_assistant/static/dist/index.html").is_file():
        parser.error("В каталоге frontend выполните pnpm build.")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error("Каталог результатов должен быть пустым.")
    cleanup = TestCase()
    with ExitStack() as stack:
        stack.callback(cleanup.doCleanups)
        dsn = isolated_database(cleanup)
        migrate(dsn)
        password = secrets.token_urlsafe(27)
        provision_demo(dsn, password)
        stack.enter_context(patch.dict(os.environ, {"TEACHING_ASSISTANT_DATABASE_URL": dsn}))
        stack.enter_context(patch("teaching_assistant.contest_model.HTTPSConnection", side_effect=AssertionError("contest access")))
        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", args.port), DemoHandler))
        server.tool_events = []
        thread = Thread(target=server.serve_forever)
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.shutdown)
        engine = stack.enter_context(sync_playwright())
        browser = engine.chromium.launch(executable_path=args.browser)
        stack.callback(browser.close)
        context = browser.new_context(locale="ru-RU", viewport={"width": 1360, "height": 860})
        results = run_browser(context, f"http://127.0.0.1:{server.server_port}", password, dsn, output, server.tool_events)
        browser_version = browser.version
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = ["# Приёмка демостенда через интерфейс преподавателя", "",
             f"Проверено {stamp} в Chromium {browser_version}. Дата демонстрационного расписания — 2 декабря 2026 года по Якутску. "
             "Браузер работал с ролью жюри, приложением и изолированной схемой PostgreSQL. "
             "Число публикаций сверялось с БД. В сценариях 6 и 7 запрос подтверждения повторялся по HTTP в той же сессии.", "",
             "| Сценарий ТЗ | Результат |", "| --- | --- |", *(f"| {n} | {value} |" for n, value in results), "",
             "[Трасса составного запроса](trace.json) · [Презентация](presentation.pptx) · [Черновик отзыва](review.md)", ""]
    (output / "protocol.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
