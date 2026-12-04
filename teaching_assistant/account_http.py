"""HTTP boundary for the local account and chat API."""

import json
import re
import ssl
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import psycopg

from .accounts import MAX_CHAT_BYTES, SESSION_LIFETIME, AccountError, AccountStore
from .db import database_url


COOKIE = "teaching_session"
ACTIONS = {
    "/api/account": "account", "/api/account/register": "register", "/api/account/login": "login",
    "/api/account/logout": "logout", "/api/account/profile": "profile",
    "/api/chats/save": "save", "/api/chats/delete": "delete", "/api/chats/rename": "rename_chat",
    "/api/subjects/create": "create_subject", "/api/subjects/rename": "rename_subject",
    "/api/subjects/link-calendar": "link_calendar_course",
    "/api/calendar/save": "save_lesson", "/api/calendar/delete": "delete_lesson",
    "/api/calendar/apply": "apply_calendar",
    "/api/presentation-chats/create": "create_presentation_chat",
    "/api/presentation-chats/save": "save_presentation_slides",
    "/api/presentation-chats/move": "move_presentation_chat",
    **{"/api/course-materials/" + action: "materials_" + action for action in ("list", "detail", "upload", "edit")},
    **{"/api/homework/" + name: "homework_" + name.replace("-", "_") for name in (
        "list", "detail", "save", "delete", "preview", "cancel", "confirm", "get-review", "save-review",
        "links", "create-link", "revoke-link", "submission",
    )},
}


def _authority(value: str, scheme: str) -> str:
    if not re.fullmatch(r"(?:[a-z0-9][a-z0-9.-]*|\[[a-f0-9:]+\])(?::[0-9]+)?", value, re.ASCII | re.I):
        raise ValueError("Некорректный адрес.")
    parsed = urlsplit("//" + value)
    host = parsed.hostname
    if ":" in host:
        host = "[" + host + "]"
    port = parsed.port
    return host if port in (None, 443 if scheme == "https" else 80) else f"{host}:{port}"


def https_origin(value: str) -> str:
    """Canonical public address supplied by the operator, never by a forwarded header."""
    if not value.lower().startswith("https://"):
        raise ValueError("Для публичного адреса укажите https:// и имя узла.")
    return "https://" + _authority(value[8:].removesuffix("/"), "https")


def check_origin(handler, public_origin: str | None = None, *, api: bool = True) -> None:
    # The HTTPS reverse proxy preserves Host and connects on loopback. Forwarded
    # and X-Forwarded-* are intentionally irrelevant to identity and cookie flags.
    scheme = "https" if public_origin or isinstance(handler.connection, ssl.SSLSocket) else "http"
    hosts = handler.headers.get_all("Host", [])
    try:
        authority = _authority(hosts[0], scheme) if len(hosts) == 1 else ""
    except ValueError:
        authority = ""
    expected = f"{scheme}://{authority}"
    if public_origin is None:
        allowed = urlsplit("//" + authority).hostname in ("localhost", "127.0.0.1", "::1")
    else:
        allowed = expected == public_origin
    origins = handler.headers.get_all("Origin", [])
    cross_site = any(site.lower() == "cross-site" for site in handler.headers.get_all("Sec-Fetch-Site", []))
    wrong_origin = origins and (len(origins) != 1 or origins[0].lower() != expected)
    if not allowed or (api and (cross_site or wrong_origin)):
        raise AccountError("Запрос должен исходить с адреса интерфейса.", 403, "origin_mismatch")


def session_token(headers) -> str | None:
    cookies = SimpleCookie()
    cookies.load(headers.get("Cookie", ""))
    return cookies[COOKIE].value if COOKIE in cookies else None


def _payload(handler, action):
    if handler.headers.get_content_type() != "application/json":
        raise AccountError("Ожидается запрос в формате JSON.", 415)
    size = int(handler.headers.get("Content-Length", "0"))
    limits = {"save": MAX_CHAT_BYTES + 16 * 1024, "apply_calendar": 1024 * 1024,
              "save_presentation_slides": MAX_CHAT_BYTES, "create_presentation_chat": 16384,
              "materials_upload": 1450000, "materials_edit": 1024 * 1024, "homework_save": 64 * 1024, "homework_save_review": 256 * 1024}
    limit = limits.get(action, 8192)
    if not 0 < size <= limit:
        raise AccountError("Проверьте размер запроса.", 413)
    data = json.loads(handler.rfile.read(size))
    if not isinstance(data, dict):
        raise AccountError("Ожидается объект JSON.")
    return data


def write_response(handler, content):
    try:
        handler.end_headers()
        handler.wfile.write(content)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        handler.close_connection = True


PUBLICATION_TOOLS = {
    "homework_draft_targets": "find_homework_drafts",
    "homework_due_chat": "set_draft_deadline",
    "homework_preview": "preview_publication",
    "homework_preview_chat": "preview_publication",
    "homework_cancel": "cancel_publication",
    "homework_confirm": "publish",
}


def request_with_publication_audit(store, action, token, data, expected_owner, log_message):
    tool = PUBLICATION_TOOLS.get(action)
    if tool is None:
        return store.request(action, token, data, expected_owner)
    # Separate HTTP attempts have distinct request IDs but share a trace for the draft.
    # Only a normalized, namespaced identifier can leave the request in the journal.
    try:
        draft = UUID(str(data.get("id")))
        trace_id = uuid5(NAMESPACE_URL, f"homework-publication/{draft}").hex
    except ValueError:
        trace_id = uuid4().hex
    outcome = "error"
    try:
        result, cookie = store.request(action, token, data, expected_owner)
        outcome = result.pop("_publication_outcome", "ok")
        return result, cookie
    except AccountError as error:
        outcome = f"http_{error.status}"
        raise
    finally:
        log_message("request_id=%s trace_id=%s tool=%s status=%s", uuid4().hex, trace_id, tool, outcome)


def handle_account_request(handler, *, public_origin: str | None = None, presentation_model=None,
                           registration_open: bool = False):
    action = ACTIONS.get(urlsplit(handler.path).path)
    if action is None:
        return False
    cookie = None
    try:
        if handler.command != ("GET" if action == "account" else "POST"):
            raise AccountError("Метод не поддерживается.", 405)
        check_origin(handler, public_origin)
        if action == "register" and not registration_open:
            raise AccountError("Регистрация на этом стенде закрыта.", 403, "registration_closed")
        token = session_token(handler.headers)
        data = {} if action == "account" else _payload(handler, action)
        expected_owner = handler.headers.get("X-Account-Id") if handler.command == "POST" else None
        if action == "create_presentation_chat" and presentation_model is not None:
            presentation_model(data)
        result, cookie = request_with_publication_audit(
            AccountStore(database_url()), action, token, data, expected_owner, handler.log_message)
        if action in ("account", "login", "logout", "register", "profile"):
            result["registrationOpen"] = registration_open
        status = 200
    except AccountError as error:
        status, result = error.status, {"error": str(error), "code": error.code, **error.details}
    except (CookieError, ValueError, RecursionError, psycopg.DataError):
        status, result = 400, {"error": "Проверьте формат запроса.", "code": "invalid_request"}
    except (OSError, psycopg.Error):
        status, result = 503, {"error": "Хранилище сейчас недоступно. Повторите запрос.", "code": "storage_unavailable"}

    content = json.dumps(result, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(content)))
    handler.send_header("Cache-Control", "no-store")
    if cookie:
        secure = "; Secure" if public_origin or isinstance(handler.connection, ssl.SSLSocket) else ""
        handler.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path=/api; HttpOnly; SameSite=Strict; "
                                         f"Max-Age={SESSION_LIFETIME}{secure}")
    write_response(handler, content)
    return True
