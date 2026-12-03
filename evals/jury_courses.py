"""Course clarification and correction in a single ordinary jury chat."""

import re
from base64 import b64encode
from urllib.parse import parse_qs, urlsplit


def _cited(reply, source):
    assert [s["source_id"] for s in reply["sources"]] == [source], reply
    links = re.findall(r"\]\(([^)]+)\)", reply["answer"])
    assert any(parse_qs(urlsplit(url).query).get("source") == [source] for url in links), reply
    assert any(e["tool"] == "search_course" and e["status"] == "ok" for e in reply["trace"]), reply
    return reply["answer"]


def run(s):
    ambiguous = s.ask("Какие требования к сдаче по JOIN?")
    assert {o["id"] for o in ambiguous.get("materialOptions", [])} == {"db", "analytics"}, ambiguous
    assert not ambiguous["sources"], ambiguous

    answer = _cited(s.ask("Я имел в виду группу ПИ-22."), "analytics/guide#topic-4")
    assert "csv" in answer.casefold() and ".sql" not in answer.casefold(), answer

    answer = _cited(s.ask("Не ПИ-22, я перепутал: всё-таки ИС-21. Что сдавать им?"), "db/practicum#practice-4")
    assert all(t in answer.casefold() for t in ("inner join", "left join")), answer
    assert re.search(r"\.sql\b|sql[-‐‑– ]*файл|файл\w*[^.!?\n]{0,40}\bsql\b", answer, re.I), answer
    assert "csv" not in answer.casefold(), answer

    answer = _cited(s.ask("А есть ли ограничение на размер этого файла?"), "db/practicum#practice-4")
    assert re.search(r"размер|объ[её]м", answer, re.I), answer
    assert re.search(r"не\s+(?:указ|содерж|привед|описа|оговор|установ|упом|наш)|нет\s+(?:сведен|информац|указани)"
                     r"|отсутств\w*\s+(?:сведен|информац|упоминани)", answer, re.I), answer
    assert not re.search(r"\d[\d.,]*\s*(?:[кмг]б|[kmg]b|байт|килобайт|мегабайт)", answer, re.I), answer

    s.new_chat()
    alternative = s.context.request.post(s.base + "/api/course-materials/upload", headers=s.headers, data={
        "courseId": "db", "filename": "Другой вариант практики.md",
        "content": b64encode("По теме JOIN сдайте результат в формате PDF. Срок сдачи 18 декабря 2026 года в 15:00.".encode()).decode(),
    })
    assert alternative.status == 200, alternative.text()
    pdf_section = alternative.json()["material"]["id"] + "#1"
    conflicts = s.ask("Что сдавать по JOIN для ИС-21?")
    options = {o["source"]: o["label"] for o in conflicts["materialOptions"]}
    section = "db/practicum#practice-4"
    assert set(options) == {section, pdf_section}, conflicts
    _cited(s.choose(options[section]), section)
    deadline = _cited(s.ask("А срок в этой методичке указан?"), section)
    assert "18 декабря" not in deadline and "18.12" not in deadline, deadline
    assert re.search(r"срок|дедлайн|дат[ауы]", deadline, re.I) and re.search(r"не\s|нет|отсутств", deadline, re.I), deadline
    return ("ПИ-22 получила CSV, после исправления группы ИС-21 получила два JOIN из «Практики 4». Размер файла "
            "не указан. В отдельном чате после выбора методички агент проверил срок только в выбранном разделе.")
