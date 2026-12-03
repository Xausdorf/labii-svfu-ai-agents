"""Веб-интерфейс ассистента преподавателя."""

import argparse
import json
import logging
import mimetypes
import os
import re
from collections import OrderedDict
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from html import escape
from http.cookies import CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore, Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import psycopg

from .account_http import check_origin, handle_account_request, https_origin, session_token, write_response
from .accounts import AccountError, AccountStore, _chat_id
from .announcement_agent import announcement_date, announcement_intent, announcement_reply
from .calendar_agent import calendar_mutation
from .chat_attachments import ChatAttachments
from .catalog_db import PostgresCatalog
from .contest_model import AccountModels, ContestHTTPError, ContestUnavailable
from .courses import CourseCatalog, YAKUTSK, course_tools, reference_time, schedule_end
from .db import connect, database_url
from .calendar_dates import calendar_date
from .demo import DEMO_DAY, lesson_slides
from .document_chat import discuss_attachment, pasted_table
from .edited_presentation import build_edited_presentation
from .harness import Call, Observation, ToolSpec, run
from .homework_agent import (PUBLISH, analyze, draft_reply, due_time_question, homework_intent,
                             publication_command_text, requested_due, wants_draft_publication, wants_publication)
from .homework_submissions import public_submit, public_view
from .local_model import DEFAULT_URL, LocalConnectionError, LocalModel, LocalModelError, LocalModelTimeout, is_presentation_request
from .memory_extraction import extract_memories
from .material_requests import submission_requirements
from .presentation import PRESENTATION_INSTRUCTIONS, material_url, presentation_tool
from .source_links import render_source_links
from .presentation_agent import presentation_turn
from .presentation_store import presentation_uuid
from .presentations import PresentationFormatError, generate_presentation
from .schedule_chat import CalendarDateQuestion, describe_schedule, named_groups, schedule_call
from .schedule_import import import_schedule, read_attachment


STATIC = Path(__file__).with_name("static") / "dist"
IMPORT_SLOTS = BoundedSemaphore(2)
EXPORT_SLOTS = BoundedSemaphore(2)
HOMEWORK_SLOTS = BoundedSemaphore(2)
SUBMISSION_SLOTS = BoundedSemaphore(12)
SUBMISSION_ROUTES = {"/api/submit/view": public_view, "/api/submit/work": public_submit}
SUBMISSION_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                     "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
logger = logging.getLogger(__name__)
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


class PresentationDownloads:
    """Bound in-memory exports to the originating session and one hour."""

    def __init__(self):
        self._files = OrderedDict()
        self._lock = Lock()

    def save(self, session, content, source_ids):
        key = uuid4().hex
        with self._lock:
            self._files[key] = monotonic() + 3600, session, content, tuple(source_ids)
            if len(self._files) > 64:
                self._files.popitem(last=False)
        return "/api/presentations/" + key

    def get(self, key, session):
        with self._lock:
            item = self._files.get(key)
            if item is None:
                return None
            expires_at, owner, content, source_ids = item
            if monotonic() >= expires_at:
                del self._files[key]
                return None
            return (content, source_ids) if owner == session else None


def selected_day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД.") from None


def observation_time(sent_at, received_at):
    # The browser retains the original timestamp on retry. Older clients omit it.
    if sent_at is None:
        return received_at
    latest = received_at + timedelta(minutes=2)
    if type(sent_at) is int and 0 < sent_at <= int(latest.timestamp() * 1000):
        return datetime.fromtimestamp(sent_at / 1000, timezone.utc)
    return None


def server_time(clock_mode: str) -> datetime:
    if clock_mode == "live":
        return datetime.now(YAKUTSK).replace(microsecond=0)
    if clock_mode == "demo":
        return reference_time(date.fromisoformat(DEMO_DAY))
    raise ValueError("Режим часов должен быть live или demo.")


def workspace(catalog: CourseCatalog, day: str | None = None, model: LocalModel | None = None, *, clock_mode: str = "demo") -> dict:
    now = server_time(clock_mode)
    selected = selected_day(day) if day is not None else now.date()
    day = selected.isoformat()
    return {
        "day": day,
        "now": (now if clock_mode == "live" else reference_time(selected)).isoformat(),
        "clockMode": clock_mode,
        "mode": "local" if model else "demo",
        "model": model.identifier if model else None,
        "supportEmail": os.environ.get("TEACHING_ASSISTANT_SUPPORT_EMAIL", "").strip(),
        "lessons": catalog.get_schedule(day=day),
        "courses": catalog.list_courses(),
        "materials": catalog.list_materials(),
    }


def calendar(catalog: CourseCatalog, query: dict[str, list[str]]) -> dict:
    starts = query.get("start", [])
    if len(starts) != 1 or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", starts[0]):
        raise ValueError("Укажите одну начальную дату в формате ГГГГ-ММ-ДД.")
    start = selected_day(starts[0])
    durations = query.get("days", ["7"])
    if durations not in (["1"], ["7"]):
        raise ValueError("Выберите период в 1 или 7 дней.")
    days = int(durations[0])
    end = schedule_end(start, days)
    filters = {}
    for key in ("course_id", "group"):
        if key in query:
            values = query[key]
            if len(values) != 1 or not values[0].strip():
                raise ValueError(f"Укажите одно непустое значение {key}.")
            filters[key] = values[0].strip()
    return {"start": start.isoformat(), "days": days, "timezone": "Asia/Yakutsk",
            "lessons": catalog.schedule_between(start, end, **filters)}


def chat_history(value: object) -> list[dict[str, str]]:
    if not isinstance(value, list) or len(value) > 6:
        raise ValueError("Передайте до шести предыдущих реплик.")
    result = []
    for message in value:
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            raise ValueError("В каждой реплике нужны только role и content.")
        role, content = message["role"], message["content"]
        if role not in ("user", "assistant") or not isinstance(content, str) or not 0 < len(content) <= 2000:
            raise ValueError("Допустимы реплики пользователя и ассистента длиной до 2000 символов.")
        result.append({"role": role, "content": content})
    if sum(len(message["content"]) for message in result) > 4000:
        raise ValueError("Сократите историю до 4000 символов.")
    return result


def ask(catalog: CourseCatalog, payload: dict, model: LocalModel | None = None, *, clock_mode: str = "demo",
        origin: str = "http://127.0.0.1", save_presentation=None, load_memories=None, load_material_course=None,
        select_model: Callable[[], LocalModel | None] | None = None, load_assignment=None) -> dict:
    question = payload.get("question")
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        raise ValueError("Введите вопрос длиной до 2000 символов.")
    group = payload.get("group")
    if group is not None and (not isinstance(group, str) or not group.strip()):
        raise ValueError("Укажите группу или оставьте выбор пустым.")
    question = question.strip()
    words = question.casefold().replace("‑", "-").replace("–", "-")
    now = server_time(clock_mode)
    day = selected_day(payload.get("day", now.date().isoformat()))
    anchor = reference_time(day, now)
    mentioned_groups = named_groups(words)
    if mentioned_groups:
        group = mentioned_groups[0] if len(mentioned_groups) == 1 else None
    history = chat_history(payload.get("history", []))
    try:
        requirements = submission_requirements(catalog, payload, question, history, day, origin, load_material_course)
        if requirements is not None:
            return requirements
        pending = calendar_mutation(question, day, catalog, model, history=history, group=payload.get("group"),
                                    now=anchor, select_model=select_model)
        if pending is not None:
            return pending
    except CalendarDateQuestion as exc:
        return {"answer": str(exc), "sources": [], "trace": [], "choices": [], "calendarClarification": True}
    deadline = bool(re.search(r"дедлайн|срок.{0,15}(сдач|практик|задан|работ)|когда сдат", words))
    material = bool(re.search(r"сда[втью]|материал|требован|критери|задани", words))
    slides = is_presentation_request(words)
    try:
        schedule = None if material or deadline or slides else schedule_call(words, day, group, catalog, now=anchor, history=history)
    except CalendarDateQuestion as exc:
        return {"answer": str(exc), "sources": [], "trace": [], "choices": [], "calendarClarification": True}
    if schedule is None and select_model is not None:
        model = select_model()
    if model:
        memories = load_memories(payload.get("subjectId")) if load_memories and not schedule else ()
        if not slides or save_presentation is None:
            context = {}
            if load_material_course and (material or deadline) and not group and not schedule and payload.get("subjectId"):
                material_course = load_material_course(payload["subjectId"])
                if material_course:
                    context["material_course"] = material_course
            result = model.ask(catalog, question, day.isoformat(), group, history, schedule=schedule, now=anchor,
                               memories=memories, **context)
            if not slides and schedule is None:
                result["answer"] = render_source_links(result["answer"], result.get("sources", ()), origin=origin)
            return result
        found, exports = {}, []

        def capture_sources(sources):
            found.update((item["source_id"], item) for item in sources)

        tool = presentation_tool(lambda: found.values(), origin,
                                 lambda content, ids: exports.append(save_presentation(content, ids)))
        tools = (*course_tools(catalog, on_search=capture_sources), tool)
        result = model.ask(catalog, question, day.isoformat(), group, history, now=anchor,
                           tools=tools, instructions=PRESENTATION_INSTRUCTIONS, memories=memories)
        if exports:
            result["presentation"] = exports[-1]
        return result
    if slides and save_presentation:
        context = None
        if re.search(r"\b(?:этой|этому|этого)\s+(?:практик|план|заняти|задани)", words):
            if load_assignment and payload.get("homeworkId"):
                context = load_assignment(payload["homeworkId"])
            if context is None:
                return {"answer": "Укажите тему и группу занятия для презентации.", "sources": []}
            group = group or context["group"]
        if not re.search(r"\bjoin\b", words + " " + (context["title"] + " " + context["body"] if context else ""), re.I):
            return {"answer": "В демоаккаунте можно подготовить слайды по практике SQL JOIN.", "sources": []}
        try:
            slide_day = calendar_date(words, day) or day
        except CalendarDateQuestion as exc:
            return {"answer": str(exc), "sources": []}
        return lesson_slides(catalog, question, slide_day.isoformat(), group, origin, save_presentation, context)
    if not schedule and "завтра" in words:
        if day == date.max:
            raise ValueError("Следующая дата выходит за пределы расписания.")
        day += timedelta(days=1)

    topic = "join" if re.search(r"\bjoin\b", words) else None
    if "агрегац" in words:
        topic = "агрегац"
    deadline_for_lesson = deadline and (topic or not re.search(r"\bпо (?!практике\b|заданию\b)", words))
    sources, trace, choices = [], [], []

    def next_step(_prompt: str, _specs: tuple[ToolSpec, ...], history: tuple[Observation, ...]):
        if not history:
            if schedule:
                return schedule
            if not ((topic and material) or deadline_for_lesson):
                return "Могу показать расписание на день или неделю, найти ближайшее занятие и проверить требования к практике по JOIN."
            args = {"day": day.isoformat()}
            if group:
                args["group"] = group.strip()
            return Call("get_schedule", args)

        last = history[-1]
        if last.error:
            return "Источник сейчас недоступен. Повторите запрос позже."
        if schedule:
            answer, groups = describe_schedule(schedule, last.value)
            choices.extend(groups)
            return answer
        if last.call.name == "get_schedule":
            rows = last.value
            candidates = [row for row in rows if topic is None or topic in row["topic"].casefold()]
            if not candidates:
                return f"На {day:%d.%m.%Y} подходящего занятия в расписании нет."
            if len(candidates) > 1:
                choices.extend(dict.fromkeys(row["group"] for row in candidates))
                return "Для какой группы найти требования? На эту дату подходят несколько занятий."
            lesson = candidates[0]
            return Call("search_course", {"course_id": lesson["course_id"], "query": lesson["topic"]})

        fragments = last.value
        if not fragments:
            return "В материалах этого курса сведений по теме не найдено."
        sources.extend({**item, "course_id": last.call.arguments["course_id"]} for item in fragments)
        if deadline:
            dated = [item for item in sources if re.search(r"дедлайн|срок|сдать до", item["text"].casefold())]
            if not dated:
                return "Срок сдачи в найденных материалах не указан. Его нужно уточнить у преподавателя."
            return "\n\n".join(item["text"] for item in dated)
        return "\n\n".join(item["text"] for item in fragments)

    answer = run(question, next_step, course_tools(catalog), on_trace=trace.append)
    return {"answer": answer, "sources": sources, "trace": trace, "choices": choices}


class Handler(BaseHTTPRequestHandler):
    ask_started: float | None = None
    models = AccountModels()
    clock_mode = "live"
    public_origin: str | None = None
    presentations = PresentationDownloads()
    generating_decks = set()
    deck_lock = Lock()

    def account_mode(self, catalog):
        profile = catalog.request_profile(self.headers.get("X-Account-Id"))
        if profile["guest"]:
            return "guest"
        return "demo" if profile["demo"] else self.models.mode

    def assign_model(self, payload):
        if isinstance(self.models, AccountModels):
            mode = self.account_mode(self.catalog())
            if mode == "guest":
                raise AccountError("Войдите в аккаунт, чтобы обратиться к ассистенту.", 401, "login_required")
            payload["model"] = "demo" if mode == "demo" else self.models.user_choice(payload.get("model"))
        elif "model" not in payload:
            payload["model"] = self.models.default.identifier if self.models.default else "demo"

    def request_clock(self, mode):
        return "demo" if isinstance(self.models, AccountModels) and mode == "demo" else self.clock_mode

    def run_presentation_turn(self, payload, *, use_saved_model=False):
        store = AccountStore(database_url())
        token, owner = session_token(self.headers), self.headers.get("X-Account-Id")
        payload = {**payload, "explicitModel": not use_saved_model}
        key = owner, presentation_uuid(payload.get("chatId"))
        with self.deck_lock:
            if key in self.generating_decks:
                raise AccountError("Презентация ещё готовится. Повторите запрос чуть позже.", 409, "presentation_busy")
            if len(self.generating_decks) >= 2:
                raise AccountError("Сейчас готовятся другие презентации. Повторите чуть позже.", 429)
            self.generating_decks.add(key)
        try:
            state, _ = store.request("begin_presentation_turn", token, payload, owner)
            if state["done"]:
                return {field: state[field] for field in ("chat", "presentation")}
            if use_saved_model and isinstance(self.models, AccountModels) and payload["model"] != "demo":
                payload["model"] = self.models.user_choice(state["chat"].get("modelId"))
            notes = self.read_memory(state["chat"]["subjectId"]) if payload["model"] != "demo" else ()
            slides, answer = presentation_turn(state, payload["question"].strip(), payload["model"], self.models, notes)
            result, _ = store.request("finish_presentation_turn", token, {**payload, "slides": slides, "answer": answer}, owner)
            return result
        finally:
            with self.deck_lock:
                self.generating_decks.discard(key)
    attachments = ChatAttachments()

    def catalog(self) -> PostgresCatalog:
        try:
            token = session_token(self.headers)
        except CookieError:
            token = None
        return PostgresCatalog(database_url(), token)

    def homework_action(self, action, payload):
        state, _ = AccountStore(database_url()).request(
            "homework_" + action, session_token(self.headers), payload, self.headers.get("X-Account-Id"))
        return state

    def homework_turn(self, catalog, payload, select_model):
        catalog.calendar_display_name(self.headers.get("X-Account-Id"))
        question = payload["question"]
        now = server_time(self.request_clock(payload["model"]))
        command = publication_command_text(question)
        if PUBLISH.match(command):
            if wants_publication(command):
                return self.preview_homework(payload.get("homeworkId"), question, now)
            return {"answer": "Откройте нужный черновик или напишите «Опубликуй это задание», чтобы проверить его перед публикацией.",
                    "sources": []}
        day = selected_day(payload.get("day", now.date().isoformat()))

        def preview(identifier, version):
            return self.preview_homework(identifier, question, now, version=version)

        requested_preview = preview if wants_draft_publication(question) else None
        if not HOMEWORK_SLOTS.acquire(blocking=False):
            raise AccountError("Сейчас готовятся другие задания. Повторите запрос чуть позже.", 429)
        try:
            return draft_reply(catalog, payload, select_model(), day.isoformat(),
                               lambda data: self.homework_action("generated", data)["assignment"], now=now, preview=requested_preview)
        finally:
            HOMEWORK_SLOTS.release()

    def preview_homework(self, identifier, question, now, *, version=None):
        reply = {"sources": []}
        if not identifier:
            return {**reply, "answer": "Сначала подготовьте в этом чате задание, которое нужно опубликовать."}
        try:
            due, date_only = requested_due(question, now.date())
            words = question.casefold()
            expected_kind = "announcement" if "объявлени" in words else "assignment" if re.search(r"задани|домашн|\bдз\b", words) else None
            state = self.homework_action("preview_chat", {
                "id": identifier, "groups": named_groups(question), "version": version,
                "dueAt": due, "requestedDueDate": date_only, "expectedKind": expected_kind,
                "announcementDate": announcement_date(question, now.date()),
            })
        except AccountError as error:
            if error.code not in {"homework_incomplete", "homework_due_required", "homework_group_mismatch", "homework_kind_mismatch"}:
                raise
            return {**reply, "answer": str(error), "homeworkId": identifier}
        draft = state["assignment"]
        reply.update(homeworkId=draft["id"], homeworkKind=draft.get("kind", "assignment"))
        if state.get("needsDueTime"):
            return {**reply, "answer": due_time_question(draft["requestedDueDate"])}
        if draft["publicationId"]:
            return {**reply, "answer": f"«{draft['title']}» уже опубликовано для {draft['group']}. ID: {draft['publicationId']}.",
                    "publicationId": draft["publicationId"]}
        return {**reply, "answer": f"Проверьте «{draft['title']}» для {draft['group']} в предпросмотре. "
                                   "Там можно подтвердить публикацию или вернуться к правкам.",
                "homeworkPreviewVersion": draft["version"], "homeworkPreview": state}

    def analyze_homework(self, payload):
        if isinstance(self.models, AccountModels):
            mode = self.account_mode(self.catalog())
            requested = payload.get("model", "demo")
            if requested != "demo" and (mode not in ("local", "mixed") or requested != self.models.default_id):
                raise AccountError("Для разбора файла выберите локальную модель или деморежим.", 422, "homework_model")
        draft = self.homework_action("detail", {"id": payload.get("id")})["assignment"]
        if draft.get("kind") == "announcement":
            raise AccountError("Объявления не принимают работы.", 422, "announcement_no_submissions")
        if type(payload.get("version")) is not int or draft["version"] != payload["version"]:
            raise AccountError("Задание изменилось. Откройте актуальную версию.", 409, "homework_conflict",
                               assignment=draft)
        if not HOMEWORK_SLOTS.acquire(blocking=False):
            raise AccountError("Сейчас проверяются другие работы. Повторите запрос чуть позже.", 429)
        try:
            model_id = payload.get("model", "demo")
            if not isinstance(model_id, str):
                raise AccountError("Проверьте выбранную модель.")
            model = self.models.select(model_id) if model_id != "demo" else None
            return {"review": analyze(draft, payload, model)}
        finally:
            HOMEWORK_SLOTS.release()

    def read_memory(self, subject_id):
        try:
            return self.catalog().memory_context(subject_id, expected_owner=self.headers["X-Account-Id"])
        except OSError:
            logger.warning("Automatic memory lookup unavailable")
            return ()

    def observe_turn(self, payload, model, received_at):
        if payload.get("group"):
            # A group choice resends the previous question to continue a tool lookup.
            return
        observed_at = observation_time(payload.get("sentAt"), received_at)
        if observed_at is None:
            return
        subject_id = payload.get("subjectId")
        observations = extract_memories(payload["question"], in_subject=subject_id is not None, model=model)
        if observations:
            data = {"observations": observations, "subjectId": subject_id, "observedAt": observed_at}
            try:
                AccountStore(database_url()).request("observe_memories", session_token(self.headers), data,
                                                     self.headers["X-Account-Id"])
            except (OSError, psycopg.Error):
                logger.warning("Automatic memory write unavailable")

    def ask_about_attachment(self, catalog, payload, model, pasted=None):
        question = payload.get("question", "")
        if pasted is not None:
            question = pasted[0]
        if not isinstance(question, str) or len(question) > 2000:
            raise ValueError("Введите вопрос длиной до 2000 символов.")
        history = chat_history(payload.get("history", []))
        question = question.strip()
        owner = self.headers.get("X-Account-Id")
        if not owner or catalog.token_hash is None:
            raise AccountError("Войдите в профиль, чтобы прикрепить файл.", 401, "session_expired")
        display_name = catalog.calendar_display_name(owner)
        chat_id = _chat_id(payload.get("chatId"))
        scope = catalog.token_hash, owner, chat_id
        if "attachment" in payload and "attachmentId" in payload:
            raise ValueError("Передайте новое вложение или ссылку на предыдущее.")
        if not IMPORT_SLOTS.acquire(blocking=False):
            raise AccountError("Сейчас разбираются другие файлы. Повторите чуть позже.", 429, "attachment_busy")
        try:
            if pasted is not None:
                key, doc = self.attachments.put(scope, "Таблица из сообщения", pasted[1])
            elif "attachment" in payload:
                upload = payload["attachment"]
                if not isinstance(upload, dict):
                    raise ValueError("Приложите файл.")
                rows = read_attachment(upload)
                key, doc = self.attachments.put(scope, upload["filename"], rows)
            else:
                key, doc = self.attachments.get(scope, payload["attachmentId"])
            if not doc.busy.acquire(blocking=False):
                raise AccountError("Дождитесь предыдущего ответа по этому файлу.", 409, "attachment_busy")
            try:
                if not doc.dialogue:
                    doc.dialogue.extend(history)
                day = server_time(self.request_clock(payload.get("model"))).date().isoformat()
                response = discuss_attachment(doc, question, display_name, model, day)
                if response is not None:
                    doc.remember(question, response["answer"])
                    response["attachmentId"] = key
                return response
            finally:
                doc.busy.release()
        finally:
            IMPORT_SLOTS.release()

    def parse_request(self) -> bool:
        self.ask_started = None
        if not super().parse_request():
            return False
        if self.command == "GET" and self.path == "/healthz":
            return True
        try:
            route = urlsplit(self.path).path
            if self.command == "POST" and route == "/api/ask":
                self.ask_started = monotonic()
            material_link = self.command == "GET" and route == "/api/materials"
            check_origin(self, self.public_origin, api=route.startswith("/api/") and not material_link)
        except AccountError as error:
            self.json_reply(error.status, {"error": str(error), "code": error.code})
            return False
        except ValueError:
            self.json_reply(400, {"error": "Проверьте адрес запроса."})
            return False
        return True

    def log_request(self, code="-", size="-"):
        if self.ask_started is None:
            super().log_request(code, size)
        else:
            self.log_message('"POST /api/ask %s" %s %s duration_ms=%d',
                             self.request_version, code, size, (monotonic() - self.ask_started) * 1000)

    def reply(self, status: int, content: bytes, content_type: str, *, attachment=None, student_page=False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        private = attachment or content_type.startswith(("application/json", "text/html"))
        self.send_header("Cache-Control", "no-store" if private else "no-cache")
        if student_page:
            self.send_header("Content-Security-Policy", SUBMISSION_POLICY)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        write_response(self, content)

    def json_reply(self, status: int, data: dict) -> None:
        trace = data.get("trace")
        if self.ask_started is not None and trace:
            request_id = trace[0].get("request_id") or uuid4().hex
            trace_id = trace[0].get("trace_id") or uuid4().hex
            for event in trace:
                event.setdefault("request_id", request_id)
                event.setdefault("trace_id", trace_id)
                self.log_message("request_id=%s trace_id=%s tool=%s status=%s",
                                 event["request_id"], event["trace_id"], event["tool"], event["status"])
        self.reply(status, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def serve_presentation(self, key):
        catalog = self.catalog()
        artifact = self.presentations.get(key, catalog.token_hash)
        if artifact is not None and (catalog.token_hash is None or catalog.has_active_session()):
            content, source_ids = artifact
            if catalog.has_visible_sources(source_ids):
                self.reply(200, content, PPTX_MIME, attachment="presentation.pptx")
                return
        self.json_reply(404, {"error": "Презентация недоступна. Создайте её заново в чате."})

    def serve_material(self, query):
        source = parse_qs(query).get("source", [])
        item = self.catalog().get_source(source[0]) if len(source) == 1 else None
        if item:
            title, section, text = (escape(item[key]) for key in ("document", "section", "text"))
            page = (f'<!doctype html><html lang="ru"><meta charset="utf-8">'
                    f'<meta name="viewport" content="width=device-width, initial-scale=1">'
                    f'<title>{section} — {title}</title>'
                    '<style>body{max-width:46rem;margin:3rem auto;padding:0 1rem;'
                    'font:1.125rem/1.65 system-ui;color:#142e2a}p{white-space:pre-wrap}</style>'
                    f'<main><header>{title}</header><h1>{section}</h1><p>{text}</p>'
                    '<a href="/">Открыть ассистента</a></main></html>')
            self.reply(200, page.encode("utf-8"), "text/html; charset=utf-8")
            return
        retry_link = ""
        if len(source) == 1:
            href = escape(material_url("", source[0]), quote=True)
            retry_link = f'<p><a href="{href}">Открыть раздел повторно</a></p>'
        page = ('<!doctype html><html lang="ru"><meta charset="utf-8">'
                '<title>Материал курса</title><main><h1>Материал курса недоступен</h1>'
                '<p><a href="/">Откройте ассистента и войдите в свой аккаунт</a>.</p>'
                f'{retry_link}</main></html>')
        self.reply(404, page.encode("utf-8"), "text/html; charset=utf-8")

    def do_GET(self) -> None:
        if self.path == "/healthz":
            self.json_reply(200, {"status": "ok"})
            return
        if handle_account_request(self, public_origin=self.public_origin):
            return
        url = urlsplit(self.path)
        download = re.fullmatch(r"/api/presentations/([a-f0-9]{32})", url.path)
        if download or url.path == "/api/materials":
            try:
                if download:
                    self.serve_presentation(download[1])
                else:
                    self.serve_material(url.query)
            except OSError:
                self.json_reply(503, {"error": "Учебные данные сейчас недоступны."})
            return
        if url.path == "/api/models" and not isinstance(self.models, AccountModels):
            self.json_reply(200, self.models.options())
            return
        if url.path in ("/api/workspace", "/api/calendar", "/api/models"):
            try:
                query = parse_qs(url.query, keep_blank_values=True)
                catalog = self.catalog()
                if url.path == "/api/calendar":
                    result = calendar(catalog, query)
                else:
                    day = query.get("day", [None])[0]
                    if isinstance(self.models, AccountModels):
                        mode = self.account_mode(catalog)
                        identifier = None if mode in ("guest", "demo") else self.models.default_id
                        if url.path == "/api/models":
                            result = self.models.options(mode)
                        else:
                            result = workspace(catalog, day, clock_mode=self.request_clock(mode))
                            result.update(mode=mode, model=identifier)
                    else:
                        result = workspace(catalog, day, self.models.default, clock_mode=self.clock_mode)
                self.json_reply(200, result)
            except AccountError as error:
                self.json_reply(error.status, {"error": str(error), "code": error.code})
            except ValueError as error:
                self.json_reply(400, {"error": str(error)})
            except (OSError, psycopg.Error):
                self.json_reply(503, {"error": "Учебные данные сейчас недоступны."})
            return
        if (url.path in ("/", "/submit/", "/hero.webp", "/licenses/google-sans.txt", "/licenses/google-sans-flex.txt")
                or re.fullmatch(r"/assets/[\w.-]+\.(?:js|css|woff2?|ttf|png|webp|svg)", url.path)):
            pages = {"/": "index.html", "/submit/": "submit/index.html"}
            filename = pages.get(url.path, url.path[1:])
            try:
                content = (STATIC / filename).read_bytes()
            except FileNotFoundError:
                if url.path in pages:
                    self.reply(503, "Соберите интерфейс из папки frontend командами pnpm install --frozen-lockfile и pnpm build.".encode("utf-8"),
                               "text/plain; charset=utf-8")
                    return
            else:
                mime = "text/javascript" if filename.endswith(".js") else mimetypes.guess_type(filename)[0]
                self.reply(200, content, mime or "application/octet-stream", student_page=url.path == "/submit/")
                return
        self.json_reply(404, {"error": "Страница не найдена."})

    def do_POST(self) -> None:
        if handle_account_request(self, public_origin=self.public_origin, presentation_model=self.assign_model):
            return
        path = urlsplit(self.path).path
        submission = SUBMISSION_ROUTES.get(path)
        importing = path == "/api/calendar/import"
        exporting = path == "/api/presentations/export"
        if not submission and not importing and not exporting and path not in (
            "/api/ask", "/api/presentations/generate", "/api/presentation-chats/turn", "/api/homework/analyze",
        ):
            self.json_reply(404, {"error": "Страница не найдена."})
            return
        if self.headers.get_content_type() != "application/json":
            self.json_reply(415, {"error": "Ожидается запрос в формате JSON."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            limit = {"/api/calendar/import": 1450000, "/api/ask": 1450000,
                     "/api/presentations/export": 512 * 1024, "/api/homework/analyze": 128 * 1024,
                     "/api/submit/view": 1024, "/api/submit/work": 128 * 1024}.get(path, 16384)
            if not 0 < size <= limit:
                self.json_reply(413, {"error": "Проверьте размер запроса."})
                return
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("Ожидается объект JSON.")
            if submission:
                if not SUBMISSION_SLOTS.acquire(blocking=False):
                    raise AccountError("Сейчас принимается много работ. Повторите отправку чуть позже.", 429)
                try:
                    with connect(database_url()) as db:
                        result = submission(db, payload)
                finally:
                    SUBMISSION_SLOTS.release()
                self.json_reply(200, result)
                return
            if path == "/api/homework/analyze":
                self.json_reply(200, self.analyze_homework(payload))
                return
            use_saved_model = "model" not in payload
            if not exporting:
                self.assign_model(payload)
            if importing:
                display_name = self.catalog().calendar_display_name(self.headers.get("X-Account-Id"))
                if not IMPORT_SLOTS.acquire(blocking=False):
                    self.json_reply(429, {"error": "Сейчас разбираются другие расписания. Повторите чуть позже."})
                    return
                try:
                    model = self.models.select(payload["model"])
                    result = import_schedule(payload, display_name=display_name, model=model)
                finally:
                    IMPORT_SLOTS.release()
                self.json_reply(200, result)
                return
            if path == "/api/presentation-chats/turn":
                self.json_reply(200, self.run_presentation_turn(payload, use_saved_model=use_saved_model))
                return
            if exporting:
                if not self.catalog().has_active_session():
                    raise AccountError("Откройте презентацию в текущем профиле.", 401, "session_expired")
                if not EXPORT_SLOTS.acquire(blocking=False):
                    self.json_reply(429, {"error": "Сейчас скачивают другие презентации. Повторите чуть позже."})
                    return
                try:
                    content = build_edited_presentation(payload)
                finally:
                    EXPORT_SLOTS.release()
                self.reply(200, content, PPTX_MIME, attachment="presentation.pptx")
                return
            load_memories = self.read_memory if self.headers.get("X-Account-Id") else None
            if path == "/api/presentations/generate":
                subject_id = payload.pop("subjectId", None)
                memories = load_memories(subject_id) if load_memories and payload.get("model") != "demo" else ()
                self.json_reply(200, generate_presentation(payload, self.models, memories=memories))
                return
            received_at = datetime.now(timezone.utc)
            model = None

            def select_model():
                nonlocal model
                if model is None and payload["model"] != "demo":
                    model = self.models.select(payload["model"])
                return model

            catalog = self.catalog()
            has_attachment = "attachment" in payload or "attachmentId" in payload
            pasted = None
            if not has_attachment and payload["model"] != "demo" and payload.get("chatId") and self.headers.get("X-Account-Id"):
                pasted = pasted_table(payload.get("question"))
            if has_attachment or pasted is not None:
                select_model()
                result = self.ask_about_attachment(catalog, payload, model, pasted)
                if result is not None:
                    self.json_reply(200, result)
                    return
            elif size > 16384:
                self.json_reply(413, {"error": "Проверьте размер запроса."})
                return
            if not has_attachment and pasted is None and self.headers.get("X-Account-Id") and announcement_intent(payload.get("question")):
                catalog.calendar_display_name(self.headers.get("X-Account-Id"))
                if not HOMEWORK_SLOTS.acquire(blocking=False):
                    raise AccountError("Сейчас готовятся другие материалы. Повторите запрос чуть позже.", 429)
                try:
                    result = announcement_reply(catalog, payload, select_model,
                                                lambda data: self.homework_action("generated", data)["assignment"],
                                                preview=lambda data: self.homework_action("preview", data),
                                                today=server_time(self.request_clock(payload["model"])).date())
                finally:
                    HOMEWORK_SLOTS.release()
                self.json_reply(200, result)
                return
            if not has_attachment and pasted is None and self.headers.get("X-Account-Id") and homework_intent(
                payload.get("question"), payload.get("homeworkId"),
            ):
                self.json_reply(200, self.homework_turn(catalog, payload, select_model))
                return
            origin = self.public_origin or "http://" + self.headers.get("Host", "127.0.0.1")
            result = ask(catalog, payload, model, clock_mode=self.request_clock(payload["model"]), origin=origin,
                         load_assignment=lambda key: self.homework_action("detail", {"id": key})["assignment"],
                         select_model=None if has_attachment or pasted is not None else select_model,
                         load_memories=load_memories, load_material_course=getattr(catalog, "subject_material_course", None),
                         save_presentation=lambda content, ids: self.presentations.save(
                             catalog.token_hash, content, ids))
            if load_memories and not (result.get("calendarChanges") or result.get("calendarClarification")):
                self.observe_turn(payload, model, received_at)
            self.json_reply(200, result)
        except AccountError as error:
            self.json_reply(error.status, {"error": str(error), "code": error.code, **error.details})
        except PresentationFormatError as error:
            self.json_reply(502, {"error": str(error)})
        except ContestUnavailable as error:
            self.json_reply(503, {"error": str(error), "code": "model_unavailable"})
        except ContestHTTPError as error:
            if error.status in (401, 403):
                self.json_reply(503, {"error": "Шлюз отказал приложению в доступе к модели. Сообщите администратору."})
            elif error.status in (400, 422):
                self.json_reply(502, {"error": "Шлюз отклонил параметры запроса к модели. Сообщите администратору."})
            elif error.status == 404:
                self.json_reply(503, {"error": "Выбранная модель недоступна. Попробуйте другую модель.",
                                      "code": "provider_unavailable"})
            elif error.status == 429:
                self.json_reply(429, {"error": "Достигнут лимит конкурсного API. Попробуйте позже."})
            elif 500 <= error.status < 600:
                self.json_reply(503, {"error": "Сбой на стороне конкурсного API. Повторите запрос позже.",
                                      "code": "provider_unavailable"})
            else:
                self.json_reply(502, {"error": "Конкурсный API не смог обработать запрос."})
        except LocalModelTimeout as error:
            self.json_reply(504, {"error": str(error), "code": "model_timeout"})
        except TimeoutError:
            self.json_reply(504, {"error": "Ответ ассистента занял слишком много времени. Повторите запрос."})
        except LocalConnectionError as error:
            message = "Локальная модель на ПК недоступна. Проверьте подключение и повторите запрос." if self.public_origin else str(error)
            self.json_reply(503, {"error": message, "code": "provider_unavailable"})
        except LocalModelError as error:
            self.json_reply(502, {"error": "Не удалось получить ответ модели. Повторите запрос." if self.public_origin else str(error)})
        except (OSError, psycopg.Error):
            self.json_reply(503, {"error": "Учебные данные сейчас недоступны."})
        except (CookieError, json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            self.json_reply(400, {"error": "Проверьте формат JSON."})
        except ValueError as error:
            self.json_reply(400, {"error": str(error)})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--public-origin", metavar="HTTPS_ORIGIN",
                        help="внешний HTTPS-адрес интерфейса за прокси, который сохраняет Host")
    parser.add_argument("--clock", choices=("demo", "live"),
                        help="demo — 02.12.2026 в 08:00, live — текущие дата и время Якутска")
    parser.add_argument("--local-model", metavar="ID", help="идентификатор модели в LM Studio")
    parser.add_argument("--local-base-url", help="локальный адрес API LM Studio, включая /v1")
    args = parser.parse_args()
    try:
        Handler.public_origin = https_origin(args.public_origin) if args.public_origin is not None else None
        Handler.models = AccountModels.configured(None if Handler.public_origin else args.local_model,
                                                  args.local_base_url or DEFAULT_URL)
        Handler.clock_mode = args.clock or "live"
    except ValueError as error:
        parser.error(str(error))
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
