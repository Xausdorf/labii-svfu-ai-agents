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

from .account_http import (check_origin, handle_account_request, https_origin, request_with_publication_audit,
                           session_token, write_response)
from .accounts import AccountError, AccountStore, _chat_id
from .announcement_agent import announcement_date, announcement_intent, announcement_reply
from .calendar_agent import calendar_mutation
from .chat_attachments import ChatAttachments
from .catalog_db import PostgresCatalog
from .contest_model import AccountModels, ContestHTTPError, ContestUnavailable
from .courses import NUMBERED_LESSON, CourseCatalog, YAKUTSK, course_tools, reference_time, schedule_end
from .db import connect, database_url
from .demo import DEMO_DAY
from .document_chat import HomeworkLookup, discuss_attachment, pasted_table, review_request
from .edited_presentation import build_edited_presentation
from .homework_agent import (PUBLISH, analyze, draft_for_deadline, draft_reply, due_summary, due_time_question, homework_intent,
                             publication_command_text, requested_due, wants_draft_publication, wants_publication)
from .homework_commands import deadline_command
from .homework_target import resolve_draft_target
from .homework_submissions import public_submit, public_view
from .local_model import DEFAULT_URL, LocalConnectionError, LocalModel, LocalModelError, LocalModelTimeout, is_presentation_request
from .tool_journal import journal_tool_calls
from .memory_extraction import extract_memories
from .material_requests import CHOOSE_COURSE, conflict_reply, submission_requirements
from .presentation import (PRESENTATION_INSTRUCTIONS, PRESENTATION_MATERIAL_REFERENCE, PRESENTATION_PLAN_REFERENCE,
                           material_url, presentation_tool)
from .source_links import render_source_links
from .presentation_agent import presentation_materials, presentation_turn
from .presentation_store import presentation_uuid
from .presentations import MAX_BRIEF, PresentationFormatError, draft_presentation, generate_presentation, valid_text
from .schedule_chat import (LESSON_REFERENCE, CalendarDateQuestion, CourseScopeError, ScheduleChoiceRequired, canonical_choice,
                            check_course_scope, course_filter, course_options, named_course_ids, named_groups,
                            referenced_lesson, schedule_call, subject_scope, visible_group_codes)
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
PRESENTATION_COURSE_REFERENCE = re.compile(
    r"\b(?:к|для|по|из|на основе)\s+"
    r"(?:(?:ближайш|следующ|сегодняшн|завтрашн|моей|моему|нашей|нашему)\w*\s+)?"
    r"(?:пар[еуы]|заняти[еяю]|практик[еи]|урок[ауе]|задани[яю]|план[ауе]\s+занятия|"
    r"курс[ауе]|групп[еуы]|дисциплин[еы]|предмет[ауе]|методичк[еи]|"
    r"материал(?:ам|ов)\s+(?:курс|заняти|предмет)\w*)\b"
)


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
        "mode": "local",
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
    if "end" in query:
        ends = query["end"]
        if "days" in query or len(ends) != 1 or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", ends[0]):
            raise ValueError("Укажите одну конечную дату вместо количества дней.")
        days = (selected_day(ends[0]) - start).days + 1
    else:
        durations = query.get("days", ["7"])
        if len(durations) != 1 or not re.fullmatch(r"[0-9]{1,3}", durations[0]):
            raise ValueError("Укажите число дней в периоде.")
        days = int(durations[0])
    end = schedule_end(start, days)
    filters = {}
    for key in ("course_id", "group"):
        if key in query:
            values = query[key]
            if len(values) != 1 or not values[0].strip():
                raise ValueError(f"Укажите одно непустое значение {key}.")
            filters[key] = values[0].strip()
    return {"start": start.isoformat(), "end": end.isoformat(), "days": days, "timezone": "Asia/Yakutsk",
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
        origin: str = "http://127.0.0.1", save_presentation=None, load_memories=None,
        select_model: Callable[[], LocalModel | None] | None = None, load_assignment=None) -> dict:
    question = payload.get("question")
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        raise ValueError("Введите вопрос длиной до 2000 символов.")
    group = payload.get("group")
    if group is not None and (not isinstance(group, str) or not group.strip()):
        raise ValueError("Укажите группу или оставьте выбор пустым.")
    question = question.strip()
    choice = payload.get("scheduleChoice")
    if choice is not None and (not isinstance(choice, dict) or set(choice) - {"courseId", "lessonId"}
            or "courseId" not in choice or any(not isinstance(value, str) or not value.strip() or len(value) > 256
                                              for value in choice.values())):
        raise ValueError("Выберите вариант расписания из списка.")
    words = question.casefold().replace("‑", "-").replace("–", "-")
    slides = is_presentation_request(words)
    deadline = bool(re.search(r"дедлайн|срок.{0,15}(сдач|практик|задан|работ)|како[йв] срок|когда сдат", words))
    material = bool(re.search(r"сда[втью]|материал|требован|критери|задани", words))
    now = server_time(clock_mode)
    day = selected_day(payload.get("day", now.date().isoformat()))
    anchor = reference_time(day, now)
    mentioned_groups = (visible_group_codes(words, catalog) if slides and save_presentation and not re.search(r"\bгрупп[ыае]\b", words)
                        else named_groups(words))
    if mentioned_groups:
        group = mentioned_groups[0] if len(mentioned_groups) == 1 else None
    history = chat_history(payload.get("history", []))
    lesson_reference = bool(LESSON_REFERENCE.search(words))
    grounded_slides = slides and bool(group or mentioned_groups or choice or lesson_reference
                                     or (history and PRESENTATION_PLAN_REFERENCE.search(words))
                                     or NUMBERED_LESSON.search(words) or PRESENTATION_COURSE_REFERENCE.search(words)
                                     or (payload.get("subjectId") is not None and PRESENTATION_MATERIAL_REFERENCE.search(words)))
    try:
        active_course = subject_scope(catalog, payload.get("subjectId"))
        if choice:
            choice = {**choice, "courseId": canonical_choice(catalog, choice["courseId"])}
        course_scope = active_course
        if material or deadline or grounded_slides or payload.get("materialCourse"):
            courses = catalog.list_courses()
            course_ids = named_course_ids(words, courses)
            selected = choice["courseId"] if choice else canonical_choice(catalog, payload.get("materialCourse"))
            unknown = course_filter(words, courses) if not course_ids else None
            check_course_scope(active_course, course_ids or ({unknown} if unknown else set()), selected)
            if unknown and not active_course and re.search(r"\b(?:курсу|курса|дисциплине|предмету)\s+", words):
                raise CourseScopeError("Указанный курс недоступен. Уточните название курса.")
            if selected is not None and (not isinstance(selected, str) or not any(row["id"] == selected for row in courses)
                                         or (course_ids and selected not in course_ids)):
                raise CourseScopeError("Выбранный курс не относится к запросу. Уточните курс.")
            if not course_scope:
                if len(course_ids) > 1 and group:
                    compatible = {row["id"] for row in courses if row["id"] in course_ids
                                  and row["group"].casefold() == group.casefold()}
                    course_ids = compatible or course_ids
                if len(course_ids) > 1 and not selected:
                    raise ScheduleChoiceRequired(course_options(courses, course_ids), "Для какого курса выполнить запрос?")
                textual_choice = history and history[-1]["role"] == "assistant" and history[-1]["content"].startswith(CHOOSE_COURSE)
                course_scope = selected or (next(iter(course_ids), None) if not textual_choice or grounded_slides else None)
            scoped_groups = mentioned_groups or ((group,) if group else ())
            if course_scope and scoped_groups and not all(
                    any(row["id"] == course_scope and row["group"].casefold() == mentioned.casefold() for row in courses)
                    for mentioned in scoped_groups):
                raise CourseScopeError("У выбранного курса нет указанной группы. Уточните курс и группу.")
        recent_lesson = None
        if grounded_slides and lesson_reference and payload.get("scheduleLesson") is not None:
            recent_lesson = referenced_lesson(catalog, payload["scheduleLesson"])
            check_course_scope(course_scope, set(), recent_lesson["course_id"])
            if ((group and group.casefold() != recent_lesson["group"].casefold())
                    or (choice and choice.get("lessonId") not in (None, recent_lesson["id"]))):
                raise CourseScopeError("Выбранное занятие не совпадает с запросом. Уточните занятие для презентации.")
            course_scope = recent_lesson["course_id"]
            group = recent_lesson["group"] or None
        requirements = submission_requirements(catalog, payload, question, history, day, origin, course_scope=course_scope,
                                               select_model=select_model or (lambda: model))
        if requirements is not None:
            return requirements
        pending = calendar_mutation(question, day, catalog, model, history=history, group=payload.get("group"),
                                    now=anchor, select_model=select_model, active_course=active_course)
        if pending is not None:
            return pending
    except CourseScopeError as exc:
        return {"answer": str(exc), "sources": [], "trace": [], "choices": []}
    except ScheduleChoiceRequired as exc:
        return {"answer": str(exc), "sources": [], "trace": [], "choices": [], "scheduleOptions": exc.options}
    except CalendarDateQuestion as exc:
        return {"answer": str(exc), "sources": [], "trace": [], "choices": [], "calendarClarification": True}
    except OSError:
        return {"answer": "Источники расписания и материалов сейчас недоступны. Повторите запрос позже.",
                "sources": [], "trace": [], "choices": []}
    try:
        schedule = None if material or deadline or slides else schedule_call(words, day, group, catalog, now=anchor,
                                                                             history=history, choice=choice,
                                                                             active_course=active_course)
    except CourseScopeError as exc:
        return {"answer": str(exc), "sources": [], "trace": [], "choices": []}
    except ScheduleChoiceRequired as exc:
        return {"answer": str(exc), "sources": [], "trace": [], "choices": [], "scheduleOptions": exc.options}
    except CalendarDateQuestion as exc:
        return {"answer": str(exc), "sources": [], "trace": [], "choices": [], "calendarClarification": True}
    except OSError:
        return {"answer": "Источник расписания сейчас недоступен. Повторите запрос позже.",
                "sources": [], "trace": [], "choices": []}
    if select_model is not None:
        model = select_model()
    if model is None:
        raise LocalModelError("Для ответа подключите GigaChat и повторите запрос.")
    memories = load_memories(payload.get("subjectId")) if load_memories and not schedule else ()
    if not slides or save_presentation is None:
        context = {}
        if schedule and choice and choice.get("lessonId"):
            context["schedule_choice"] = choice
        if course_scope:
            context["material_course"] = course_scope
        result = model.ask(catalog, question, day.isoformat(), group, history, schedule=schedule, now=anchor,
                           memories=memories, **context)
        if not slides and schedule is None:
            sources = result.get("sources", ())
            conflict = conflict_reply(result, question, sources, day, model=model, origin=origin) if material or deadline else None
            result["answer"] = conflict or render_source_links(result["answer"], sources, origin=origin)
        return result
    if not grounded_slides:
        draft = draft_presentation(model, question, memories=memories, history=history)
        content = build_edited_presentation({"theme": "cobalt", "slides": draft["slides"]})
        return {"answer": f"Готова презентация «{draft['title']}».", "sources": [], "trace": [], "choices": [],
                "presentation": save_presentation(content, [])}

    found, exports = {}, []

    def capture_sources(sources):
        found.update((item["source_id"], item) for item in sources)

    context = {"material_course": course_scope} if course_scope else {}
    if course_scope and not (group or lesson_reference or NUMBERED_LESSON.search(words)
                             or (choice and choice.get("lessonId"))) and PRESENTATION_MATERIAL_REFERENCE.search(words):
        context["presentation_material"] = True
    if choice and choice.get("lessonId"):
        context["schedule_choice"] = choice
    if recent_lesson:
        context["schedule_choice"] = {"lessonId": recent_lesson["id"], "courseId": recent_lesson["course_id"],
                                      "day": recent_lesson["start"][:10]}
    if load_assignment and payload.get("homeworkId") and lesson_reference:
        draft = load_assignment(payload["homeworkId"])
        if draft and course_scope and draft["courseId"] != course_scope and not recent_lesson:
            return {"answer": "Выбранное задание относится к другому курсу. Уточните предмет и задание для презентации.",
                    "sources": [], "trace": [], "choices": []}
        if (draft and (not group or group.casefold() == draft["group"].casefold())
                and (not recent_lesson or (recent_lesson["id"] == draft.get("lessonId")
                                           and recent_lesson["course_id"] == draft["courseId"]))):
            context["lesson_draft"] = {key: draft[key] for key in ("courseId", "group", "title", "body", "format", "criteria",
                                                                   "plan", "learningOutcomes", "sourceIds") if key in draft}
    tool = presentation_tool(lambda: found.values(), origin,
                             lambda content, ids: exports.append(save_presentation(content, ids)))
    tools = (*course_tools(catalog, on_search=capture_sources), tool)
    result = model.ask(catalog, question, day.isoformat(), group, history, now=anchor,
                       tools=tools, instructions=PRESENTATION_INSTRUCTIONS, memories=memories, **context)
    if exports:
        result["presentation"] = exports[-1]
    return result


class Handler(BaseHTTPRequestHandler):
    ask_started: float | None = None
    jury_request = False
    models = AccountModels()
    clock_mode = "live"
    registration_open = False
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
        self.jury_request = False
        if isinstance(self.models, AccountModels):
            mode = self.account_mode(self.catalog())
            if mode == "guest":
                raise AccountError("Войдите в аккаунт, чтобы обратиться к ассистенту.", 401, "login_required")
            self.jury_request = mode == "demo"
            payload["model"] = self.models.default_id if self.jury_request else self.models.user_choice(payload.get("model"))
        elif "model" not in payload:
            payload["model"] = self.models.options()["defaultId"]

    def source_origin(self):
        return self.public_origin or "http://" + self.headers.get("Host", "127.0.0.1")

    def request_clock(self):
        return "demo" if self.jury_request else self.clock_mode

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
            if use_saved_model and isinstance(self.models, AccountModels) and not self.jury_request:
                payload["model"] = self.models.user_choice(state["chat"].get("modelId"))
            notes = self.read_memory(state["chat"]["subjectId"])
            slides, answer = presentation_turn(state, payload["question"].strip(), payload["model"], self.models, notes,
                                               catalog=self.catalog())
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
        state, _ = request_with_publication_audit(
            AccountStore(database_url()), "homework_" + action, session_token(self.headers),
            payload, self.headers.get("X-Account-Id"), self.log_message)
        return state

    def homework_turn(self, catalog, payload, select_model):
        catalog.calendar_display_name(self.headers.get("X-Account-Id"))
        question = payload["question"]
        now = server_time(self.request_clock())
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
            dialogue = chat_history(payload.get("history", [])) if payload.get("scheduleLesson") else ()
            return draft_reply(catalog, payload, select_model(), day.isoformat(),
                               lambda data: self.homework_action("generated", data)["assignment"],
                               now=now, preview=requested_preview, dialogue=dialogue)
        finally:
            HOMEWORK_SLOTS.release()

    def homework_deadline_turn(self, catalog, payload, command, select_model):
        catalog.calendar_display_name(self.headers.get("X-Account-Id"))
        question = payload["question"]
        now = server_time(self.request_clock())
        identifier, version = payload.get("homeworkId"), payload.get("homeworkVersion")
        # Older clients may send a draft from earlier in the chat after reviewing a different assignment.
        if payload.get("chatId") and payload.get("attachmentId"):
            scope = catalog.token_hash, self.headers.get("X-Account-Id"), _chat_id(payload["chatId"])
            review = self.attachments.review_context(scope, payload["attachmentId"])
            if review.get("attachmentExpired"):
                # With no selected assignment, cited course material can still resolve a new draft.
                if identifier or not payload.get("materialContext"):
                    payload = {**payload, "homeworkReviewUnbound": True}
            elif review.get("homeworkReviewUnbound"):
                payload = {**payload, "homeworkReviewUnbound": True}
            elif review and (review["homeworkId"] != identifier or version is None):
                identifier, version = review["homeworkId"], review["homeworkVersion"]
        if payload.get("homeworkReviewUnbound") is True:
            identifier = version = None
        draft = None
        if identifier and payload.get("homeworkChoice") is None and payload.get("subjectId") is not None:
            try:
                active_course = subject_scope(catalog, payload["subjectId"])
                courses = catalog.list_courses()
                words = question.casefold()
                course_ids = named_course_ids(words, courses)
                if not course_ids and (unknown := course_filter(words, courses)):
                    course_ids = {unknown}
                check_course_scope(active_course, course_ids)
                draft = self.homework_action("detail", {"id": identifier})["assignment"]
                check_course_scope(active_course, course_ids, draft["courseId"])
            except CourseScopeError as error:
                return {"answer": str(error), "sources": [], "choices": []}
        creating = None
        if not identifier or payload.get("homeworkChoice") is not None:
            target, result = resolve_draft_target(catalog, payload, self.homework_action,
                                                  kind="announcement" if "объявлени" in question.casefold() else "assignment")
            if target:
                identifier, version = target["id"], target["version"]
            else:
                creating = result.pop("newDraftContext", None)
                if creating is None:
                    return result
        prompt = payload.get("homeworkDeadlinePrompt")
        pending_date = None
        if identifier and command and prompt in ("save", "preview"):
            draft = draft or self.homework_action("detail", {"id": identifier})["assignment"]
            pending_date = draft.get("requestedDueDate")
        due = command.parse(now, pending_date=pending_date) if command else requested_due(question, now)
        preview = command is None or command.preview
        if creating is None:
            return self.preview_homework(identifier, question, now, version=version, due=due, preview=preview,
                                         keep_deadline=bool(command and not wants_publication(question)))
        if not HOMEWORK_SLOTS.acquire(blocking=False):
            raise AccountError("Сейчас готовятся другие задания. Повторите запрос чуть позже.", 429)
        try:
            return draft_for_deadline(
                catalog, payload, creating, select_model(), now, due,
                lambda data: self.homework_action("generated", data)["assignment"],
                (lambda key, rev: self.preview_homework(key, question, now, version=rev, due=due)) if preview else None,
            )
        finally:
            HOMEWORK_SLOTS.release()

    def preview_homework(self, identifier, question, now, *, version=None, due=None, preview=True, keep_deadline=False):
        reply = {"sources": []}
        if not identifier:
            return {**reply, "answer": "Сначала подготовьте в этом чате задание, которое нужно опубликовать."}
        try:
            deadline, date_only = due if due is not None else requested_due(question, now)
            words = question.casefold()
            expected_kind = "announcement" if "объявлени" in words else "assignment" if re.search(r"задани|домашн|\bдз\b", words) else None
            state = self.homework_action("preview_chat" if preview else "due_chat", {
                "id": identifier, "groups": named_groups(question), "version": version,
                "dueAt": deadline, "requestedDueDate": date_only, "expectedKind": expected_kind, "keepDeadline": keep_deadline,
                "announcementDate": announcement_date(question, now.date()),
            })
        except AccountError as error:
            if error.code not in {"homework_incomplete", "homework_due_required", "homework_group_mismatch", "homework_kind_mismatch"}:
                raise
            result = {**reply, "answer": str(error), "homeworkId": identifier}
            if error.code == "homework_due_required" or "dueAt" in error.details.get("missing", ()):
                result["homeworkDeadlinePrompt"] = "preview"
                if error.details.get("version") is not None:
                    result["homeworkVersion"] = error.details["version"]
            return result
        draft = state["assignment"]
        reply.update(homeworkId=draft["id"], homeworkKind=draft.get("kind", "assignment"), homeworkVersion=draft["version"])
        if state.get("needsDueTime"):
            return {**reply, "answer": due_time_question(draft["requestedDueDate"]),
                    "homeworkDeadlinePrompt": "preview" if preview else "save"}
        if draft["publicationId"]:
            return {**reply, "answer": f"«{draft['title']}» уже опубликовано для {draft['group']}. ID: {draft['publicationId']}.",
                    "publicationId": draft["publicationId"]}
        deadline_note = due_summary(draft["dueAt"]) + " " if draft.get("dueAt") else ""
        if state.get("incomplete"):
            return {**reply, "answer": deadline_note + state["incomplete"]}
        if not preview:
            return {**reply, "answer": f"Черновик «{draft['title']}» для {draft['group']} сохранён. " + deadline_note.strip()}
        return {**reply, "answer": deadline_note + f"Проверьте «{draft['title']}» для {draft['group']} в предпросмотре. "
                                   "Там можно подтвердить публикацию или вернуться к правкам.",
                "homeworkPreviewVersion": draft["version"], "homeworkPreview": state}

    def analyze_homework(self, payload):
        model_id = payload.get("model")
        if isinstance(self.models, AccountModels):
            mode = self.account_mode(self.catalog())
            if mode == "guest":
                raise AccountError("Войдите в аккаунт для проверки работы.", 401, "login_required")
            available = self.models.options(mode)
            if model_id in (None, "demo"):
                model_id = available["defaultId"]
            selection = next((entry for entry in available["models"] if entry["id"] == model_id), None)
            if selection is None:
                raise AccountError("Выберите доступную модель для проверки.", 422, "homework_model")
            self.require_synthetic_work(selection, payload)
        draft = self.homework_action("review_context", {"id": payload.get("id"),
                                                        "version": payload.get("version")})["assignment"]
        if not HOMEWORK_SLOTS.acquire(blocking=False):
            raise AccountError("Сейчас проверяются другие работы. Повторите запрос чуть позже.", 429)
        try:
            model = self.models.select(model_id)
            return {"review": analyze(draft, payload, model)}
        finally:
            HOMEWORK_SLOTS.release()

    @staticmethod
    def require_synthetic_work(selection, payload):
        if selection.get("requiresSyntheticWork") and payload.get("synthetic") is not True:
            raise AccountError("Для отправки в конкурсный API подтвердите, что работа синтетическая "
                               "и не содержит персональных данных.", 422, "synthetic_work_required")

    def attachment_review_assignment(self, identifier, scope=None):
        try:
            return self.homework_action("chat_review_assignment", {"id": identifier, **(scope or {})})["assignment"]
        except AccountError as error:
            if error.code in {"homework_unavailable", "announcement_no_submissions"}:
                return None
            raise

    def read_memory(self, subject_id):
        try:
            return self.catalog().memory_context(subject_id, expected_owner=self.headers["X-Account-Id"])
        except OSError:
            logger.warning("Automatic memory lookup unavailable")
            return ()

    def observe_turn(self, payload, model, received_at):
        if payload.get("group") or payload.get("scheduleChoice"):
            # A schedule choice resends the previous question to continue a tool lookup.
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
                rows = read_attachment(upload, allow_sql=True)
                key, doc = self.attachments.put(scope, upload["filename"], rows)
            else:
                key, doc = self.attachments.get(scope, payload["attachmentId"])
            if not doc.busy.acquire(blocking=False):
                raise AccountError("Дождитесь предыдущего ответа по этому файлу.", 409, "attachment_busy")
            try:
                review = pasted is None and (doc.reviewing or doc.filename.casefold().endswith(".sql")
                                             or review_request(question))
                homework = None
                if review and question:
                    if isinstance(self.models, AccountModels):
                        mode = "demo" if self.jury_request else self.models.mode
                        selection = next((option for option in self.models.options(mode)["models"]
                                          if option["id"] == payload.get("model")), {})
                        self.require_synthetic_work(selection, payload)
                if not doc.dialogue:
                    doc.dialogue.extend(history)
                if review and question:
                    try:
                        course_id = subject_scope(catalog, payload.get("subjectId"))
                    except CourseScopeError as error:
                        raise AccountError(str(error), 409, "course_scope_mismatch") from None
                    doc.reset_homework_scope(course_id)
                    lookup_scope = {"courseId": course_id} if course_id else {}
                    statements = [item["content"] for item in doc.dialogue if item["role"] == "user"] + [question]
                    homework = HomeworkLookup(doc, question, statements, payload.get("attachmentHomeworkId"),
                                              lambda filters: self.homework_action(
                                                  "chat_review_candidates", {**filters, **lookup_scope},
                                              )["assignments"],
                                              lambda identifier: self.attachment_review_assignment(identifier, lookup_scope))
                day = server_time(self.request_clock()).date().isoformat()
                response = discuss_attachment(doc, question, display_name, model, day, review=review, homework=homework)
                if response is not None:
                    doc.reviewing = review
                    if review:
                        doc.reviewed_homework = homework.reference if homework else None
                        response.update(doc.homework_context())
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
        if handle_account_request(self, public_origin=self.public_origin, registration_open=self.registration_open):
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
                        options = self.models.options(mode)
                        if url.path == "/api/models":
                            result = options
                        else:
                            result = workspace(catalog, day, clock_mode="demo" if mode == "demo" else self.clock_mode)
                            result.update(mode=self.models.mode if mode == "demo" else mode, model=options["defaultId"])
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
        if self.ask_started is not None:
            with journal_tool_calls(self.log_message):
                self._dispatch_post()
        else:
            self._dispatch_post()

    def _dispatch_post(self) -> None:
        if handle_account_request(self, public_origin=self.public_origin, presentation_model=self.assign_model,
                                  registration_open=self.registration_open):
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
                memories = load_memories(subject_id) if load_memories else ()
                brief, materials = payload.get("brief"), ""
                if set(payload) == {"brief", "model"} and valid_text(brief, MAX_BRIEF) and PRESENTATION_MATERIAL_REFERENCE.search(brief):
                    try:
                        materials, _ = presentation_materials(self.catalog(), subject_id, brief,
                                                              lambda: self.models.select(payload["model"]))
                    except CourseScopeError as error:
                        raise AccountError(str(error), 422, "presentation_materials") from None
                self.json_reply(200, generate_presentation(payload, self.models, memories=memories, material_context=materials))
                return
            received_at = datetime.now(timezone.utc)
            model = None

            def select_model():
                nonlocal model
                if model is None:
                    model = self.models.select(payload["model"])
                return model

            catalog = self.catalog()
            has_attachment = "attachment" in payload or "attachmentId" in payload
            pasted = None
            if not has_attachment and payload.get("chatId") and self.headers.get("X-Account-Id"):
                pasted = pasted_table(payload.get("question"))
            # Only the teacher's current message can authorize a draft change. A document may remain
            # attached to the conversation after an earlier turn about the course material.
            if self.headers.get("X-Account-Id") and "attachment" not in payload and pasted is None:
                question = payload.get("question")
                awaiting = payload.get("homeworkDeadlinePrompt") if payload.get("homeworkId") else False
                if awaiting not in ("save", "preview"):
                    awaiting = False
                command = deadline_command(question, awaiting_deadline=awaiting)
                publish = isinstance(question, str) and len(question) <= 2000 and wants_publication(publication_command_text(question))
                if command or publish:
                    if size > 16384:
                        raise AccountError("Проверьте размер запроса.", 413)
                    self.json_reply(200, self.homework_deadline_turn(catalog, payload, command, select_model))
                    return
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
                                                today=server_time(self.request_clock()).date())
                finally:
                    HOMEWORK_SLOTS.release()
                self.json_reply(200, result)
                return
            if not has_attachment and pasted is None and self.headers.get("X-Account-Id") and homework_intent(
                payload.get("question"), payload.get("homeworkId"),
            ):
                self.json_reply(200, self.homework_turn(catalog, payload, select_model))
                return
            origin = self.source_origin()
            result = ask(catalog, payload, model, clock_mode=self.request_clock(), origin=origin,
                         load_assignment=lambda key: self.homework_action("detail", {"id": key})["assignment"],
                         select_model=None if has_attachment or pasted is not None else select_model,
                         load_memories=load_memories,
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
        Handler.registration_open = os.environ.get("TA_REGISTRATION_OPEN") == "1"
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
