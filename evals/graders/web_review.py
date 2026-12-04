"""Content check for §5.10 and the two-line inner_only.sql acceptance submission."""

import re


def check_inner_only_review(review):
    queries, comparison = review["items"]
    query_note = queries["comment"].casefold()
    comparison_note = comparison["comment"].casefold()
    done, separator, missing = query_note.partition("недочёты\n")
    assert done.startswith("выполнено\n") and separator, queries
    assert type(queries["score"]) is int and 0 < queries["score"] < review["criteria"][0]["max"], queries
    observation = re.sub("«[^»]+»", "", done, flags=re.S)
    assert re.search(r"inner\s+join|внутренн\w*\s+соедин|соедин|связыва", observation), observation
    assert re.search(r"верн|правильн|корректн|соответству|использ|совпад|выполн|реализ|соедин|связыва", observation), observation
    assert not re.search(r"неверн|некоррект|невозможн|не\s+(?:выполн|правил|использ|реализ)", observation), observation
    submission_lines = review["text"].casefold().splitlines()
    join_line = next(i for i, line in enumerate(submission_lines, 1) if "inner join" in line)
    assert join_line in queries["lines"], queries
    quotes = re.findall("«([^»]+)»", done, re.S)
    assert any("inner join" in quote and "lessons.course_id" in quote and "courses.id" in quote
               and " ".join(quote.split()) in " ".join(review["text"].casefold().split()) for quote in quotes), quotes
    assert re.search(r"left\s+(?:outer\s+)?join|лев\w*\s+соедин", missing), missing
    reversed_advice = (r"(?:^|[.!?]\s+)(?:выполн|добав|напиш|написа|состав|созда)\w*\s+(?:ещ[её]\s+)?"
                       r"втор\w*\s+(?:требуем\w*\s+)?запрос\s+(?:с\s+|как\s+)?inner\s+join")
    assert not re.search(reversed_advice, missing), missing
    assert "выполнено\n" not in comparison_note and comparison_note.startswith("недочёты\n"), comparison
    assert re.search(r"сравн|сопостав|различ", comparison_note) and comparison["score"] == 0, comparison
    for omission in (missing, comparison_note):
        assert re.search(r"отсутств|пропу[щс]|недоста|не\s+(?:пред|выполн|прив|опис|сопостав|срав|хват|напис|показ|реализ|рассмотр)|"
                         r"\bнет\b|добав|дополн|нужно|следует|необходимо|напишите|постройте|сравните|объясните|поясните",
                         omission), omission
    full_text = "\n".join((query_note, comparison_note, review.get("summary", "").casefold()))
    assert not re.search(r"нет (?:ни )?(?:sql[- ])?файла|файл\w* не (?:прилож|представ|передан)|"
                         r"(?:работа содержит|в работе есть|в работе представлены|приведены|представлены) (?:два|оба) запроса",
                         full_text), full_text
