"""Russian calendar dates relative to a supplied Yakutsk reference day."""

import re
from calendar import monthrange
from datetime import date, timedelta, timezone

from .courses import YAKUTSK, schedule_end


class CalendarDateQuestion(ValueError):
    """The user should choose a date before a calendar lookup or change."""


CLOCK_ZONE = (r"(?:(?:по\s+)?(?:(?:utc|gmt)(?:\s*[+-]\d+(?::\d+)?)?"
              r"|московскому\s+времени|якутскому\s+времени|москве|якутску|мск)"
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

# A date range is valid for a schedule lookup. A calendar edit still needs one unambiguous date.
_ENDPOINT = (rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}\.\d{{1,2}}(?:\.\d{{4}})?|"
             rf"\d{{1,2}}(?:-го)?\s+(?:{MONTH_NAMES})(?:\s+\d{{4}})?|"
             rf"{RELATIVE.pattern}|{WEEKDAY.pattern}|\d{{1,2}}(?:-го)?)")
_DATE_RANGE = re.compile(rf"(?<![\w.-])(?:с(?:о)?\s+)?(?P<first>{_ENDPOINT})\.?"
                         rf"(?:\s+(?:по|до)\s+|\s*[–—-]\s*)(?P<last>{_ENDPOINT})(?![\w:\-]|\.\d)")
_MONTH_PERIOD = re.compile(r"\b(?:за|на|в)\s+(?:(этот|прошлый|следующий)\s+месяц|"
                           r"(январ[ье]|феврал[ье]|март[е]?|апрел[ье]|ма[йе]|ию[нл][ье]|август[е]?|"
                           r"сентябр[ье]|октябр[ье]|ноябр[ье]|декабр[ье])(?:\s+(\d{4})\b)?)\b")


def schedule_date_range(words, anchor):
    """Resolve the range and remove its endpoints before parsing an optional time cutoff."""
    match = _DATE_RANGE.search(words)
    if not match:
        month = _MONTH_PERIOD.search(words)
        if not month:
            return None, words
        if month[1]:
            offset = {"этот": 0, "следующий": 1, "прошлый": -1}[month[1]]
            year, index = divmod(anchor.year * 12 + anchor.month - 1 + offset, 12)
            number = index + 1
        else:
            number = next(i for i, name in enumerate(MONTHS, 1) if month[2].startswith(name[:-1]))
            year = int(month[3] or anchor.year)
        try:
            window = date(year, number, 1), date(year, number, monthrange(year, number)[1])
        except ValueError:
            raise CalendarDateQuestion("Уточните год расписания.") from None
        return window, words[:month.start()] + words[month.end():]
    first, last = match["first"], match["last"]
    # Bare clocks or numbered groups are not calendar ranges.
    if all(re.fullmatch(r"\d{1,2}", token) for token in (first, last)):
        return None, words
    remaining = words[:match.start()] + " " + words[match.end():]
    try:
        end = calendar_date(last, anchor, allow_day_of_month=True)
        if end is None:
            raise ValueError
        if re.fullmatch(r"\d{1,2}(?:-го)?", first):
            start = end.replace(day=int(first.split("-")[0]))
        elif WEEKDAY.fullmatch(first) and WEEKDAY.fullmatch(last):
            start = calendar_date(first, anchor)
            end = calendar_date(last, start)
        else:
            start_anchor = end if re.search(r"\d{4}", last) and MONTH.fullmatch(first) else anchor
            start = calendar_date(first, start_anchor, allow_day_of_month=True)
            if start and re.search(r"\d{4}", first) and not re.search(r"\d{4}", last) and (MONTH.fullmatch(last) or NUMERIC.fullmatch(last)):
                end = end.replace(year=start.year)
            if start and start.month > end.month:
                # Across New Year a single written year belongs to the endpoint it accompanies.
                if not re.search(r"\d{4}", last):
                    end = end.replace(year=start.year + 1)
                elif not re.search(r"\d{4}", first):
                    start = start.replace(year=end.year - 1)
        if start is None:
            raise ValueError
        schedule_end(start, (end - start).days + 1)
    except (ValueError, OverflowError):
        raise CalendarDateQuestion("Проверьте даты периода. Конец должен быть не раньше начала, период — до 366 дней.") from None
    return (start, end), remaining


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
