"""Ordered tool checks and a penalty for missed, extra, or erroneous calls."""

from . import Check


def grade(expected, events):
    actual = [(event["tool"], event["status"]) for event in events if event["actor"] == "model"]
    target = [(step, "ok") if isinstance(step, str) else (step["tool"], step["status"])
              for step in expected]
    # Longest common subsequence allows optional extra tools but penalizes duplicates and reordering.
    counts = [0] * (len(actual) + 1)
    for expected_step in target:
        previous = counts
        counts = [0]
        for index, actual_step in enumerate(actual, 1):
            counts.append(previous[index - 1] + 1 if expected_step == actual_step
                          else max(previous[index], counts[-1]))
    matched = counts[-1]
    return Check("ordered_tool_calls", matched == len(target)), matched, max(len(target), len(actual))


def forbidden(tool, events, actor="model"):
    return Check("no_forbidden_tool", all(
        event["tool"] != tool or event["actor"] != actor for event in events))
