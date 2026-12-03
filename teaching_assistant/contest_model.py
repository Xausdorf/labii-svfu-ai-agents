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
WORKSTATION_MODEL = "local:workstation"
CHAT_MODELS = {
    DEFAULT_CHAT_MODEL: "GigaChat 4 · 37B",
    "GigaChat/GigaChat-4-708B-A41": "GigaChat 4 · 708B",
}
GATEWAY = "https://contest.ctai.dev/v1"
TOKEN_ENV = "CTAI_API_KEY"
RETRYABLE_GATEWAY_STATUSES = {502, 503, 504}
MIN_RETRY_SECONDS = 1.0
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
        start = monotonic()
        deadline = self.deadline if timeout is None else min(self.deadline, start + timeout)
        remaining = deadline - start
        if remaining <= 0:
            raise TimeoutError
        try:
            return self._complete_once(messages, tools, json_mode, max_tokens, require_tool, remaining, deadline)
        except ContestHTTPError as error:
            remaining = deadline - monotonic()
            if error.status not in RETRYABLE_GATEWAY_STATUSES or remaining < MIN_RETRY_SECONDS:
                raise
        return self._complete_once(messages, tools, json_mode, max_tokens, require_tool, remaining, deadline)

    def _complete_once(self, messages, tools, json_mode, max_tokens, require_tool, remaining, deadline):
        # Report each actual upstream request, including an explicit gateway failure with unknown usage.
        connection = HTTPSConnection(self.host, timeout=remaining)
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
            if monotonic() >= deadline:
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

    def __init__(self, local_id=None, *, local_base_url=DEFAULT_URL, hosted_mode=None, local_label=None):
        self.local = LocalModel(local_id, local_base_url) if local_id is not None else None
        if self.local and (len(self.local.identifier) > 200 or self.local.identifier == "demo"):
            raise ValueError("Укажите действительный идентификатор языковой модели.")
        self.mode = (hosted_mode or "local") if self.local else "contest"
        self.local_id = (WORKSTATION_MODEL if hosted_mode else self.local.identifier) if self.local else None
        self.default_id = self.local_id if self.mode == "local" else DEFAULT_CHAT_MODEL
        self.labels = {}
        if self.mode != "local":
            self.labels.update({key: f"{label} · конкурсный API" if self.mode == "mixed" else label
                                for key, label in CHAT_MODELS.items()})
        if self.local:
            self.labels[self.local_id] = local_label or self.local.identifier

    @classmethod
    def configured(cls, local_id=None, local_base_url=DEFAULT_URL):
        mode = os.environ.get("TA_INFERENCE_MODE")
        if mode is None:
            if any(name in os.environ for name in ("TA_LOCAL_MODEL", "TA_LOCAL_BASE_URL", "TA_LOCAL_MODEL_LABEL")):
                raise ValueError("Укажите TA_INFERENCE_MODE для настроенной локальной модели.")
            return cls(local_id, local_base_url=local_base_url)
        if mode == "contest":
            return cls()
        if mode not in ("local", "mixed"):
            raise ValueError("TA_INFERENCE_MODE должен быть local, mixed или contest.")
        identifier = os.environ.get("TA_LOCAL_MODEL", "").strip()
        if not identifier:
            raise ValueError("Для выбранного режима укажите TA_LOCAL_MODEL.")
        label = os.environ.get("TA_LOCAL_MODEL_LABEL", "").strip() or f"{identifier} · на ПК"
        return cls(identifier, local_base_url=os.environ.get("TA_LOCAL_BASE_URL", DEFAULT_URL),
                   hosted_mode=mode, local_label=label)

    def options(self, mode):
        labels = self.labels
        if mode == "demo":
            labels = {self.default_id: self.labels[self.default_id]}
        elif mode == "guest":
            labels = {}
        models = []
        for key, label in labels.items():
            option = {"id": key, "label": label}
            if key != self.local_id:
                option["requiresSyntheticWork"] = True
            elif self.local.identifier not in self.labels:
                # Chats saved before local:workstation used the runtime's model identifier.
                option["aliases"] = [self.local.identifier]
            models.append(option)
        directory = {"models": models, "defaultId": next(iter(labels), None)}
        if mode == "demo":
            directory["fixedModel"] = True
        return directory

    def user_choice(self, requested):
        # A chat saved with an old LM Studio instance or "demo" resumes using the default.
        if requested is not None and not isinstance(requested, str):
            raise ValueError("Проверьте идентификатор модели.")
        if requested == WORKSTATION_MODEL and not self.local:
            raise ContestUnavailable("Локальная модель на ПК отключена. Выберите другую модель для отправки.")
        if self.local and requested == self.local.identifier and requested not in self.labels:
            return self.local_id
        return requested if requested in self.labels else self.default_id

    def select(self, identifier):
        if identifier not in self.labels:
            raise ValueError("Неизвестная языковая модель.")
        # A contest deadline belongs to one generation, never to the lifetime of the server.
        if self.local and identifier == self.local_id:
            return self.local
        return ContestModel(identifier)
