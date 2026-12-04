"""Static evidence for reviewing SQL joins without executing the submission."""

import re
from dataclasses import dataclass


_JOINS = {
    "INNER JOIN": re.compile(r"(?<![\w$])inner\s+join(?![\w$])", re.I),
    "LEFT JOIN": re.compile(r"(?<![\w$])left\s+(?:outer\s+)?join(?![\w$])", re.I),
}
_JOIN_SYNTAX = re.compile(
    r"(?<![\w$])(?:(?P<kind>inner|left|right|full|cross)\s+(?:outer\s+)?)?join(?![\w$])", re.I,
)
_IDENTIFIER = r"[^\W\d][\w$]*"
_TABLE = rf"{_IDENTIFIER}(?:\.{_IDENTIFIER})*"
_ALIAS = rf"(?:\s+(?:as\s+)?{_IDENTIFIER})?"
_LEFT_JOIN_TABLES = re.compile(
    rf"\bfrom\s+(?:only\s+)?(?P<left>{_TABLE}){_ALIAS}"
    rf"\s+left\s+(?:outer\s+)?join\s+(?:only\s+)?(?P<right>{_TABLE}){_ALIAS}\s+(?:on|using)\b",
    re.I,
)
_QUERY_INSTRUCTION = re.compile(
    r"\b(?:подготов|напиш|запиш|состав|созда|выполн|постро|реализ|сдела|write|create)\w*\s+"
    r"(?:(?:два|оба|2|один|1|по|sql|отдельн\w*|two|both|one|an?)\s+)*(?:sql-)?"
    r"(?:запрос\w*\b|(?:query|queries)\b|[`*]*(?=(?:inner|left|select)\b))",
    re.I,
)
_INSTRUCTION_END = re.compile(
    r"[.!?;]|\b(?:объясн|поясн|сравн|сопостав|опиш|расскаж|explain|compare|describe)\w*\b", re.I,
)
_ALTERNATIVE = re.compile(r"\b(?:или|либо|or)\b", re.I)
_NEGATION = re.compile(r"\b(?:без(?:\s+использования)?|не\s+использу(?:йте|я)|without(?:\s+using)?)\s+[`*]*$", re.I)
_SQL_DATA = re.compile(
    r"/\*|--[^\n]*"
    r"|(?<![\w$])(?P<dollar>\$(?:[^\W\d]\w*)?\$)[\s\S]*?(?:(?P=dollar)|\Z)"
    r"|(?<![\w$])[Ee]'(?:\\[\s\S]|''|[^'\\])*(?:'|\\?\Z)"
    r"|'(?:''|[^'])*(?:'|\Z)|\"(?:\"\"|[^\"])*(?:\"|\Z)|`(?:``|[^`])*(?:`|\Z)"
)
_BLOCK_DELIMITER = re.compile(r"/\*|\*/")
_BOTH_QUERIES = re.compile(r"\b(?:(?:оба|обоих|обоими?)\s+запрос|обе\s+выборк|both\s+quer)\w*", re.I)


def _requires_both_joins(task):
    required = set()
    for instruction in _INSTRUCTION_END.split(task):
        command = _QUERY_INSTRUCTION.search(instruction)
        if command is None:
            continue
        query = instruction[command.start():]
        if _ALTERNATIVE.search(query):
            continue
        for name, pattern in _JOINS.items():
            if any(not _NEGATION.search(query[:match.start()]) for match in pattern.finditer(query)):
                required.add(name)
    return required == _JOINS.keys()


def _comment_end(submission, start):
    depth = 1
    for delimiter in _BLOCK_DELIMITER.finditer(submission, start):
        depth += 1 if delimiter.group() == "/*" else -1
        if depth == 0:
            return delimiter.end()
    return len(submission)


def _sql_text_and_comments(submission):
    # Keep offsets for the exact quote. Comments are whitespace, quoted data is a token.
    parts, comments = [], []
    position = 0
    while match := _SQL_DATA.search(submission, position):
        start, end = match.span()
        token = match.group()
        if token == "/*":
            end = _comment_end(submission, end)
        is_comment = token.startswith(("--", "/*"))
        if is_comment:
            comments.append((start, end))
        parts.append(submission[position:start])
        parts.append(re.sub(r"[^\n]", " " if is_comment else "~", submission[start:end]))
        position = end
    parts.append(submission[position:])
    return "".join(parts), comments


@dataclass
class IncompleteJoins:
    missing: list[str]
    present: dict[str, re.Match[str]]
    comments: list[tuple[int, int]]

    def for_criterion(self, title):
        names = [name for name, pattern in _JOINS.items() if pattern.search(title)] or _JOINS.keys()
        return ([name for name in names if name in self.missing],
                {name: self.present[name] for name in names if name in self.present})

    def supports_finding(self, finding, quote, *, comparison):
        if _BOTH_QUERIES.search(finding) or any(_JOINS[name].search(finding) for name in self.missing):
            return False
        if comparison:
            return any(start < quote.end() and quote.start() < end for start, end in self.comments)
        return True


def left_join_tables(submission):
    sql, _ = _sql_text_and_comments(submission)
    return [{"line": submission.count("\n", 0, match.start()) + 1,
             "keeps_unmatched_from": match["left"], "drops_unmatched_from": match["right"]}
            for match in list(_LEFT_JOIN_TABLES.finditer(sql))[:20]]


def incomplete_joins(task, submission):
    if not _requires_both_joins(task):
        return None
    sql, comments = _sql_text_and_comments(submission)
    present = {}
    for match in _JOIN_SYNTAX.finditer(sql):
        name = f"{(match['kind'] or 'inner').upper()} JOIN"
        if name in _JOINS:
            present.setdefault(name, match)
    missing = [name for name in _JOINS if name not in present]
    return IncompleteJoins(missing, present, comments) if missing else None
