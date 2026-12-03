"""Exercise the teaching UI with a live model and an isolated PostgreSQL classroom."""

import argparse
import json
import os
import re
import secrets
from contextlib import ExitStack
from contextvars import ContextVar
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from importlib import import_module
from io import BytesIO
from pathlib import Path
from subprocess import CalledProcessError, check_output
from threading import Lock, Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from pptx import Presentation

from teaching_assistant import harness
from teaching_assistant.account_http import https_origin
from teaching_assistant.contest_model import AccountModels, ContestModel, DEFAULT_CHAT_MODEL, TOKEN_ENV
from teaching_assistant.local_model import DEFAULT_URL, LocalModel
from teaching_assistant.accounts import AccountStore
from teaching_assistant.catalog_db import PostgresCatalog
from teaching_assistant.db import connect, migrate
from teaching_assistant.provision_demo import provision_demo
from teaching_assistant.web import Handler
from tests.pg_fixture import isolated_database
from evals.graders.web_presentation import check_join_example
from evals.graders.web_review import check_inner_only_review


PRACTICE = "db/practicum#practice-4"
SQL_FILE = Path(__file__).parent / "fixtures/submissions/inner_only.sql"
JURY_SCENARIOS = ("jury-schedule", "jury-courses", "jury-followup", "jury-feedback", "jury-publication")
EVIDENCE_REQUEST = ContextVar("evidence_request", default=None)
EVIDENCE_HEADER = "X-Eval-Request-Ref"
EVIDENCE_PATHS = {"/api/ask", "/api/homework/analyze", "/api/homework/save", "/api/homework/confirm",
                  "/api/homework/save-review", "/api/presentation-chats/turn", "/api/presentations/generate"}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def completion_record(model, response, message):
    token = os.environ.get(TOKEN_ENV, "").strip()

    def safe_id(value, pattern):
        return isinstance(value, str) and re.fullmatch(pattern, value) and (not token or token not in value)

    # Both transports only reach the assistant-message parser after receiving HTTP 200.
    record = {"provider": "contest" if isinstance(model, ContestModel) else "local", "host": model.host,
              "http_status": 200, "tools": []}
    for key, value, pattern in (
        ("requested_model", model.identifier, r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}"),
        ("returned_model", response.get("model"), r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}"),
        ("response_id", response.get("id"), r"[A-Za-z0-9][A-Za-z0-9._:-]{0,199}"),
    ):
        if safe_id(value, pattern):
            record[key] = value
    created = response.get("created")
    if type(created) is int and created > 0:
        record["response_created_unix"] = created
    usage = response.get("usage")
    tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
    if type(tokens) is int and tokens >= 0:
        record["tokens"] = tokens
    calls = message.get("tool_calls")
    if isinstance(calls, list):
        for call in calls:
            function = call.get("function") if isinstance(call, dict) else None
            name = function.get("name") if isinstance(function, dict) else None
            record["tools"].append(name if safe_id(name, r"[a-z][a-z0-9_]{0,63}") else "<unknown>")
    return record


def checkout():
    repo = Path(__file__).resolve().parents[1]
    try:
        sha = check_output(["git", "rev-parse", "HEAD"], cwd=repo).decode("ascii").strip()
        dirty = bool(check_output(["git", "status", "--porcelain"], cwd=repo))
    except (OSError, CalledProcessError):
        return None
    return {"sha": sha, "dirty": dirty}


def observe_browser_response(response, base, requests, scenario):
    if not response.url.startswith(base + "/") or urlsplit(response.url).path not in EVIDENCE_PATHS:
        return
    ref = response.headers.get(EVIDENCE_HEADER.lower())
    if request := requests.get(ref):
        request.update(scenario=scenario, browser_http_status=response.status)


def draft_chain_record(trace, draft, browser_request, completions):
    lesson = next(row for row in trace if row["tool"] == "get_schedule" and row["status"] == "ok" and "lesson_id" in row)
    source = next(row for row in trace if row["tool"] == "search_course" and row["status"] == "ok")
    saved = next(row for row in trace if row["tool"] == "save_draft" and row["status"] == "ok")
    assert (lesson["lesson_id"], lesson["group"]) == (draft["lessonId"], draft["group"])
    assert source["course_id"] == draft["courseId"]
    assert source["source_ids"] == saved["source_ids"] == draft["sourceIds"]
    return {"scenario": 3, **{key: browser_request[key] for key in ("request_ref", "request_id", "trace_id")},
            "completion_sequences": [turn["sequence"] for turn in completions
                                     if turn.get("request_ref") == browser_request["request_ref"]],
            "lesson": {key: lesson[key] for key in ("lesson_id", "start", "end", "group")},
            "course_id": draft["courseId"], "source_ids": draft["sourceIds"],
            "draft": {"id": draft["id"], "duration_minutes": sum(stage["minutes"] for stage in draft["plan"]),
                      "criteria_max_points": [row["max"] for row in draft["criteria"]], "due_at": draft["dueAt"],
                      "publication_id": draft["publicationId"]}}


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

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in EVIDENCE_PATHS:
            return super().do_POST()
        ref = uuid4().hex
        request = {"request_ref": ref, "path": path}
        self.server.evidence_requests[ref] = request
        active = EVIDENCE_REQUEST.set(request)
        try:
            return super().do_POST()
        finally:
            EVIDENCE_REQUEST.reset(active)

    def end_headers(self):
        if request := EVIDENCE_REQUEST.get():
            self.send_header(EVIDENCE_HEADER, request["request_ref"])
        super().end_headers()

    def source_origin(self):
        return self.server.artifact_origin or super().source_origin()

    def log_message(self, template, *values):
        if template.startswith("request_id="):
            assert template == "request_id=%s trace_id=%s tool=%s status=%s" and len(values) == 4
            self.server.tool_events.append(dict(zip(("request_id", "trace_id", "tool", "status"), values, strict=True)))
            if request := EVIDENCE_REQUEST.get():
                request.setdefault("request_id", values[0])
                request.setdefault("trace_id", values[1])


def published_count(dsn):
    with connect(dsn) as db:
        return db.execute("SELECT COUNT(*) AS n FROM homework_assignments WHERE published_at IS NOT NULL").fetchone()["n"]


JOIN_TABLE_REQUEST = (
    "Покажи два запроса и обе входные таблицы с заголовками «Исходные данные · имя_таблицы». "
    "Назови таблицы результатов «Результат 1» и «Результат 2» в порядке запросов. "
    "Для отсутствующего значения явно напиши NULL."
)


def check_pptx(path, context, base, artifact_origin):
    deck = Presentation(path)
    check_join_example(deck)
    slide_text = " ".join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame).casefold()
    for pattern in (r"цел[ьи]|научит|научи[мт]|сможете|результат[ыа]? обуч",
                    r"пример|\bselect\b", r"задани|упражнен|самостоятельн|напишите|выполните|составьте"):
        assert re.search(pattern, slide_text), f"В слайдах не найден элемент занятия: {pattern}"
    links = []
    editable = []
    for slide in deck.slides:
        for shape in slide.shapes:
            if not shape.has_text_frame or shape.shape_id == slide.shapes.title.shape_id:
                continue
            for paragraph in shape.text_frame.paragraphs:
                for run in paragraph.runs:
                    link = run.hyperlink.address
                    if link:
                        address = urlsplit(link)
                        assert f"{address.scheme}://{address.netloc}" == artifact_origin, link
                        assert address.path == "/api/materials" and not address.fragment, link
                        links.append(address)
                    if run.text.strip():
                        editable.append(run)
    assert links and editable
    address = next(link for link in links if parse_qs(link.query).get("source") == [PRACTICE])
    # Resolve the exported path inside the isolated course with its authenticated jury session.
    reference = context.request.get(base + address.path + "?" + address.query)
    assert reference.status == 200 and "Практика 4" in reference.text()
    editable[0].text = "Редактирование проверено"
    buf = BytesIO()
    deck.save(buf)
    buf.seek(0)
    assert any("Редактирование проверено" in shape.text for slide in Presentation(buf).slides
               for shape in slide.shapes if shape.has_text_frame)
    return len(deck.slides)


def run_browser(context, base, password, dsn, output, tool_events, *, provider, jury, completions, evidence_requests,
                artifact_origin, results, scenario="all"):
    from playwright.sync_api import expect

    guest = context.request.get(base + "/api/account").json()["profile"]["id"]
    headers = {"X-Account-Id": guest, "Origin": base}
    username = "demo" if jury else "synthetic-teacher"
    login = context.request.post(base + "/api/account/login", headers=headers, data={"login": username, "password": password})
    assert login.status == 200
    assert login.json()["profile"]["demo"] == jury
    headers["X-Account-Id"] = login.json()["profile"]["id"]
    page = context.new_page()
    step = scenario
    page.on("response", lambda response: observe_browser_response(response, base, evidence_requests, step))
    page.goto(base)
    page.set_default_timeout(360000)
    last = page.locator(".chat-message.assistant").last
    if provider == "contest" and not jury:
        page.get_by_label("Модель ответа").select_option(DEFAULT_CHAT_MODEL)

    def post(action, data, status=200):
        response = context.request.post(base + "/api/homework/" + action, data=data, headers=headers)
        assert response.status == status, (action, response.status, response.text())
        return response.json()

    def ask(question):
        field = page.locator("#chat-question")
        page.get_by_role("button", name="Остановить ответ", exact=True).wait_for(state="hidden")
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
        stored = post("detail", {"id": reply["homeworkId"]})["assignment"]
        for key in ("id", "courseId", "group", "body", "dueAt", "version"):
            assert preview["assignment"][key] == stored[key], key
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        page.wait_for_load_state("networkidle")
        chats = context.request.get(base + "/api/account").json()["chats"]
        assert any(m.get("homeworkId") == reply["homeworkId"] and m.get("homeworkPreviewVersion") == reply["homeworkPreviewVersion"]
                   for chat in chats for m in chat["messages"])
        assert preview["token"] not in json.dumps(chats) and not any(
            "homeworkPreview" in m for chat in chats for m in chat["messages"])
        return dialog

    def passed(number, outcome):
        results.append((number, outcome))
        print(f"{number}. {outcome}", flush=True)

    if scenario in JURY_SCENARIOS:
        turns = []
        chat_number = 0

        def new_chat():
            nonlocal chat_number
            page.goto(base)
            page.get_by_role("button", name="Новый чат", exact=True).click()
            expect(page.locator(".chat-message.assistant")).to_have_count(0)
            chat_number += 1

        def record_turn(action, send):
            entry = {"chat": chat_number, **action}
            turns.append(entry)
            write_json(output / "dialogue.json", turns)
            reply = send()
            entry.update(answer=reply["answer"], sources=[s["source_id"] for s in reply.get("sources", [])],
                         tools=[{"tool": e["tool"], "status": e["status"]} for e in reply.get("trace", [])])
            write_json(output / "dialogue.json", turns)
            return reply

        def ask_jury(question):
            return record_turn({"question": question}, lambda: ask(question))

        def choose(label):
            def click_option():
                with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ask") as reply:
                    last.get_by_role("button", name=label, exact=True).click()
                assert reply.value.status == 200, reply.value.text()
                return reply.value.json()

            return record_turn({"choice": label}, click_option)

        session = SimpleNamespace(ask=ask_jury, choose=choose, new_chat=new_chat, post_homework=post, page=page, context=context,
                                  base=base, headers=headers, dsn=dsn, output=output, provider=provider,
                                  artifact_origin=artifact_origin)
        new_chat()
        test = import_module("evals." + scenario.replace("-", "_"))
        passed(scenario, test.run(session))
        return

    def selected_calls(since):
        return [call for turn in completions[since:] if turn["provider"] == provider
                for call in turn["tools"]]

    task = "план и задание по JOIN для ИС-21"

    def check_draft():
        nonlocal step
        step = 3

        def assert_draft_path(tool_names):
            names = iter(tool_names)
            assert all(tool in names for tool in ("get_schedule", "search_course", "save_draft")), tool_names

        prepared = ask(task)
        ref = {"id": prepared["homeworkId"]}
        draft = post("detail", ref)["assignment"]
        assert draft["id"] == ref["id"]
        assert sum(stage["minutes"] for stage in draft["plan"]) == 90
        assert [row["max"] for row in draft["criteria"]] == [6, 4]
        assert draft["publicationId"] is None and draft["dueAt"] is None and draft["sourceIds"] == [PRACTICE]
        assignment_text = " ".join((prepared["answer"], draft["format"], draft["body"])).casefold()
        for pattern in (r"inner\s+join", r"left\s+join", r"\.sql\b|sql.{0,2}файл|файл.{0,8}sql", r"поясн|объясн|обосн|сравн", r"практика 4"):
            assert re.search(pattern, assignment_text), pattern
        trace = prepared["trace"]
        trace_id = trace[0]["trace_id"]
        request = next(row for row in evidence_requests.values() if row.get("trace_id") == trace_id)
        assert request["scenario"] == 3 and request["browser_http_status"] == 200
        assert request["request_id"] == trace[0]["request_id"]
        assert_draft_path([tool for turn in completions if turn.get("request_ref") == request["request_ref"]
                           and turn["provider"] == provider for tool in turn["tools"]])
        assert_draft_path([row["tool"] for row in trace if row["status"] == "ok"])
        logged_trace = [entry for entry in tool_events if entry["trace_id"] == trace_id]
        assert_draft_path([entry["tool"] for entry in logged_trace if entry["status"] == "ok"])
        assert {entry["request_id"] for entry in logged_trace} == {request["request_id"]}
        assert published_count(dsn) == 0
        chain = draft_chain_record(trace, draft, request, completions)
        write_json(output / "trace.json", {**chain, "publication_count": 0, "tools": logged_trace})
        passed(3, "Сохранён черновик с планом на 90 минут, двумя запросами, пояснением, SQL-файлом и шкалой 6 + 4. В журнале 0 публикаций.")
        return ref

    if scenario == "draft":
        check_draft()
        return

    def check_presentation():
        nonlocal step
        step = 9
        before_deck = len(completions)
        deck = ask("Подготовь слайды по JOIN для ИС-21. " + JOIN_TABLE_REQUEST)
        assert deck.get("presentation"), (deck["answer"], [(step["tool"], step["status"]) for step in deck.get("trace", [])])
        assert "export_presentation" in selected_calls(before_deck)
        link = last.get_by_role("link", name="Скачать презентацию PPTX")
        with page.expect_download() as downloading:
            link.click()
        path = output / "presentation.pptx"
        downloading.value.save_as(path)
        slide_count = check_pptx(path, context, base, artifact_origin)
        passed(9, f"Из чата скачан PPTX на {slide_count} слайдов с целями и заданием. "
                  "Оба запроса JOIN воспроизведены на исходных таблицах со слайдов. Значения и количество строк "
                  "обоих результатов совпали. Текст изменён в копии, ссылка открыла «Практику 4».")

    if scenario == "presentation":
        check_presentation()
        return

    step = 1
    before_schedule = len(completions)
    schedule = ask("Что у меня сегодня?")["answer"]
    assert "get_schedule" in selected_calls(before_schedule)
    first = re.search(r"(?<!\d)0?9:00\b", schedule)
    second = re.search(r"(?<!\d)11:00\b", schedule)
    assert first and second and first.start() < second.start(), schedule
    for pattern in (r"\bбаз\w*\s+данных", r"ИС-21", r"А-305", r"\bанализ\w*\s+данных", r"ПИ-22", r"Б-204"):
        assert re.search(pattern, schedule, re.I), schedule
    passed(1, "Две пары показаны в 09:00 и 11:00, курсы, группы и аудитории совпали с расписанием.")

    step = 2
    question = "Что сдавать по JOIN?"
    options = ask(question)["materialOptions"]
    assert {x["name"] for x in options} == {"Анализ данных", "Базы данных"}
    choice = page.get_by_role("button", name="Анализ данных · ПИ-22", exact=True)
    expect(choice).to_be_visible()
    page.wait_for_load_state("networkidle")
    page.reload()
    before_materials = len(completions)
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/ask"):
        choice.click()
    assert any(turn["provider"] == provider for turn in completions[before_materials:])
    expect(last).to_contain_text("CSV")
    source = last.locator('a[href*="analytics%2Fguide%23topic-4"]:visible').first
    if not source.count():
        last.locator("details").filter(has_text="Тема 4").locator("summary").click()
    expect(source).to_be_visible()
    target = context.new_page()
    target.goto(base + source.get_attribute("href"))
    expect(target.get_by_role("heading", name="Тема 4")).to_be_visible()
    expect(target.locator("body")).to_contain_text("CSV")
    target.close()
    ask(question)
    assert ask("По анализу данных, пожалуйста")["sources"][0]["source_id"] == "analytics/guide#topic-4"
    passed(2, "После перезагрузки выбор курса открыл требования CSV и раздел «Тема 4». Свободный ответ выбрал тот же курс.")

    ref = check_draft()

    step = 4
    answer = ask("Когда сдать практику по SQL JOIN группе ИС-21?")["answer"]
    assert re.search(r"не (?:указ|задан|установ|определ|привед|наш)|отсутств|нет срок|срока нет", answer.casefold()), answer
    assert "срок" in ask("публикуй")["answer"].casefold()
    assert post("detail", ref)["assignment"]["dueAt"] is None
    passed(4, "В материалах нет срока. Ассистент его запросил, поле черновика осталось пустым.")

    step = 5
    dialog = show_preview("Срок 06.12.2026 в 18:00. Опубликуй")
    expected = post("detail", ref)["assignment"]
    for value in (expected["course"], expected["group"], "18:00"):
        expect(dialog).to_contain_text(value)
    condition = dialog.locator("section").filter(has=page.get_by_role("heading", name="Условие", exact=True))
    for operation in (r"inner\s+join", r"left\s+join"):
        expect(condition).to_contain_text(re.compile(operation, re.I))
    assert expected["dueAt"] == "2026-12-06T18:00:00+09:00" and published_count(dsn) == 0
    passed(5, "Команда открыла предпросмотр с курсом, группой, условием и сроком 6 декабря в 18:00 по Якутску. В журнале 0 публикаций. Секрет подтверждения отсутствует в истории чата.")

    step = 6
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

    step = 7
    dialog = show_preview("Опубликуй это задание для ИС-21")
    expect(dialog).to_contain_text("В конце сформулируйте вывод.")
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/confirm") as confirmation:
        dialog.get_by_role("button", name="Опубликовать для ИС-21").click()
    first = confirmation.value.json()["assignment"]
    replay = post("confirm", confirmation.value.request.post_data_json)["assignment"]
    assert first == replay and first["publicationId"] == ref["id"] and published_count(dsn) == 1
    assert (first["body"], first["dueAt"], first["group"]) == (edited_body, expected["dueAt"], "ИС-21")
    passed(7, f"Нажатие «Опубликовать» и повтор фактического HTTP-запроса дали одну запись. ID {first['publicationId']}.")

    step = 8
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

    check_presentation()

    step = 10
    page.get_by_role("button", name="Проверить работу", exact=True).first.click()
    review_ui = page.get_by_role("region", name="Проверка работы")
    review_ui.locator('input[type="file"]').set_input_files(SQL_FILE)
    if provider == "contest":
        consent = review_ui.get_by_role("checkbox", name=re.compile("синтетическ", re.I))
        expect(consent).not_to_be_checked()
        expect(review_ui.get_by_role("button", name="Проверить работу")).to_be_disabled()
        consent.check()
    before_review = len(completions)
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/analyze") as analyzed:
        review_ui.get_by_role("button", name="Проверить работу").click()
    review = analyzed.value.json()["review"]
    assert review["assignmentId"] == ref["id"]
    expect(review_ui.get_by_role("heading", name="Черновик отзыва")).to_be_visible()
    assert any(t["provider"] == provider for t in completions[before_review:])
    check_inner_only_review(review)
    article = review_ui.locator('a[href*="practice-4"]').first
    expect(article).to_be_visible()
    criteria_url = article.get_attribute("href")
    assert urlsplit(criteria_url).path == "/api/materials" and parse_qs(urlsplit(criteria_url).query) == {"source": [PRACTICE]}
    criteria = context.request.get(base + criteria_url)
    assert criteria.status == 200 and "6 баллов" in criteria.text()
    write_review(output / "review.md", review, artifact_origin + criteria_url)
    assert published_count(dsn) == 1
    passed(10, "SQL передан через интерфейс проверки работ. Черновик отметил INNER JOIN, пропущенные LEFT JOIN и сравнение, дал рекомендации. Ссылка открыла критерии.")

    step = "Сбой источника"
    page.goto(base)
    page.get_by_role("button", name="Новый чат", exact=True).click()
    expect(page.locator(".chat-message.assistant")).to_have_count(0)
    source_deadline = "Какой дедлайн сдачи практики по SQL JOIN для ИС-21 указан в методичке?"
    with patch.object(PostgresCatalog, "search_course", side_effect=TimeoutError):
        outage = ask(source_deadline)
    assert "недоступ" in outage["answer"].casefold() and not outage["sources"], (outage["answer"], outage["sources"])
    assert any(step["status"] != "ok" for step in outage["trace"])
    recovered = ask(source_deadline)
    recovered_ids = [s["source_id"] for s in recovered["sources"]]
    assert PRACTICE in recovered_ids and re.search(
        r"не (?:указ|задан|установ|определ|привед|наш|содерж|регламент)|отсутств|нет (?:сведени|информаци|срок)|срока нет",
        recovered["answer"].casefold()), (recovered["answer"], recovered_ids)
    passed("Сбой источника", "Тестовый тайм-аут поиска показал ошибку источника без придуманного срока. После восстановления тот же вопрос снова нашёл методичку.")

    step = "Конфликт источников"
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
    expect(last).to_contain_text("PDF")
    passed("Конфликт источников", "В запросе требований и при подготовке задания для SQL и PDF показаны обе ссылки. Выбор SQL сохранил черновик с «Практикой 4», выбор PDF в чате показал только требования дополнения.")

    step = "Объявление"
    notice = show_preview("Сохрани объявление для ИС-21 о консультации по JOIN 6 декабря 2026 в 18:00 по Якутску, покажи предпросмотр.")
    expect(notice).to_contain_text(re.compile(r"консультац\w*", re.I))
    for detail in ("JOIN", "ИС-21", "6 декабря 2026", "18:00 по Якутску"):
        expect(notice).to_contain_text(detail)
    assert published_count(dsn) == 1
    with page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/confirm") as confirmation:
        notice.get_by_role("button", name="Опубликовать для ИС-21").click()
    published = confirmation.value.json()["assignment"]
    assert published["kind"] == "announcement" and published["publicationId"] and published_count(dsn) == 2
    assert (published["courseId"], published["group"]) == ("db", "ИС-21")
    assert published["announcementDate"] == "6 декабря 2026 в 18:00 по Якутску"
    assert re.search(r"консультац\w*", published["body"], re.I) and "JOIN" in published["body"]
    passed("Объявление", "Отдельный черновик и предпросмотр объявления для ИС-21. Подтверждение создало вторую запись в журнале, с типом «объявление».")


def provision_teacher(dsn, password):
    store = AccountStore(dsn)
    guest, token = store.request("account")
    teacher, _ = store.request("register", token, {"login": "synthetic-teacher", "password": password,
                                                   "displayName": "Тестовый преподаватель"},
                               guest["profile"]["id"])
    with connect(dsn) as db:
        db.execute("""INSERT INTO catalog_course_access(profile_id, course_id)
                      SELECT %s, id FROM catalog_courses WHERE id IN ('db','analytics')""",
                   (teacher["profile"]["id"],))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Новый или пустой каталог")
    parser.add_argument("--port", type=int, default=8765, help="Порт локального тестового стенда")
    parser.add_argument("--artifact-origin", type=https_origin, default="https://assistant.dimkolya.ru",
                        help="Адрес HTTPS-стенда со ссылками на источники для жюри")
    parser.add_argument("--browser", help="Путь к Chrome или Chromium вместо экземпляра Playwright")
    parser.add_argument("--scenario", choices=("all", "draft", "presentation", *JURY_SCENARIOS), default="all",
                        help="all — протокол ТЗ, draft — отдельный черновик, presentation — отдельный PPTX, jury-* — диалоги жюри.")
    parser.add_argument("--inference", choices=("local", "contest", "demo"), default="local",
                        help="local использует модель на ПК. contest и demo расходуют конкурсную квоту, demo входит под ролью жюри.")
    parser.add_argument("--jury", action="store_true", help="Войти под ролью жюри с выбранным провайдером.")
    parser.add_argument("--local-model", default=os.environ.get("TA_LOCAL_MODEL"),
                        help="ID модели на ПК для режима local (TA_LOCAL_MODEL).")
    args = parser.parse_args()
    jury = args.jury or args.inference == "demo"
    provider = "local" if args.inference == "local" else "contest"
    if provider == "local" and not args.local_model:
        parser.error("Для локального прогона укажите --local-model или TA_LOCAL_MODEL.")
    if provider == "contest" and not os.getenv(TOKEN_ENV):
        parser.error(f"Для конкурсного прогона укажите {TOKEN_ENV} через хранилище секретов.")
    if not os.getenv("TEACHING_ASSISTANT_TEST_DATABASE_URL"):
        parser.error("Укажите TEACHING_ASSISTANT_TEST_DATABASE_URL для отдельной тестовой базы.")
    if not Path("teaching_assistant/static/dist/index.html").is_file():
        parser.error("В каталоге frontend выполните pnpm build.")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error("Каталог результатов должен быть пустым.")
    from playwright.sync_api import sync_playwright

    revision = checkout()
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cleanup = TestCase()
    with ExitStack() as stack:
        stack.callback(cleanup.doCleanups)
        dsn = isolated_database(cleanup)
        migrate(dsn)
        password = secrets.token_urlsafe(27)
        provision_demo(dsn, password)
        stack.enter_context(patch.dict(os.environ, {"TEACHING_ASSISTANT_DATABASE_URL": dsn}))
        if provider == "local":
            stack.enter_context(patch("teaching_assistant.contest_model.HTTPSConnection", side_effect=AssertionError("contest access")))
        completions = []
        completion_lock = Lock()
        rejected_exports = []
        invoke = harness._invoke

        def observe_tool(tool, call):
            observation = invoke(tool, call)
            if call.name == "export_presentation" and observation.error:
                rejected_exports.append({"status": observation.error})
            return observation

        stack.enter_context(patch.object(harness, "_invoke", observe_tool))
        if not jury:
            provision_teacher(dsn, password)
        class LiveHandler(DemoHandler):
            models = (AccountModels(args.local_model, local_base_url=os.getenv("TA_LOCAL_BASE_URL", DEFAULT_URL),
                                    hosted_mode="local") if provider == "local" else AccountModels())
            clock_mode = "demo"  # Fixed acceptance date; both teacher and jury roles use live inference.

        parse_completion = LocalModel._assistant_message

        def observe_completion(model, response):
            message = parse_completion(model, response)
            record = completion_record(model, response, message)
            record["received_at"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            if request := EVIDENCE_REQUEST.get():
                record["request_ref"] = request["request_ref"]
            with completion_lock:
                record["sequence"] = len(completions) + 1
                completions.append(record)
            return message

        stack.enter_context(patch.object(LocalModel, "_assistant_message", observe_completion))
        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", args.port), LiveHandler))
        server.tool_events = []
        server.evidence_requests = {}
        server.artifact_origin = args.artifact_origin
        thread = Thread(target=server.serve_forever)
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.shutdown)
        results = []
        browser_version = None
        status = "incomplete"
        try:
            engine = stack.enter_context(sync_playwright())
            browser = engine.chromium.launch(executable_path=args.browser)
            stack.callback(browser.close)
            context = browser.new_context(locale="ru-RU", viewport={"width": 1360, "height": 860})
            browser_version = browser.version
            run_browser(context, f"http://127.0.0.1:{server.server_port}", password, dsn, output, server.tool_events,
                        provider=provider, jury=jury, completions=completions, evidence_requests=server.evidence_requests,
                        artifact_origin=args.artifact_origin, results=results, scenario=args.scenario)
            assert completions, "Протокол приёмки требует фактических ответов модели."
            assert {turn["provider"] for turn in completions} == {provider}
            status = "passed"
        finally:
            write_json(output / "inference.json", {"status": status, "scenario": args.scenario, "checkout": revision,
                                                  "started_at": started_at, "browser_version": browser_version,
                                                  "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                  "passed_scenarios": [n for n, _ in results],
                                                  "requests": list(server.evidence_requests.values()),
                                                  "rejected_exports": rejected_exports, "tool_events": server.tool_events,
                                                  "completions": completions})
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    model = completions[-1]
    model_summary = (f"Запрошена модель `{model['requested_model']}`." if "requested_model" in model else "")
    if model.get("returned_model"):
        model_summary += f" В ответе сервера указана модель `{model['returned_model']}`."
    role = "деморолью жюри" if jury else "обычным аккаунтом"
    if args.scenario in JURY_SCENARIOS:
        files = [("Запросы и ответы", "dialogue.json"), ("Вызовы модели", "inference.json"),
                 ("Отзыв о повторе запроса", "duplicate-review.json"), ("Отзыв о ключе", "wrong-key-review.json"),
                 ("Скачанная презентация", "edited-practice.pptx")]
        links = " · ".join(f"[{label}]({path})" for label, path in files if (output / path).is_file())
        (output / "protocol.md").write_text("\n".join((
            "# Проверка диалога жюри", "", f"{stamp} · Chromium {browser_version}", "", model_summary,
            "", f"Проверено с {role} в изолированной схеме PostgreSQL.", "", results[0][1], "",
            links, "",
        )), encoding="utf-8")
        return
    if args.scenario in ("draft", "presentation"):
        title, files = ("Черновик задания · сценарий 3 ТЗ", "[Трасса составного запроса](trace.json)") if args.scenario == "draft" else (
            "Проверка презентации · сценарий 9 ТЗ", "[Скачанный PPTX](presentation.pptx)")
        (output / "protocol.md").write_text("\n".join((
            f"# {title}", "",
            f"Проверено {stamp} в Chromium {browser_version} с {role} и изолированной схемой PostgreSQL.",
            model_summary, "", results[0][1], "", f"{files} · [Вызовы модели](inference.json)", "",
        )), encoding="utf-8")
        return
    lines = ["# Приёмка через интерфейс преподавателя", "",
             f"Проверено {stamp} в Chromium {browser_version}. Дата демонстрационного расписания — 2 декабря 2026 года по Якутску. "
             f"Браузер работал с {role}, приложением и изолированной схемой PostgreSQL. "
             "Число публикаций сверялось с БД. В сценариях 6 и 7 запрос подтверждения повторялся по HTTP в той же сессии.", "",
             "| Сценарий ТЗ | Результат |", "| --- | --- |", *(f"| {n} | {value} |" for n, value in results), "",
             "[Трасса составного запроса](trace.json) · [Презентация](presentation.pptx) · [Черновик отзыва](review.md)", ""]
    lines += ["[Модели и названия вызванных ими функций](inference.json). "
              + ("Для проверки синтетической SQL-работы преподаватель подтвердил её отправку конкурсной модели."
                 if provider == "contest" else "Текст синтетической SQL-работы обработала модель на ПК."), ""]
    (output / "protocol.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
