"""Russian calendar dates relative to a supplied Yakutsk reference day."""

import re
from datetime import date, timedelta, timezone

from .courses import YAKUTSK


class CalendarDateQuestion(ValueError):
    """The user should choose a date before a calendar lookup or change."""


CLOCK_ZONE = (r"(?:(?:utc|gmt)\s*[+-]\d{1,2}(?::\d{2})?"
              r"|(?:по\s+)?(?:московскому\s+времени|якутскому\s+времени|москве|якутску|мск|utc|gmt)"
              r"|z|[+-]\d{2}:\d{2})")


def clock_zone(name):
    """Resolve the zone supplied beside a clock, defaulting to the timetable's zone."""
    zone = " ".join((name or "").casefold().split()).removeprefix("по ")
    if zone in ("", "якутску", "якутскому времени"):
        return YAKUTSK
    if zone in ("мск", "москве", "московскому времени"):
        return timezone(timedelta(hours=3))
    if zone in ("z", "utc", "gmt"):
        return timezone.utc
    offset = re.fullmatch(r"(?:(?:utc|gmt)\s*)?([+-])(\d{1,2})(?::([0-5]\d))?", zone)
    if not offset or int(offset[2]) >= 24:
        raise ValueError("Некорректный часовой пояс.")
    delta = timedelta(hours=int(offset[2]), minutes=int(offset[3] or 0))
    return timezone(-delta if offset[1] == "-" else delta)


MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
MONTH_NAMES = "|".join(MONTHS)
WEEKDAYS = ("понедельник", "вторник", "сред", "четверг", "пятниц", "суббот", "воскресень")
MONTH = re.compile(rf"\b(\d{{1,2}})(?:-?го)?\s+({MONTH_NAMES})(?:\s+(\d{{4}})\b)?")
DAY_OF_MONTH = re.compile(
    rf"(?<![\w-])(\d+)-(го|е)\b(?!\s+(?:{MONTH_NAMES}|"
    r"(?:курс|семестр|корпус|этаж|кабинет|аудитори|класс|поток)\w*)\b)"
)
MONTH_WORD = re.compile(
    r"\b(?:месяц|январ|феврал|март|апрел|ма[йея]|июн|июл|август|сентябр|октябр|ноябр|декабр)\w*\b"
)
ISO = re.compile(r"(?<![\w-])(\d{4})-(\d{1,2})-(\d{1,2})(?![\w-])")
NUMERIC = re.compile(r"(?<![\w.])(\d{1,2})\.(\d{1,2})(?:\.(\d{4})(?!\d))?(?!\.\d|\w)")
WEEKDAY = re.compile(r"\b(?:(следующ\w*|прошл\w*|эт\w*|ближайш\w*)\s+)?("
                     r"понедельник(?:а|у)?|вторник(?:а|у)?|сред[ауые]|четверг(?:а|у)?|"
                     r"пятниц[ауые]|суббот[ауые]|воскресень[еяю])\b")
RELATIVE = re.compile(r"\b(позавчера|послезавтра|вчера|сегодня|завтра)(?:шн\w*)?\b")
OFFSETS = {"позавчера": -2, "вчера": -1, "сегодня": 0, "завтра": 1, "послезавтра": 2}
WEEK = re.compile(r"\b(следующ\w*|прошл\w*|эт\w*)\s+недел")


def calendar_date(text, anchor, *, allow_day_of_month=False):
    """Return the one requested date, None when omitted, or ask for clarification."""
    text = text.casefold()
    if re.search(rf"\b\d{{1,2}}(?:\s+(?:или|и|по)|\s*[–—-])\s*\d{{1,2}}\s+(?:{MONTH_NAMES})\b", text):
        raise CalendarDateQuestion("Уточните одну дату занятия. В запросе указано несколько разных дат.")
    if re.search(r"\b\d{1,2}\.\d{1,2}\.\d{1,3}\b|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", text):
        raise CalendarDateQuestion("Уточните дату в формате ДД.ММ.ГГГГ, например 02.12.2026.")
    short_days = DAY_OF_MONTH.findall(text) if allow_day_of_month else ()
    # An isolated «2-е» is ambiguous, but it can be an alternative to «9-го».
    if not any(suffix == "го" for _, suffix in short_days):
        short_days = ()
    if short_days and MONTH_WORD.search(text):
        raise CalendarDateQuestion("Уточните дату занятия. Укажите число и название месяца.")
    dates = set()
    try:
        for year, month, day in ISO.findall(text):
            dates.add(date(int(year), int(month), int(day)))
        for day, month, year in MONTH.findall(text):
            dates.add(date(int(year or anchor.year), MONTHS.index(month) + 1, int(day)))
        for day, month, year in NUMERIC.findall(text):
            dates.add(date(int(year or anchor.year), int(month), int(day)))
        dates.update(anchor.replace(day=int(day)) for day, _ in short_days)
        for match in RELATIVE.finditer(text):
            dates.add(anchor + timedelta(days=OFFSETS[match[1]]))
        for n in re.findall(r"\bчерез\s+(\d{1,4})\s+(?:день|дня|дней)\b", text):
            dates.add(anchor + timedelta(days=int(n)))
        for modifier, word in WEEKDAY.findall(text):
            index = next(i for i, stem in enumerate(WEEKDAYS) if word.startswith(stem))
            week = WEEK.search(text)
            if week and not modifier:
                modifier = week[1]
            if modifier.startswith(("прошл", "следующ", "эт")):
                weeks = -1 if modifier.startswith("прошл") else 1 if modifier.startswith("следующ") else 0
                offset = index - anchor.weekday() + 7 * weeks
            else:
                offset = (index - anchor.weekday()) % 7
            weekday = anchor + timedelta(days=offset)
            # "В среду, 2 декабря" denotes one date even if it lies beyond the coming week.
            if not dates or modifier or any(item.weekday() != index for item in dates):
                dates.add(weekday)
    except (ValueError, OverflowError):
        raise CalendarDateQuestion("Уточните дату занятия. Укажите существующую дату с четырёхзначным годом.") from None
    if len(dates) > 1:
        raise CalendarDateQuestion("Уточните одну дату занятия. В запросе указано несколько разных дат.")
    if dates:
        return dates.pop()
    if MONTH_WORD.search(text) or re.search(
        r"\b(?:на|за|с|до)\s+\d{1,2}(?:-?(?:е|го|ое)|\s+числ\w*)?\b(?![:\d])"
        r"|\b\d{1,2}[/-]\d{1,2}|\bчерез\s+\d+\s+д|\bвыходн\w*\b", text
    ):
        raise CalendarDateQuestion("Уточните дату занятия, например «2 декабря 2026» или «2026-12-02».")
    return None
