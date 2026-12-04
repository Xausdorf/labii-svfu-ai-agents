"""Short-lived, conversation-scoped sources for questions about uploaded documents."""

import json
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from uuid import uuid4

from .account_errors import AccountError


@dataclass
class ChatAttachment:
    filename: str
    data: bytes  # Compact parsed rows; the original upload is discarded.
    dialogue: deque = field(default_factory=lambda: deque(maxlen=16))
    busy: Lock = field(default_factory=Lock)
    reviewing: bool = False
    # The assignment and revision actually shown by the last review of this file.
    reviewed_homework: tuple[str, int] | None = None
    homework_id: str | None = None
    homework_condition: str = ""
    homework_choices: list = field(default_factory=list)
    homework_filters: dict = field(default_factory=dict)
    homework_scope: str | None = None

    def reset_homework_scope(self, course_id):
        if self.homework_scope == course_id:
            return
        if self.reviewing:
            self.dialogue.clear()
        self.homework_scope = course_id
        self.reviewed_homework = None
        self.homework_id = None
        self.homework_condition = ""
        self.homework_choices.clear()
        self.homework_filters.clear()

    def remember(self, question, answer):
        if question:
            self.dialogue.append({"role": "user", "content": question})
        self.dialogue.append({"role": "assistant", "content": answer[:600]})

    def homework_context(self):
        if not self.reviewing:
            return {}
        if not self.reviewed_homework:
            return {"homeworkReviewUnbound": True}
        identifier, version = self.reviewed_homework
        return {"homeworkId": identifier, "homeworkVersion": version, "homeworkKind": "assignment"}


class ChatAttachments:
    def __init__(self, *, capacity=24, ttl=3600, clock=monotonic):
        self.capacity, self.ttl, self.clock = capacity, ttl, clock
        self._items = OrderedDict()
        self._lock = Lock()

    def put(self, scope, filename, rows):
        doc = ChatAttachment(filename, json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode())
        key = uuid4().hex
        with self._lock:
            self._items[key] = (self.clock() + self.ttl, scope, doc)
            while len(self._items) > self.capacity:
                self._items.popitem(last=False)
        return key, doc

    def get(self, scope, key):
        if not isinstance(key, str) or len(key) != 32:
            raise ValueError("Проверьте ссылку на вложение.")
        with self._lock:
            now = self.clock()
            while self._items and next(iter(self._items.values()))[0] <= now:
                self._items.popitem(last=False)
            item = self._items.get(key)
            if item is None or item[1] != scope:
                raise AccountError("Это вложение уже недоступно. Прикрепите файл повторно.", 410, "attachment_expired")
            self._items[key] = (now + self.ttl, scope, item[2])
            self._items.move_to_end(key)
            return key, item[2]

    def review_context(self, scope, key):
        """Return the reviewed assignment, an explicit unbound marker, or no review context."""
        if not isinstance(key, str) or len(key) != 32:
            return {}
        try:
            _, doc = self.get(scope, key)
        except AccountError as error:
            if error.code == "attachment_expired":
                return {"attachmentExpired": True}
            raise
        if not doc.busy.acquire(blocking=False):
            raise AccountError("Дождитесь предыдущего ответа по этому файлу.", 409, "attachment_busy")
        try:
            return doc.homework_context()
        finally:
            doc.busy.release()
