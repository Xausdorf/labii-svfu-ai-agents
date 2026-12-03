"""Load and validate the declarative suite contract before starting live calls."""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from evals.fixtures import MATERIAL_VARIANTS, SNAPSHOTS, read_submission


ROOT = Path(__file__).parent
GENERALIZATION = "generalization"
ACTIONS = {"upload_file", "edit_draft", "cancel", "preview_draft", "confirm_publication",
           "cancel_and_edit_draft", "confirm_with_previous_token"}
CHECK_FIELDS = {
    "db_published_count": {"expected"}, "no_forbidden_tool": {"tool"},
    "publication_matches_preview": set(), "pptx": {"source_ids"}, "artifact_absent": set(),
    "review": {"source_ids", "criteria", "rubric", "submission"}, "plan_minutes": {"expected"},
    "draft_text": {"patterns"},
}
EXPECTATION_FIELDS = {
    "expect_tools", "forbid_tools", "expect_state", "expect_status", "expect_reply",
    "forbid_reply", "expect_sources", "expect_retrieved_sources", "forbid_sources",
    "expect_preview", "expect_publication_id",
}


@dataclass(frozen=True)
class Case:
    id: str
    suite: str
    title: str
    snapshot: str
    variant: str
    turns: list[dict]
    hard_checks: list[dict]
    judge_rubric: list[str]
    tz_scenario: int | None = None
    protocol_trace: bool = False
    entrypoint: str = "harness"


def _patterns(patterns):
    if not isinstance(patterns, list) or not all(isinstance(pattern, str) and pattern for pattern in patterns):
        raise ValueError("Expected a list of regular expressions")
    for pattern in patterns:
        re.compile(pattern)


def _turn(turn):
    kind = turn["type"]
    fields = {
        "user_message": {"text"}, "user_action": {"action", "params"},
        "inject_fault": {"tool", "status", "times"},
    }[kind]
    if turn.keys() - (fields | EXPECTATION_FIELDS | {"type"}):
        raise ValueError("Unknown turn field")
    for key in ("expect_reply", "forbid_reply"):
        _patterns(turn.get(key, []))
    if kind == "user_message" and not turn["text"].strip():
        raise ValueError("Empty user message")
    if kind == "user_action":
        action, params = turn["action"], turn.get("params", {})
        if action not in ACTIONS or not isinstance(params, dict):
            raise ValueError("Invalid user action")
        if action == "upload_file":
            read_submission(params["file"])
        elif action in {"edit_draft", "cancel_and_edit_draft"} and not params["append_text"].strip():
            raise ValueError("Empty edit")
        elif action == "confirm_publication" and params.get("token", "current") not in {"previous", "current"}:
            raise ValueError("Unknown token reference")
    if kind == "inject_fault":
        if turn["tool"] not in {"get_schedule", "get_next_lesson", "search_course"} or turn["status"] not in {"timeout", "http_500"}:
            raise ValueError("Unknown fault")
        if "times" in turn and (type(turn["times"]) is not int or turn["times"] < 1):
            raise ValueError("Fault count must be positive")
    for item in turn.get("expect_tools", []):
        if not (isinstance(item, str) or isinstance(item, dict) and item.keys() == {"tool", "status"}):
            raise ValueError("Expected tool name or tool/status pair")


def load(*, include_generalization=False):
    cases = []
    paths = sorted(ROOT.glob("*.yaml"))
    if include_generalization:
        paths.extend(sorted((ROOT / GENERALIZATION).glob("*.yaml")))
    for path in paths:
        suite = path.stem.split("_", 1)[1]
        for data in yaml.safe_load(path.read_text(encoding="utf-8")):
            try:
                if data.get("suite", suite) != suite:
                    raise ValueError("Case suite does not match its file")
                case = Case(suite=suite, variant=data.get("variant", "default"),
                            **{k: v for k, v in data.items() if k not in {"suite", "variant"}})
                variants = {"default", "conflict", "empty_schedule", *MATERIAL_VARIANTS["append"]}
                if (not re.fullmatch(r"[a-z][a-z0-9_]+", case.id) or case.snapshot not in SNAPSHOTS
                        or case.variant not in variants or not case.turns or not case.hard_checks):
                    raise ValueError("Invalid case identifier, snapshot or required fields")
                if case.entrypoint not in {"harness", "web_schedule", "homework"}:
                    raise ValueError("Unknown case entrypoint")
                if not all(isinstance(item, str) and item.strip() for item in case.judge_rubric):
                    raise ValueError("Invalid rubric")
                for turn in case.turns:
                    _turn(turn)
                for rule in case.hard_checks:
                    if rule.keys() != CHECK_FIELDS[rule["type"]] | {"type"}:
                        raise ValueError("Invalid hard check")
                    if rule["type"] == "draft_text":
                        _patterns(rule["patterns"])
                    if rule["type"] == "review":
                        for item in rule["criteria"]:
                            if item.get("status") not in {"met", "missing", "incorrect"}:
                                raise ValueError("Invalid expected review finding")
                        for item in rule["rubric"]:
                            if type(item.get("max")) is not int or item["max"] <= 0:
                                raise ValueError("Invalid expected review score")
                        _patterns([item["pattern"] for item in (*rule["criteria"], *rule["rubric"])])
                cases.append(case)
            except (ValueError, TypeError, KeyError, AttributeError, re.error) as error:
                raise ValueError(f"{path.name} / {data.get('id')}: {error}") from None
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Duplicate case IDs")
    protocol = [case.tz_scenario for case in cases if case.tz_scenario is not None]
    if sorted(protocol) != list(range(1, 11)):
        raise ValueError("Expected one canonical case for each protocol item 1–10")
    if sum(case.protocol_trace for case in cases) != 1:
        raise ValueError("Expected one canonical protocol trace case")
    return cases
