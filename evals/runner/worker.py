"""Attempt worker. Only sanitized results and requested PPTX bytes cross stdout."""

import json
import sys
from base64 import b64encode

from evals.datasets import Case

from . import ADAPTERS, Telemetry, _execute, _judge


def emit(kind, value):
    print(json.dumps([kind, value], ensure_ascii=True), flush=True)


def main():
    config = json.loads(sys.stdin.readline())
    case = Case(**config["case"])
    dry = config["dry_run"]
    run = _execute(case, ADAPTERS[config["variant"]], config["model"], dry, config["timeout"],
                   Telemetry(emit), config["directory"])
    passed = run.error is None and bool(run.checks) and all(check.passed for _, check in run.checks)
    agent = {
        "hard_pass": passed, "error": run.error,
        "checks": [{"turn": index, "name": check.name, "passed": check.passed} for index, check in run.checks],
    }
    if passed and config["save_artifacts"] and run.observed:
        pptx = run.observed.artifacts.get("presentation.pptx")
        if pptx:
            agent["pptx"] = b64encode(pptx).decode("ascii")
    emit("agent", agent)

    rubrics = []
    if not case.judge_rubric:
        status = "not_applicable"
    elif dry or config["no_judge"]:
        status = "disabled"
    elif run.observed is None or not run.evidence:
        status = "no_evidence"
    else:
        try:
            rubrics = _judge(config["judge_model"], config["judge_timeout"], case, run,
                             Telemetry(lambda _, event: emit("judge_completion", event)))
            status = "ok"
        except TimeoutError:
            status = "timeout"
        except Exception:
            status = "judge_error"
    emit("judge", {"status": status, "rubric": rubrics})


if __name__ == "__main__":
    main()
