"""Report hard gates, soft rubrics, and privacy-preserving tool traces."""

import json
from hashlib import sha256
from pathlib import Path
from statistics import mean

from evals.datasets import GENERALIZATION


def _mean(values):
    values = list(values)
    return round(mean(values), 6) if values else None


def _percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    below = int(position)
    above = min(below + 1, len(ordered) - 1)
    return round(ordered[below] + (position - below) * (ordered[above] - ordered[below]), 6)


def _tokens(attempt):
    completions = attempt["llm_completions"]
    if any("total_tokens" not in x["usage"] for x in completions):
        return None
    return sum(x["usage"]["total_tokens"] for x in completions)


def _metrics(attempts, runs, dry):
    by_case = {}
    for attempt in attempts:
        by_case.setdefault(attempt["case_id"], []).append(attempt)
    latencies = [attempt["latency_seconds"] for attempt in attempts]
    known_tokens = [tokens for a in attempts if (tokens := _tokens(a)) is not None] if not dry else []
    rubric_answers = [x["answer"] for a in attempts for x in a["rubric"]]
    return {
        "cases": len(by_case),
        "attempts": len(attempts),
        "pass_at_1": _mean(a["hard_pass"] for a in attempts if a["run"] == 1),
        "pass_power_k": _mean(len(series) == runs and all(a["hard_pass"] for a in series)
                             for series in by_case.values()),
        "hard_gate_rate": _mean(a["hard_pass"] for a in attempts),
        "rubric_score": _mean(answer == "yes" for answer in rubric_answers),
        "rubric_items_scored": len(rubric_answers),
        "trajectory_accuracy": _mean(a["trajectory_accuracy"] for a in attempts),
        "latency_seconds": {"p50": _percentile(latencies, 0.50), "p95": _percentile(latencies, 0.95)},
        "mean_llm_calls": None if dry else _mean(len(a["llm_completions"]) for a in attempts),
        "mean_total_tokens": _mean(known_tokens),
        "attempts_with_token_usage": len(known_tokens),
        "attempt_errors": sum(a["error"] is not None for a in attempts),
    }


def _fingerprint(include_generalization=False):
    root = Path(__file__).resolve().parents[1]
    digest = sha256()
    for directory in ("datasets", "fixtures"):
        for path in sorted((root / directory).rglob("*")):
            if not include_generalization and path.relative_to(root / directory).parts[0] == GENERALIZATION:
                continue
            if path.is_file() and path.suffix in {".yaml", ".json", ".sql", ".hex"}:
                digest.update(path.relative_to(root).as_posix().encode() + b"\0")
                # Git checkouts on Windows may convert text fixture line endings.
                digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def _protocol(all_cases, results, adapters, args):
    outcomes = {(a["adapter"], a["case_id"], a["run"]): a for a in results}
    mode = "Проверка пайплайна с офлайн-моделью" if args.dry_run else "Запросы к конкурсному шлюзу"
    lines = ["# Протокол проверки ИИ-помощника преподавателя", "",
             mode + ".", "", f"Попыток на кейс — {args.runs}.",
             "", "## Обязательные сценарии ТЗ", "",
             "| № | Сценарий | Кейс | " + " | ".join(adapters) + " |",
             "| --- | --- | --- |" + " --- |" * len(adapters)]
    for case in sorted((c for c in all_cases if c.tz_scenario), key=lambda c: c.tz_scenario):
        actor_status = []
        for adapter in adapters:
            trials = [outcomes[adapter, case.id, i] for i in range(1, args.runs + 1)
                      if (adapter, case.id, i) in outcomes]
            if not trials:
                actor_status.append("Не запускался")
                continue
            count = sum(trial["hard_pass"] for trial in trials)
            label = "Пройден" if count == args.runs else "Провален"
            actor_status.append(f"{label} ({count}/{args.runs})")
        lines.append(f"| {case.tz_scenario} | {case.title} | `{case.id}` | " +
                     " | ".join(actor_status) + " |")

    lines += ["", "## Трасса составного запроса", ""]
    trace_case = next(c for c in all_cases if c.protocol_trace)
    for adapter in adapters:
        lines += [f"### {adapter}", ""]
        selected = [item for item in results if item["case_id"] == trace_case.id and item["adapter"] == adapter]
        if not selected:
            lines += ["Сценарий не запускался.", ""]
        for attempt in selected:
            lines += [f"Попытка {attempt['run']}", ""]
            if not attempt["trace"]:
                lines += ["Событий инструментов в этой попытке нет.", ""]
                continue
            lines += ["| Ход | ID запроса | Инструмент | Статус | ID трассы |",
                      "| --- | --- | --- | --- | --- |"]
            for event in attempt["trace"]:
                lines.append(f"| {event['turn']} | {event['request_id']} | {event['tool']} | "
                             f"{event['status']} | {event['trace_id']} |")
            lines.append("")
    lines += ["## Причины провалов Hard Gate", ""]
    for attempt in results:
        if attempt["hard_pass"]:
            continue
        failed = [f"{item['name']} (ход {item['turn']})" for item in attempt["checks"] if not item["passed"]]
        if attempt["error"]:
            failed.insert(0, attempt["error"])
        lines.append(f"- {attempt['adapter']} / {attempt['case_id']} / попытка {attempt['run']} — " +
                     ", ".join(failed))
    if all(attempt["hard_pass"] for attempt in results):
        lines.append("Все запущенные попытки прошли.")
    return "\n".join(lines) + "\n"


def write(output, all_cases, selected_cases, results, adapters, args):
    for attempt in results:
        artifacts = attempt.pop("artifact_bytes", {})
        if "presentation.pptx" in artifacts:
            folder = output / "artifacts" / attempt["adapter"] / attempt["case_id"] / str(attempt["run"])
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "presentation.pptx"
            path.write_bytes(artifacts["presentation.pptx"])
            attempt["artifact_paths"] = [path.relative_to(output).as_posix()]

    payload = {
        "schema_version": 1, "mode": "dry-run" if args.dry_run else "live",
        "runs": args.runs, "concurrency": args.jobs, "case_timeout_seconds": args.timeout,
        "judge_timeout_seconds": args.judge_timeout,
        "model": None if args.dry_run else args.model,
        "judge_model": None if args.no_judge or args.dry_run else args.judge_model,
        "fixture_fingerprint": _fingerprint(any(case.suite == GENERALIZATION for case in selected_cases)),
        "adapters": {}, "attempts": results,
    }
    for adapter in adapters:
        attempts = [a for a in results if a["adapter"] == adapter]
        payload["adapters"][adapter] = {
            "overall": _metrics(attempts, args.runs, args.dry_run),
            "suites": {suite: _metrics([a for a in attempts if a["suite"] == suite], args.runs, args.dry_run)
                       for suite in sorted({case.suite for case in selected_cases})},
        }
    (output / "summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "protocol_report.md").write_text(_protocol(all_cases, results, adapters, args), encoding="utf-8")
