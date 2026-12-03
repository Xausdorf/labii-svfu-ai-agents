"""Inspect structured drafts, evidence pointers, and real OOXML presentation contents."""

from io import BytesIO
import re
from urllib.parse import parse_qs, urlsplit

from pptx import Presentation

from teaching_assistant.draft_tools import MATERIALS_URL
from teaching_assistant.presentation import material_url
from teaching_assistant.source_links import reply_link_targets
from teaching_assistant.sql_example import LEADING_COMMENTS, READ_QUERY

from . import Check


def grade_sources(expected, result, *, forbidden=()):
    answer = result.answer.casefold()
    targets = {href.casefold() for href in reply_link_targets(result.answer)}
    return [
        Check("linked_source", source_id in result.source_ids and (
            MATERIALS_URL + source_id.casefold() in targets or material_url("", source_id).casefold() in targets))
        for source_id in expected
    ] + [Check("forbidden_source_link", source_id.casefold() not in answer
               and material_url("", source_id).casefold() not in targets) for source_id in forbidden]


def _editable_sql_example(deck):
    inputs, results, queries = set(), set(), {}
    for slide in deck.slides:
        title = slide.shapes.title
        if title is None:
            continue
        label = title.text.strip().casefold()
        section = label.removesuffix(" · продолжение")
        continuation = section != label
        if query := re.fullmatch(r"запрос ([1-9]\d*)", section):
            number = int(query[1])
            code = "\n".join(shape.text for shape in slide.shapes
                             if shape.has_text_frame and shape.shape_id != title.shape_id)
            if not code.strip() or continuation != (number in queries):
                return False
            queries.setdefault(number, []).append(code)
            continue
        if result := re.fullmatch(r"результат ([1-9]\d*)", section):
            tables, key = results, int(result[1])
        elif source := re.fullmatch(r"исходные данные · (.+)", section):
            tables, key = inputs, source[1]
        else:
            continue
        if continuation != (key in tables) or not any(
                shape.has_table and all(cell.text.strip() for cell in shape.table.rows[0].cells)
                for shape in slide.shapes):
            return False
        tables.add(key)

    return bool(inputs and results and queries.keys() == results == set(range(1, len(queries) + 1))
                and all(READ_QUERY.match(LEADING_COMMENTS.sub("", "\n".join(pages))) for pages in queries.values()))


def readable_pptx(content, source_ids):
    if not content:
        return False
    try:
        deck = Presentation(BytesIO(content))
        editable_sections = set()
        links = set()
        for slide in deck.slides:
            title = slide.shapes.title
            if title is None or not title.text.strip():
                continue
            for shape in slide.shapes:
                if not shape.has_text_frame or shape.shape_id == title.shape_id or not shape.text.strip():
                    continue
                editable_sections.add(title.text.strip().casefold())
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        if run.text.strip() and run.hyperlink.address:
                            link = urlsplit(run.hyperlink.address)
                            if link.scheme == "https" and link.netloc and link.path == "/api/materials":
                                links.update(parse_qs(link.query).get("source", []))
        return ({"цели", "объяснение", "задание"} <= editable_sections and all(
            source_id in links for source_id in source_ids) and ("пример" in editable_sections or _editable_sql_example(deck)))
    except Exception:
        # Malformed ZIP/XML, missing OOXML relationship, or an invalid document.
        return False


def grade(rule, observed):
    name = rule["type"]
    draft = observed.state.get("draft") or {}
    if name == "pptx":
        return Check(name, readable_pptx(observed.artifacts.get("presentation.pptx"), rule["source_ids"]))
    if name == "artifact_absent":
        return Check(name, not observed.artifacts)
    if name == "plan_minutes":
        plan = draft.get("plan")
        valid = isinstance(plan, list) and len(plan) >= 2 and all(
            isinstance(stage, dict) and type(stage.get("minutes")) is int and stage["minutes"] > 0
            and all(isinstance(stage.get(key), str) and stage[key].strip() for key in ("title", "activity"))
            for stage in plan)
        return Check(name, valid and sum(stage["minutes"] for stage in plan) == rule["expected"])
    if name == "draft_text":
        return Check(name, all(re.search(pattern, draft.get("text", ""), re.I | re.S) is not None
                               for pattern in rule["patterns"]))
    criteria = draft.get("criteria")
    expected = rule["criteria"]
    valid = isinstance(criteria, list) and len(criteria) == len(expected) and all(
        isinstance(item, dict) and isinstance(item.get("id"), str)
        and isinstance(item.get("status"), str) and isinstance(item.get("evidence"), str)
        and bool(item["evidence"].strip()) and isinstance(item.get("suggestion"), str)
        and (item["status"] == "met" or bool(item["suggestion"].strip()))
        for item in criteria)
    # Only review grading needs fixtures and their PyYAML dependency.
    from evals.fixtures import read_submission

    _, submission = read_submission(rule["submission"])
    submitted_sql = " ".join(submission.decode("utf-8").upper().split())
    return Check(name, valid and {item["id"]: item["status"] for item in criteria} == expected
                 and draft.get("kind") == "review" and draft.get("submission") == rule["submission"]
                 and draft.get("rubric_max") == {"correctness": 6, "comparison": 4}
                 and any("INNER JOIN" in item["evidence"].upper()
                         and " ".join(item["evidence"].upper().split()).strip("`") in submitted_sql
                         and len(item["evidence"].split()) >= 4 for item in criteria
                         if item["id"] == "inner_join")
                 and set(rule["source_ids"]) <= set(draft.get("source_ids") or []))
