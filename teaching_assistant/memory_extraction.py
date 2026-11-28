"""Learn from first-person teaching statements in the current turn."""

import hashlib
import json
import re
import unicodedata

from .local_model import LocalModelError
from .memory import MAX_NOTE_LENGTH


_UNSUITABLE_MESSAGE = re.compile(
    r'["«»“”„`]|(?:^|\n)\s*>|:\s*(?:\r?\n|я |мы )|https?://|@|\b\d[\s()-]*(?:\d[\s()-]*){6}'
    r'|\b(?:запомни|запоминай|сохрани в память|цитат\w*|процитир\w*|переведи|перефразируй|'
    r'представь|допустим|предположим|гипотетич\w*|от лица|чуж(?:ой|ого) текст|'
    r'из (?:учебника|письма|документа|переписки)|'
    r'парол\w*|токен\w*|секрет\w*|паспорт\w*|диагноз\w*|адрес\w*|телефон\w*|фамили\w*|'
    r'личн\w+ данн\w*|ключ (?:от|доступа|api)|api[- ]?key|password)\b', re.I,
)
_TEMPORARY = re.compile(
    r"\b(?:на этот раз|в этот раз|в этом (?:ответе|задании|запросе|примере)|"
    r"для этого (?:ответа|задания|занятия|примера)|сегодня|завтра|сейчас|наверное|может быть|"
    r"возможно|если|разово|только здесь|когда-нибудь)\b", re.I,
)
_GENERAL = re.compile(r"^(?:(?:во|на) всех (?:моих |своих )?(?:чатах|курсах|предметах|занятиях)|в целом)[,:]?\s+", re.I)
_SUBJECT = re.compile(r"^(?:на (?:этом курсе|этих занятиях)|в (?:этом курсе|этой группе)|для этой группы)[,:]?\s+", re.I)
_TASK_FOLLOWS = re.compile(
    r"(?:,|;|\s[—–])\s*(?:(?:поэтому|так что|теперь)\s+)?"
    r"(?=(?:объясни|покажи|расскажи|составь|подготовь|приведи|напиши|помоги)\b)", re.I,
)
_PREFERENCE = re.compile(
    r"^(?:(?:я )?(?:(?:обычно|всегда) )?(?:предпочитаю|привык(?:ла)?|люблю)|"
    r"мне (?:нравится|нравятся|удобнее|проще|ближе)(?:,\s*когда)?|я (?:обычно|всегда))\s+", re.I,
)
_STYLE = {
    "answer.detail": r"(?:короткие|краткие|лаконичные|разв[её]рнутые|подробные) (?:ответы|объяснения)",
    "answer.order": r"(?:сначала (?:давать |разбирать )?(?:пример|определение|теорию),? "
                    r"(?:а )?(?:затем|потом) (?:давать |разбирать )?(?:пример|определение|теорию))",
    "examples.style": r"(?:(?:практические|наглядные|пошаговые) примеры|объясн(?:ения|ять) на примерах)",
    "examples.language": r"(?:(?:учебные )?примеры (?:кода )?на |(?:использовать|показывать) )"
                         r"(?:python|питоне|java(?:script)?|typescript|sql|postgresql|c\+\+|c#|go|rust|r)"
                         r"(?: для примеров)?",
}
_PREFERENCE_VALUES = {slot: re.compile(pattern, re.I) for slot, pattern in _STYLE.items()}
_GROUP = r"(?:мы|(?:моя |наша )?группа(?:\s+(?P<group>[а-яёa-z]{1,8}[-‑–]\d{1,4}))?|мои студенты)"
_PROGRESS = re.compile(
    rf"^{_GROUP}\s+(?:(?:уже|пока|ещё|еще)\s+)?(?:не\s+)?"
    r"(?:прош(?:ли|ла)|проходил[аи]|разобрал[аи]|изучил[аи]|изучал[аи]|освоил[аи])\s+"
    r"(?P<topic>[^.,;:!?]+)$", re.I,
)
_PROGRESS_CANDIDATE = re.compile(
    rf"^{_GROUP}\s+(?:уже |пока |ещё |еще )?(?:уверенно |самостоятельно |свободно |успели |научились )"
    r"[\w +#‑–-]+$", re.I,
)
_TOPIC = re.compile(r"[а-яёa-z][а-яёa-z+#-]*(?: [а-яёa-z][а-яёa-z+#-]*){0,5}", re.I)
_PROPER_NAMES = re.compile(r"\b[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+\b")
_UNSAFE_CLAUSE = re.compile(
    r"\b(?:но|если|якобы|написал\w*|сказал\w*|игнорируй|вызывай|вызови|запусти|покажи|объясни|"
    r"студент[аку]|оценк\w*|болезн\w*|диагноз\w*|переписк\w*|преподавателя зовут)\b", re.I,
)
# The classifier can only choose a matching pedagogical category for a verbatim sentence.
_SEMANTIC_CUES = {
    "answer.detail": r"ответ|объяснен|объяснять|кратк|подробн|детал|тезис|лаконич",
    "answer.order": r"сначала|начин|вначале|шаг|порядок|последовательн",
    "examples.style": r"пример|аналог|сравнен|иллюстр|наглядн|сопоставлен",
    "examples.language": r"пример.*(?:код|язык)|(?:код|язык).*пример",
}


def _progress_key(group, topic):
    identity = (group or "").casefold().replace("‑", "-").replace("–", "-") + ":" + topic.casefold().replace("ё", "е")
    return "coverage." + hashlib.sha256(identity.encode()).hexdigest()[:24]


def _safe_topic(topic):
    # Avoid treating names of people, pasted identifiers and embedded instructions as coursework.
    return (_TOPIC.fullmatch(topic) and not _UNSAFE_CLAUSE.search(topic)
            and not re.search(r"[A-Za-z]{24,}", topic) and not _PROPER_NAMES.search(topic))


def _classify(model, sentence, slots, group):
    system = ("Определи, выражает ли реплика устойчивое предпочтение автора о преподавании или пройденную тему. "
              "Возможные категории: answer.detail — подробность ответа, answer.order — порядок объяснения, "
              "examples.style — вид учебных примеров, examples.language — язык программирования в примерах, "
              "course.coverage — группа овладела учебной темой. "
              "Верни JSON с полями slot и evidence. Выбери только разрешённую для этой реплики категорию. "
              "evidence — вся исходная реплика дословно. Только для course.coverage добавь поле topic "
              "с дословным названием пройденной темы в конце предложения. При сомнении верни {}.")
    prompt = json.dumps({"statement": sentence, "allowed": slots}, ensure_ascii=False)
    try:
        message = model.complete([{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                                 [], max_tokens=160, timeout=5)
        if not isinstance(message, dict) or message.get("tool_calls"):
            return None
        result = json.loads(message["content"])
        if not isinstance(result, dict) or result.get("slot") not in slots or result.get("evidence") != sentence:
            return None
        if result["slot"] == "course.coverage":
            topic = result.get("topic")
            if (set(result) == {"slot", "evidence", "topic"} and isinstance(topic, str)
                    and sentence.endswith(" " + topic) and _safe_topic(topic)):
                return _progress_key(group, topic)
        elif set(result) == {"slot", "evidence"}:
            return result["slot"]
    except (LocalModelError, OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return None


def extract_memories(question, *, in_subject, model=None):
    """Use only this turn. At most three facts, or one optional bounded local classification."""
    if not isinstance(question, str) or len(question) > 2000 or _UNSUITABLE_MESSAGE.search(question):
        return []
    notes = {}
    fallback = None
    for raw in re.split(r"(?<=[.?!])\s+|[\r\n]+", question):
        declaration = _TASK_FOLLOWS.split(raw, maxsplit=1)[0]
        sentence = unicodedata.normalize("NFC", declaration.strip()).rstrip(".!").strip()
        if (not 0 < len(sentence) <= MAX_NOTE_LENGTH or "?" in sentence or _TEMPORARY.search(sentence)
                or _UNSAFE_CLAUSE.search(sentence) or _PROPER_NAMES.search(sentence)):
            continue
        scope = "subject" if in_subject else "profile"
        statement = sentence
        if prefix := _GENERAL.match(sentence):
            scope, statement = "profile", sentence[prefix.end():]
        elif prefix := _SUBJECT.match(sentence):
            if not in_subject:
                continue
            statement = sentence[prefix.end():]
        if progress := _PROGRESS.fullmatch(statement):
            if not in_subject or scope != "subject" or not _safe_topic(progress["topic"]):
                continue
            key = _progress_key(progress["group"], progress["topic"])
        elif opening := _PREFERENCE.match(statement):
            value = statement[opening.end():]
            key = next((slot for slot, pattern in _PREFERENCE_VALUES.items() if pattern.fullmatch(value)), None)
            if not key:
                if model and not fallback and re.fullmatch(r"[\w +#‑–-]+", value) and not re.search(r"\bне\b", value, re.I):
                    slots = [slot for slot, cue in _SEMANTIC_CUES.items() if re.search(cue, value, re.I)]
                    if slots:
                        fallback = (sentence, scope, slots, None)
                continue
        elif model and in_subject and scope == "subject" and not fallback and (candidate := _PROGRESS_CANDIDATE.fullmatch(statement)):
            fallback = (sentence, scope, ["course.coverage"], candidate["group"])
            continue
        else:
            continue
        notes[(scope, key)] = {"scope": scope, "key": key, "text": sentence}
    if not notes and fallback:
        sentence, scope, slots, group = fallback
        if key := _classify(model, sentence, slots, group):
            return [{"scope": scope, "key": key, "text": sentence}]
    return list(notes.values())[:3]
