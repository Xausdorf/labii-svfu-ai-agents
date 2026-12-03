"""Dates shown in group notices keep the precision supplied by the teacher."""

import re

from .account_errors import AccountError
from .calendar_dates import ISO, MONTH, NUMERIC, RELATIVE, WEEKDAY, CalendarDateQuestion, calendar_date


DATE = re.compile(
    rf"(?P<prefix>\bдо\s+)?(?P<day>{ISO.pattern}|{MONTH.pattern}|{NUMERIC.pattern}|{RELATIVE.pattern}|{WEEKDAY.pattern})"
    r"(?P<clock>(?:\s+года)?(?:,?\s+(?:в\s+)?\d{1,2}:\d{2}(?:\s+(?:по\s+Якутску|по\s+Москве|МСК|UTC))?)?)", re.I,
)
CLOCK = re.compile(r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b")


def _stable_date(match, anchor_date):
    day = match["day"]
    try:
        resolved = calendar_date(day, anchor_date)
    except CalendarDateQuestion as error:
        raise AccountError(str(error), 422) from None
    if ":" in match["clock"] and not CLOCK.search(match["clock"]):
        raise AccountError("Проверьте время объявления.", 422)
    if resolved and (RELATIVE.fullmatch(day.casefold()) or WEEKDAY.fullmatch(day.casefold())):
        day = resolved.strftime("%d.%m.%Y")
    return (match["prefix"] or "") + day + match["clock"]


def stable_announcement_text(content, anchor_date):
    return DATE.sub(lambda match: _stable_date(match, anchor_date), content)


def announcement_date(question, anchor_date):
    dates = [_stable_date(match, anchor_date) for match in DATE.finditer(question)]
    if not dates:
        dates = [match[0] for match in CLOCK.finditer(question)]
    value = " · ".join(dict.fromkeys(dates))
    return value if len(value) <= 160 else ""


def replace_announcement_date(body, old_date, new_date):
    """Only update a unique, complete occurrence of the old event date."""
    matches = list(DATE.finditer(body)) or list(CLOCK.finditer(body))
    exact = [match for match in matches if match[0] == old_date]
    if len(exact) != 1:
        return body
    match, = exact
    return body[:match.start()] + new_date + body[match.end():]
