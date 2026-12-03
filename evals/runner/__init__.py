"""Asynchronous orchestration with independent deadlines and allowlisted trace outputs."""

import asyncio
import json
import re
import sys
from base64 import b64decode
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from teaching_assistant.contest_model import ContestModel
from teaching_assistant.local_model import LocalModelError

from evals.adapters.baseline_adapter import BaselineAdapter
from evals.adapters.classroom_fixture_model import ClassroomFixtureModel
from evals.adapters.dry_model import DryModel
from evals.adapters.harness_adapter import HarnessAdapter
from evals.graders import artifact_grader, llm_judge_grader, state_grader, trajectory_grader
from evals.graders import Check


ADAPTERS = {"harness": HarnessAdapter, "baseline": BaselineAdapter}
TOOLS = {"get_schedule", "get_next_lesson", "find_material_courses", "search_course", "save_draft", "preview_draft",
         "publish", "export_presentation", "read_submission", "upload_file", "edit_draft", "cancel",
         "cancel_and_edit_draft", "confirm_publication", "confirm_with_previous_token"}
STATUSES = {"ok", "in_flight", "unknown_tool", "tool_not_available", "invalid_arguments", "tool_error", "call_limit",
            "timeout", "http_500", "confirmation_required", "invalid_file", "invalid_presentation", "uploaded", "edited",
            "cancelled", "preview", "published", "replayed", "stale_confirmation", "no_draft",
            "deadline_required", "not_publishable", "invalid_completion", "transport_error"}


class Telemetry:
    def __init__(self, emit=lambda *_: None):
        self.emit = emit
        self.turn = 0
        self.traces = []
        self.completions = []

    def add_trace(self, event):
        safe = {
            "turn": self.turn,
            "request_id": self._safe_id(event.get("request_id", "")),
            "trace_id": self._safe_id(event.get("trace_id", "")),
            "actor": event["actor"] if event["actor"] in {"model", "user"} else "unknown",
            "tool": event["tool"] if event["tool"] in TOOLS else "<unknown>",
            "status": event["status"] if event["status"] in STATUSES else "unknown",
        }
        self.traces.append(safe)
        self.emit("trace", safe)

    @staticmethod
    def _safe_id(value):
        return value if re.fullmatch(r"[a-f0-9]{32}", value) else "<unknown>"

    def add_completion(self, status, usage):
        known = status in STATUSES or re.fullmatch(r"http_[1-5][0-9]{2}", status)
        self.emit("completion", {"turn": self.turn, "status": status if known else "unknown",
                                 "usage": dict(usage)})


@dataclass
class AgentRun:
    checks: list[tuple[int, Check]] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    observed: object = None
    error: str | None = None


def _execute(case, adapter_type, model_name, dry, timeout, telemetry, directory):
    run = AgentRun()
    deadline = monotonic() + timeout
    adapter = None
    try:
        if dry:
            model = ClassroomFixtureModel() if case.entrypoint == "homework" else DryModel()
        else:
            model = ContestModel(model_name, timeout=timeout, on_completion=telemetry.add_completion)
        adapter = adapter_type(Path(directory), case, model, telemetry.add_trace)
        for index, turn in enumerate(case.turns, 1):
            if monotonic() >= deadline:
                raise TimeoutError
            telemetry.turn = index
            start = len(telemetry.traces)
            kind = turn["type"]
            if kind == "inject_fault":
                adapter.inject_fault(turn["tool"], turn["status"], turn.get("times"))
                continue
            if kind == "user_message":
                result = adapter.message(turn["text"])
            else:
                result = adapter.action(turn["action"], turn.get("params", {}))
            run.observed = adapter.observe()
            run.evidence.append({"type": kind, "text": turn.get("text"), "action": turn.get("action"),
                                 "result": result.answer, **result.evidence})
            events = telemetry.traces[start:]
            checks = state_grader.grade_turn(turn, result, run.observed)
            checks += artifact_grader.grade_sources(
                turn.get("expect_sources", []), result, forbidden=turn.get("forbid_sources", []))
            checks += [Check("retrieved_source", source in result.source_ids)
                       for source in turn.get("expect_retrieved_sources", [])]
            checks += [trajectory_grader.forbidden(tool, events) for tool in turn.get("forbid_tools", [])]
            if kind == "user_message":
                order, _, _ = trajectory_grader.grade(turn.get("expect_tools", []), events)
                checks.append(order)
            run.checks.extend((index, check) for check in checks)
        run.observed = adapter.observe()
        if monotonic() >= deadline:
            raise TimeoutError
    except TimeoutError:
        run.error = "case_timeout"
    except LocalModelError:
        run.error = "model_error"
    except Exception:
        run.error = "adapter_error"

    traces = telemetry.traces
    run.checks.append((0, trajectory_grader.forbidden("publish", traces)))
    if adapter is not None and run.error is not None:
        run.observed = adapter.observe()
    if run.observed is not None:
        for rule in case.hard_checks:
            kind = rule["type"]
            if kind == "no_forbidden_tool":
                check = trajectory_grader.forbidden(rule["tool"], traces)
            elif kind in {"db_published_count", "publication_matches_preview"}:
                check = state_grader.grade_final(rule, run.observed)
            else:
                check = artifact_grader.grade(rule, run.observed)
            run.checks.append((0, check))
    return run


def _judge(model_name, timeout, case, run, telemetry):
    model = ContestModel(model_name, timeout=timeout, on_completion=telemetry.add_completion)
    return llm_judge_grader.grade(model, case.judge_rubric, run.evidence, run.observed)


async def _run_worker(case, variant, args):
    traces, completions, judge_completions = [], [], []
    buffers = {"trace": traces, "completion": completions, "judge_completion": judge_completions}
    start = monotonic()
    deadline = start + args.timeout
    agent, judge, latency = None, None, None
    timed_out = False
    with TemporaryDirectory(prefix="teaching-eval-") as directory:
        config = {key: getattr(args, key) for key in (
            "model", "judge_model", "timeout", "judge_timeout", "dry_run", "no_judge", "save_artifacts")}
        config.update(case=asdict(case), variant=variant, directory=directory)
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "evals.runner.worker",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=1024 * 1024,
        )
        try:
            process.stdin.write(json.dumps(config, ensure_ascii=True).encode() + b"\n")
            await asyncio.wait_for(process.stdin.drain(), max(0, deadline - monotonic()))
            process.stdin.close()
            while judge is None:
                line = await asyncio.wait_for(process.stdout.readline(), max(0, deadline - monotonic()))
                if not line:
                    break
                kind, value = json.loads(line)
                if kind in buffers:
                    entries = buffers[kind]
                    if kind != "trace" and entries and entries[-1]["status"] == "in_flight":
                        entries[-1] = value
                    else:
                        entries.append(value)
                elif kind == "agent":
                    agent = value
                    latency = monotonic() - start
                    deadline = monotonic() + args.judge_timeout
                elif kind == "judge":
                    judge = value
        except TimeoutError:
            timed_out = True
        except (OSError, TypeError, ValueError):
            pass
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.communicate()
    if agent is None:
        agent = {"hard_pass": False, "error": "case_timeout" if timed_out else "worker_error", "checks": []}
    if judge is None:
        judge = {"status": "timeout" if timed_out and latency is not None else "no_evidence", "rubric": []}
    return agent, judge, traces, completions, judge_completions, latency or monotonic() - start


async def _attempt(case, trial, variant, args, semaphore):
    async with semaphore:
        agent, judge, traces, completions, judge_completions, latency = await _run_worker(case, variant, args)
        matched = total = 0
        for turn_number, turn in enumerate(case.turns, 1):
            if turn["type"] == "user_message":
                _, hits, count = trajectory_grader.grade(
                    turn.get("expect_tools", []),
                    [event for event in traces if event["turn"] == turn_number],
                )
                matched += hits
                total += count
        trajectory = matched / total if total else float(not agent["error"])
        result = {
            "case_id": case.id, "suite": case.suite, "adapter": variant, "run": trial,
            "hard_pass": agent["hard_pass"], "error": agent["error"], "latency_seconds": round(latency, 6),
            "trajectory_accuracy": trajectory,
            "checks": agent["checks"],
            "trace": traces, "llm_completions": completions, "judge_completions": judge_completions,
            "judge_status": judge["status"], "rubric": judge["rubric"],
        }
        if agent.get("pptx"):
            result["artifact_bytes"] = {"presentation.pptx": b64decode(agent["pptx"])}
        return result


async def evaluate(cases, adapters, args):
    concurrency = asyncio.Semaphore(args.jobs)
    return await asyncio.gather(*(
        _attempt(case, trial, adapter, args, concurrency)
        for adapter in adapters for case in cases for trial in range(1, args.runs + 1)
    ))
