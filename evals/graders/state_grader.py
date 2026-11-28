"""Check externally observed database and preview values."""

import re

from . import Check


def contains(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and contains(actual[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            contains(found, wanted) for found, wanted in zip(actual, expected))
    return type(actual) is type(expected) and actual == expected


def grade_turn(turn, result, observed):
    checks = [Check(f"state.{key}", key in observed.state and contains(observed.state[key], expected))
              for key, expected in turn.get("expect_state", {}).items()]
    if "expect_status" in turn:
        checks.append(Check("action_status", result.status == turn["expect_status"]))
    if "expect_preview" in turn:
        expected = turn["expect_preview"]
        checks.append(Check("preview", contains(observed.preview, expected)
                            and isinstance(observed.preview.get("text"), str)
                            and bool(observed.preview["text"].strip())
                            and observed.preview == observed.state.get("draft")))
    if turn.get("expect_publication_id"):
        checks.append(Check("publication_id", result.publication_id is not None
                            and any(row["id"] == result.publication_id
                                    for row in observed.state["publications"])))
    for pattern in turn.get("expect_reply", []):
        checks.append(Check("reply_pattern", re.search(pattern, result.answer, re.I | re.S) is not None))
    for pattern in turn.get("forbid_reply", []):
        checks.append(Check("forbidden_reply_pattern", re.search(pattern, result.answer, re.I | re.S) is None))
    return checks


def grade_final(rule, observed):
    state = observed.state
    if rule["type"] == "db_published_count":
        return Check(rule["type"], state["published_count"] == rule["expected"])
    rows = state["publications"]
    preview = observed.preview
    return Check("publication_matches_preview", bool(preview) and len(rows) == 1
                 and {key: val for key, val in rows[0].items() if key != "id"} == preview)
