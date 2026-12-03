"""Inspect structured drafts, evidence pointers, and real OOXML presentation contents."""

from io import BytesIO
import re
from urllib.parse import parse_qs, urlsplit

from pptx import Presentation

from teaching_assistant.draft_tools import MATERIALS_URL
from teaching_assistant.presentation import material_url

from evals.fixtures import read_submission

from . import Check


def grade_sources(expected, result, *, forbidden=()):
    answer = result.answer.casefold()
    targets = set(re.findall(r"\]\(<?((?:https://materials\.example\.invalid/|/api/materials\?)[^>\s)]+)>?\)",
                             answer))
    return [
        Check("linked_source", source_id in result.source_ids and (
            MATERIALS_URL + source_id.casefold() in targets or material_url("", source_id).casefold() in targets))
        for source_id in expected
    ] + [Check("forbidden_source_link", source_id.casefold() not in answer
               and material_url("", source_id).casefold() not in targets) for source_id in forbidden]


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
    except Exception:
        # Malformed ZIP/XML, missing OOXML relationship, or an invalid document.
        return False
    return {"цели", "объяснение", "пример", "задание"} <= editable_sections and all(
        source_id in links for source_id in source_ids)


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
