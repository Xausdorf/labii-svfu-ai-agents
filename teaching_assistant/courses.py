import json
import re
from collections.abc import Collection
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Protocol

from .harness import Tool, ToolSpec


YAKUTSK = timezone(timedelta(hours=9))
MAX_SCHEDULE_DAYS = 366


def reference_time(day: date, now: datetime | None = None) -> datetime:
    if now is not None:
        local = now.astimezone(YAKUTSK)
        if day == local.date():
            return local.replace(second=0, microsecond=0)
    return datetime.combine(day, time(8), tzinfo=YAKUTSK)


def schedule_end(start: date, days: int) -> date:
    if type(days) is not int or not 1 <= days <= MAX_SCHEDULE_DAYS:
        raise ValueError(f"Выберите период от 1 до {MAX_SCHEDULE_DAYS} дней.")
    try:
        return start + timedelta(days=days - 1)
    except OverflowError:
        raise ValueError("Период выходит за пределы календаря.") from None


def _lesson_time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Время занятия должно содержать смещение UTC.")
    return stamp.astimezone(YAKUTSK)


def schedule_filters(course_id: str | None, group: str | None) -> tuple[str | None, str | None]:
    if course_id is not None and (not isinstance(course_id, str) or not course_id.strip()):
        raise ValueError("Укажите идентификатор курса.")
    if group is not None and (not isinstance(group, str) or not group.strip()):
        raise ValueError("Укажите название группы.")
    return course_id.strip() if course_id else None, group.strip() if group else None


# These words often describe the question or the lesson type, not its topic.
SEARCH_CONTEXT = frozenset({
    "а", "в", "для", "и", "к", "как", "на", "надо", "нужно", "о", "об", "по", "про", "что",
    "задание", "задания", "материал", "материалы", "сдавать", "сдать", "сдача", "сдачи",
    "практика", "практике", "практику", "практическая", "практической", "практическое",
    "работа", "работе", "работу",
})


NUMBERED_LESSON = re.compile(r"\b(?:практик[аиуе]|занятие|урок)\s+(?:№\s*)?\d+\b")
SQL_JOIN_PREFIX = re.compile(r"\bsql\s+(?=join\b)")


SUBMISSION_ACTION = (r"\b(?:сохрани(?:те|ть)|сда(?:ть|йте|вайте)|отправ(?:ьте|ить)|загруз(?:ите|ить)|"
                     r"выгруз(?:ите|ить)|оформ(?:ите|ить)|экспортир(?:уйте|овать)|"
                     r"представ(?:ьте|ить)|прилож(?:ите|ить)|опиш(?:ите|и))\b")
REFERENCE_ACTION = (r"\b(?:прочита(?:йте|ть)|читайте|ознакомьтесь|посмотрите|откройте|скачайте)\b")
DIRECTIVE_WORDS = r"(?:[ \t]+(?!и\b)[^\s.!?,;:]+){0,16}?"
FORMAT_NAME = r"sql(?![ \t]+join\b)|pdf|csv|docx"
FILE_EXTENSION = r"\.(sql|pdf|csv|docx)\b"
OPEN_QUOTE = r'[`«“"]?'
FILE_FORMATS = re.compile(
    rf"\b(sql)-файл|(?<![\w./-]){FILE_EXTENSION}|"
    rf"\b(?:в формате|формат сдачи|сда(?:ть|йте|вайте))(?:[ \t]*[:—–-][ \t]*|[ \t]+)"
    rf"{OPEN_QUOTE}({FORMAT_NAME})\b|"
    rf"{SUBMISSION_ACTION}{DIRECTIVE_WORDS}[ \t]+в[ \t]+{OPEN_QUOTE}({FORMAT_NAME})\b|"
    rf"{SUBMISSION_ACTION}{DIRECTIVE_WORDS}[ \t]+{OPEN_QUOTE}[\w-]+{FILE_EXTENSION}",
    re.I,
)
REFERENCE_FORMATS = re.compile(
    rf"{REFERENCE_ACTION}{DIRECTIVE_WORDS}[ \t]+(?:в[ \t]+(?:формате[ \t]+)?{OPEN_QUOTE}(?:{FORMAT_NAME})\b|"
    rf"{OPEN_QUOTE}(?:[\w-]*{FILE_EXTENSION}|sql-файл))",
    re.I,
)
BARE_FILE_FORMAT = re.compile(rf"{OPEN_QUOTE}[\w-]+{FILE_EXTENSION}[`»”\"]?\.?", re.I)


def submission_formats(content):
    if bare_file := BARE_FILE_FORMAT.fullmatch(content.strip()):
        return {bare_file[1].casefold()}
    # A reading instruction may mention a format without making it a requirement for the work.
    requirements = REFERENCE_FORMATS.sub(";", content)
    return {name.casefold() for groups in FILE_FORMATS.findall(requirements) for name in groups if name}


_CASE_ENDING = re.compile(r"(ами|ями|ам|ям|ах|ях|ом|ой|[аеиуыюя])$")


def name_words(text: str) -> list[str]:
    return [_CASE_ENDING.sub("", word)
            for word in re.findall(r"\w+", text.casefold())]


def search_terms(query: str) -> set[str]:
    words = query.casefold() if isinstance(query, str) else ""
    terms = set(re.findall(r"\w+", words))
    if not terms:
        raise ValueError("Укажите слова для поиска по курсу.")
    # JOIN identifies the same lesson in a timetable and a handout even without its SQL prefix.
    topic = SQL_JOIN_PREFIX.sub("", NUMBERED_LESSON.sub(" ", words))
    keywords = set(re.findall(r"\w+", topic)) - SEARCH_CONTEXT
    return keywords or terms


def _search_form(word):
    if not re.fullmatch(r"[а-яё]{4,}", word):
        return word
    stem = _CASE_ENDING.sub("", word)
    return stem if len(stem) >= 3 else word


def fragment_matches(fragment, terms: set[str]) -> bool:
    content = " ".join(fragment[key] for key in ("document", "section", "text"))
    words = set(re.findall(r"\w+", content.casefold()))
    missing = terms - words
    return not missing or {_search_form(term) for term in missing}.issubset(_search_form(word) for word in words)


FACT_TERMS = re.compile(r"(?:требовани\w*|дедлайн\w*|срок(?:и|а|ов|ам|у)?|критери\w*|оценивани\w*|"
                        r"балл(?:ы|а|ов|ам|у)?|формат(?:ы|а|ов|ам|у)?|deadline|rubric|criteria|format)")


def material_topic_terms(terms):
    """Keep the original lookup when the requested fact is itself the entire query."""
    topic = {term for term in terms if not FACT_TERMS.fullmatch(term)}
    return topic or terms


def matching_fragments(fragments, terms: set[str]) -> list[dict[str, str]]:
    exact, by_topic = [], []
    topic = material_topic_terms(terms)
    for fragment in fragments:
        if fragment_matches(fragment, terms):
            exact.append(fragment)
        elif topic != terms and fragment_matches(fragment, topic):
            by_topic.append(fragment)
    return exact + by_topic


class CourseCatalog(Protocol):
    def list_courses(self) -> list[dict[str, str]]: ...
    def list_materials(self) -> list[dict[str, str]]: ...

    def matching_material_courses(self, query: str) -> list[dict[str, str]]:
        topic = material_topic_terms(search_terms(query))
        ids = {row["course_id"] for row in self.list_materials() if fragment_matches(row, topic)}
        names = {row["id"]: row["name"] for row in self.list_courses() if row["id"] in ids}
        return [{"id": key, "name": name} for key, name in names.items()]

    def get_source(self, source_id: str) -> dict[str, str] | None:
        return next((row for row in self.list_materials() if row["source_id"] == source_id), None)

    def has_visible_sources(self, source_ids) -> bool:
        return {row["source_id"] for row in self.list_materials()}.issuperset(source_ids)

    def search_course(self, *, course_id: str, query: str) -> list[dict[str, str]]: ...
    def schedule_between(self, start: date, end: date, *, course_id: str | None = None,
                         group: str | None = None) -> list[dict[str, str]]: ...
    def get_next_lesson(self, *, after: str, group: str | None = None,
                        course_id: str | None = None) -> list[dict[str, str]]: ...

    def get_schedule(
        self, *, day: str, group: str | None = None, course_id: str | None = None, days: int = 1
    ) -> list[dict[str, str]]:
        try:
            selected = date.fromisoformat(day)
        except (TypeError, ValueError):
            raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД.") from None
        return self.schedule_between(selected, schedule_end(selected, days), group=group, course_id=course_id)


class Catalog(CourseCatalog):
    """File-backed reference catalog for isolated tests using synthetic fixtures."""
    def __init__(self, data_dir: Path, allowed_course_ids: Collection[str]):
        self.data_dir = data_dir
        self.allowed_course_ids = frozenset(allowed_course_ids)

    def list_courses(self) -> list[dict[str, str]]:
        groups = {}
        for row in self._load("schedule.json"):
            course_id, group = row["course_id"], row["group"]
            if course_id in self.allowed_course_ids:
                groups[course_id, group] = {"id": course_id, "name": row["course"], "group": group}
        return list(groups.values())

    def list_materials(self) -> list[dict[str, str]]:
        return [
            {**fragment, "course_id": course_id}
            for course_id, fragments in self._load("materials.json").items()
            if course_id in self.allowed_course_ids
            for fragment in fragments
        ]

    def get_next_lesson(
        self, *, after: str, group: str | None = None, course_id: str | None = None
    ) -> list[dict[str, str]]:
        try:
            reference = _lesson_time(after)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Укажите дату и время со смещением UTC.") from None
        rows = self.schedule_between(reference.date(), date.max, group=group, course_id=course_id)
        earliest = next((row["start"] for row in rows if row["start"] >= reference.isoformat()), None)
        return [row for row in rows if row["start"] == earliest]

    def schedule_between(
        self, start: date, end: date, *, course_id: str | None = None, group: str | None = None
    ) -> list[dict[str, str]]:
        """Include any lesson overlapping these local dates, including overnight lessons."""
        course_id, group = schedule_filters(course_id, group)
        midnight = datetime.combine(start, time.min, tzinfo=YAKUTSK)
        lessons = []
        for row in self._load("schedule.json"):
            if row["course_id"] not in self.allowed_course_ids:
                continue
            if course_id is not None and row["course_id"] != course_id:
                continue
            if group is not None and row["group"].casefold() != group.casefold():
                continue
            try:
                begins = _lesson_time(row["start"])
                ends = _lesson_time(row["end"])
                if ends <= begins:
                    raise ValueError("Занятие должно заканчиваться после начала.")
            except (KeyError, TypeError, ValueError, OverflowError) as error:
                raise OSError("В расписании указано некорректное время занятия.") from error
            if begins.date() <= end and ends > midnight:
                lessons.append({**row, "start": begins.isoformat(), "end": ends.isoformat()})
        return sorted(lessons, key=lambda lesson: lesson["start"])

    def search_course(self, *, course_id: str, query: str) -> list[dict[str, str]]:
        if not isinstance(course_id, str) or course_id not in self.allowed_course_ids:
            raise ValueError("Курс недоступен.")
        terms = search_terms(query)

        materials = self._load("materials.json")
        if course_id not in materials:
            raise ValueError("Курс недоступен.")
        return matching_fragments(materials[course_id], terms)

    def _load(self, filename: str):
        try:
            with (self.data_dir / filename).open(encoding="utf-8") as stream:
                return json.load(stream)
        except (OSError, ValueError) as error:
            raise OSError(f"Не удалось прочитать источник {filename}.") from error


def course_tools(catalog: CourseCatalog, *, on_search=None) -> tuple[Tool, ...]:
    filters = {
        "group": {"type": "string", "description": "Шифр группы из запроса преподавателя или выбранного курса."},
        "groups": {
            "type": "array", "items": {"type": "string"}, "minItems": 2, "uniqueItems": True,
            "description": "Явно перечисленные группы. Используй вместо group.",
        },
        "course_id": {"type": "string", "description": "Идентификатор курса, если пользователь выбрал курс."},
    }
    schedule = ToolSpec(
        name="get_schedule",
        description="Расписание за выбранный период по времени Якутска.",
        parameters={
            "type": "object",
            "properties": {
                "day": {"type": "string", "format": "date", "description": "Дата ГГГГ-ММ-ДД."},
                "days": {"type": "integer", "minimum": 1, "maximum": MAX_SCHEDULE_DAYS,
                         "description": "Число дней, включая начальную и конечную даты. По умолчанию один день."},
                **filters,
            },
            "required": ["day"],
            "additionalProperties": False,
        },
    )
    upcoming = ToolSpec(
        name="get_next_lesson",
        description="Найти ближайший старт занятия в момент after или позже. При совпадении времени вернуть все варианты.",
        parameters={
            "type": "object",
            "properties": {"after": {"type": "string", "format": "date-time",
                                     "description": "Опорная дата и время со смещением UTC."},
                           "until": {"type": "string", "format": "date-time",
                                     "description": "Последний допустимый момент начала, если запрос ограничен периодом."},
                           **filters},
            "required": ["after"],
            "additionalProperties": False,
        },
    )
    search = ToolSpec(
        name="search_course",
        description="Найти фрагменты в материалах одного курса по ключевым словам темы.",
        parameters={
            "type": "object",
            "properties": {
                "course_id": {"type": "string", "description": "Идентификатор курса из расписания или активного предмета."},
                "query": {"type": "string", "description": "Короткий запрос с терминами темы из вопроса преподавателя."},
            },
            "required": ["course_id", "query"],
            "additionalProperties": False,
        },
    )
    def selected_groups(groups, arguments):
        if "group" in arguments or any(not group.strip() for group in groups):
            raise ValueError("Укажите одну группу или список групп.")
        return tuple(dict.fromkeys(group.strip().casefold() for group in groups))

    def get_schedule(*, groups=None, **arguments):
        if groups is None:
            return catalog.get_schedule(**arguments)
        selected = set(selected_groups(groups, arguments))
        return [row for row in catalog.get_schedule(**arguments) if (row["group"] or "").casefold() in selected]

    def get_next_lesson(*, groups=None, until=None, **arguments):
        bound = _lesson_time(until) if until else None
        if groups is None:
            candidates = catalog.get_next_lesson(**arguments)
        else:
            candidates = [
                row for group in selected_groups(groups, arguments)
                for row in catalog.get_next_lesson(group=group, **arguments)
            ]
        if bound is not None:
            candidates = [row for row in candidates if _lesson_time(row["start"]) <= bound]
        earliest = min((row["start"] for row in candidates), default=None)
        return [row for row in candidates if row["start"] == earliest]

    def search_course(course_id, query):
        found = catalog.search_course(course_id=course_id, query=query)
        if on_search is not None:
            on_search([{**item, "course_id": course_id} for item in found])
        return found

    return Tool(schedule, get_schedule), Tool(search, search_course), Tool(upcoming, get_next_lesson)
