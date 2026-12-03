"""Direct deadline edits from the teacher's current chat turn."""

import re
from dataclasses import dataclass

from .account_errors import AccountError
from .calendar_dates import CLOCK_ZONE
from .homework_agent import (DATE_EXPRESSION, DEADLINE, NAMED_DEADLINE_ZONE, PUBLISH_VERB,
                             requested_due, wants_publication)
from .schedule_chat import GROUP_LIST


_LABEL = r"(?:срок(?:и)?(?:\s+(?:сдачи|выполнения))?|дедлайн|дат[ау]\s+сдачи)"
_SET = (r"(?:добавь|установи|поставь|назначь|задай|укажи|измени|перенеси|"
        r"передвинь|поменяй|обнови|продли|запиши|сделай)(?:те)?")
_DRAFT = (r"(?:этого\s+)?(?:домашнего\s+задания|задания|дз|черновика)|(?:этой\s+)?работы")
_GROUP = rf"(?:\s+для\s+(?:группы\s+)?{GROUP_LIST.pattern})?"
_TARGET = rf"(?:\s+(?:(?:для\s+)?(?:{_DRAFT})|к\s+(?:домашнему\s+заданию|заданию|дз|черновику))){_GROUP}"
_EDIT = re.compile(rf"^(?:(?P<verb>{_SET})(?:,?\s+пожалуйста,?)?(?:{_TARGET})?\s+)?"
                   rf"{_LABEL}\b(?:{_TARGET})?{_GROUP}"
                   r"\s*[:=—–-]?\s*(?:(?:на|до|к)\s+)?", re.I)
_INTRO = re.compile(r"^(?:(?:пожалуйста|давай|теперь)[,\s]+)+", re.I)
_SUFFIX = re.compile(rf"(?:\s+(?:и|но)\s+|[.!;,]\s*|\n+)"
                     rf"(?:(?:и|но|затем)\s+)?(?P<negative>(?:пока\s+)?не\s+)?"
                     rf"(?P<publish>{PUBLISH_VERB}.*)$", re.I | re.S)
_PUBLISH_DUE = re.compile(rf"[,;\s]+(?:(?:со\s+сроком(?:\s+сдачи)?|с\s+дедлайном|"
                          rf"{_LABEL})\b\s*[:—-]?\s*(?:(?:на|до)\s+)?|(?:сдать\s+)?до\s+)", re.I)
_CLOCK = re.compile(rf"(?:в\s+)?\d{{1,2}}:\d{{2}}(?:\s*(?:{CLOCK_ZONE}|{NAMED_DEADLINE_ZONE}))?", re.I)
_DATE_START = re.compile(rf"(?:{DATE_EXPRESSION}|(?:в\s+)?\d{{1,2}}:\d{{2}})", re.I)


@dataclass(frozen=True)
class DeadlineCommand:
    value: str
    preview: bool

    def parse(self, anchor, *, pending_date=None):
        """Return a timestamp or a partial date requiring a time from the teacher."""
        value = self.value
        if _CLOCK.fullmatch(value):
            if not pending_date:
                raise AccountError("На какую дату установить этот срок сдачи?", 422)
            value = f"{pending_date} {value}"
        clause = "срок " + value
        if not DEADLINE.fullmatch(clause):
            raise AccountError("Уточните один срок сдачи, указав дату и время.", 422)
        return requested_due(clause, anchor)


def deadline_command(question, *, awaiting_deadline=False):
    """Recognize a direct edit. A request to publish authorizes only a preview."""
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 2000:
        return None
    command = _INTRO.sub("", question.strip()).rstrip(" .!;").strip()
    if not command or any(char in command for char in '«»“”„"`?'):
        return None
    preview = False
    if suffix := _SUFFIX.search(command):
        if not wants_publication(suffix["publish"]):
            return None
        preview = not suffix["negative"]
        command = command[:suffix.start()].strip()
    elif marker := _PUBLISH_DUE.search(command):
        if wants_publication(command[:marker.start()]):
            return DeadlineCommand(command[marker.end():].strip(), True)
    if edit := _EDIT.match(command):
        value = command[edit.end():].strip()
        if edit["verb"] or _DATE_START.match(value):
            return DeadlineCommand(value, preview)
    if awaiting_deadline and (DEADLINE.fullmatch("срок " + command) or _CLOCK.fullmatch(command)):
        return DeadlineCommand(command, preview if suffix else awaiting_deadline == "preview")
    return None
