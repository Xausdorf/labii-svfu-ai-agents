"""Contest gateway transport for the project's Chat Completions client."""

import json
import logging
import os
from http.client import HTTPException, HTTPSConnection
from time import monotonic
from urllib.parse import urlsplit

from .local_model import DEFAULT_URL, LocalModel, LocalModelError


MODEL_ID = "ai-sage/GigaChat3-10B-A1.8B"
DEFAULT_CHAT_MODEL = "GigaChat/GigaChat-4-37B-A3"
CHAT_MODELS = {
    DEFAULT_CHAT_MODEL: "GigaChat 4 · 37B",
    "GigaChat/GigaChat-4-708B-A41": "GigaChat 4 · 708B",
}
GATEWAY = "https://contest.ctai.dev/v1"
TOKEN_ENV = "CTAI_API_KEY"
logger = logging.getLogger(__name__)


class ContestUnavailable(LocalModelError):
    """Public error message with no gateway response or credential in it."""


class ContestHTTPError(LocalModelError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"http_{status}")


class ContestModel(LocalModel):
    def __init__(self, identifier, *, timeout=180, on_completion=None):
        self.identifier = identifier
        address = urlsplit(GATEWAY)
        self.host = address.hostname
        self.path = address.path + "/chat/completions"
        self.deadline = monotonic() + timeout
        self.on_completion = on_completion
        self._token = os.environ.get(TOKEN_ENV, "").strip()
        if not self._token:
            raise ContestUnavailable("Конкурсный API ещё не настроен.")

    def complete(self, messages, tools, *, json_mode=False, max_tokens=3072, require_tool=False, timeout=None):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        connection = HTTPSConnection(self.host, timeout=remaining if timeout is None else min(remaining, timeout))
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self._token}"}
        usage = {}
        status_code = "transport_error"
        if self.on_completion:
            self.on_completion("in_flight", {})
        try:
            status, content = self._request_completion(connection, headers, messages, tools, max_tokens,
                                                       json_mode=json_mode, require_tool=require_tool)
            if status != 200:
                status_code = f"http_{status}"
                # The web model IDs are fixed. Evaluation runs can supply an arbitrary CLI value.
                log_model = self.identifier if self.identifier in CHAT_MODELS or self.identifier == MODEL_ID else "custom"
                logger.warning("Contest API returned HTTP %d for model %s", status, log_model)
                raise ContestHTTPError(status)
            result = json.loads(content)
            received = result.get("usage")
            if isinstance(received, dict):
                usage = {key: value for key, value in received.items()
                         if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                         and type(value) is int and value >= 0}
                if "total_tokens" not in usage and {"prompt_tokens", "completion_tokens"} <= usage.keys():
                    usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
            status_code = "invalid_completion"
            message = self._assistant_message(result)
            if monotonic() >= self.deadline:
                raise TimeoutError
            status_code = "ok"
            return message
        except TimeoutError:
            status_code = "timeout"
            raise
        except (HTTPException, OSError, ValueError, IndexError, KeyError, TypeError, AttributeError):
            raise LocalModelError(status_code) from None
        finally:
            connection.close()
            if self.on_completion:
                self.on_completion(status_code, usage)


class AccountModels:
    """The web allowlist is separate from the model used by evaluation runs."""

    def __init__(self, local_id=None, *, local_base_url=DEFAULT_URL):
        self.local = LocalModel(local_id, local_base_url) if local_id is not None else None
        if self.local and (len(self.local.identifier) > 200 or self.local.identifier == "demo"):
            raise ValueError("Укажите действительный идентификатор языковой модели.")
        self.mode = "local" if self.local else "contest"
        self.default_id = self.local.identifier if self.local else DEFAULT_CHAT_MODEL
        self.labels = {self.default_id: self.default_id} if self.local else CHAT_MODELS

    def options(self, mode):
        labels = self.labels
        if mode == "demo":
            labels = {"demo": "Деморежим"}
        elif mode == "guest":
            labels = {}
        return {"models": [{"id": key, "label": label} for key, label in labels.items()],
                "defaultId": next(iter(labels), None)}

    def user_choice(self, requested):
        # A chat saved with an old LM Studio instance or "demo" resumes using the default.
        if requested is not None and not isinstance(requested, str):
            raise ValueError("Проверьте идентификатор модели.")
        return requested if requested in self.labels else self.default_id

    def select(self, identifier):
        if identifier == "demo":
            return None
        if identifier not in self.labels:
            raise ValueError("Неизвестная языковая модель.")
        # A contest deadline belongs to one generation, never to the lifetime of the server.
        return self.local or ContestModel(identifier)
