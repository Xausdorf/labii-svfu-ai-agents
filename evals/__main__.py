"""Run the reproducible benchmark from the repository root with python -m evals."""

import argparse
import asyncio
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import re
from uuid import uuid4

from teaching_assistant.contest_model import MODEL_ID, TOKEN_ENV

from .datasets import GENERALIZATION, load
from .reporters import write
from .runner import ADAPTERS, evaluate


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def positive_seconds(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("expected positive finite seconds")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", choices=(*ADAPTERS, "both"), default="harness")
    parser.add_argument("--suite", action="append", help="repeat to select multiple suites")
    parser.add_argument("--case", action="append", help="repeat to select multiple cases")
    parser.add_argument("--protocol-only", action="store_true", help="select only the ten required cases")
    parser.add_argument("--runs", type=positive_int, default=1)
    parser.add_argument("--jobs", type=positive_int, default=2)
    parser.add_argument("--timeout", type=positive_seconds, default=120.0)
    parser.add_argument("--judge-timeout", type=positive_seconds, default=45.0)
    parser.add_argument("--model", default=MODEL_ID)
    parser.add_argument("--judge-model", default=MODEL_ID)
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--save-artifacts", action="store_true", help="keep PPTX from successful attempts")
    parser.add_argument("--fail-on-hard-gate", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.jobs > 16:
        parser.error("--jobs must be at most 16")
    key = os.environ.get(TOKEN_ENV, "").strip()
    if not args.dry_run and not key:
        parser.error(f"Set {TOKEN_ENV} in the environment or use --dry-run.")
    for name in (args.model, args.judge_model):
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,127}", name)
                or name.startswith(("rk_", "sk-")) or (key and key in name)):
            parser.error("Invalid model identifier.")

    all_cases = load(include_generalization=GENERALIZATION in (args.suite or []) or bool(args.case))
    if set(args.suite or []) - {c.suite for c in all_cases}:
        parser.error("Unknown suite.")
    if set(args.case or []) - {c.id for c in all_cases}:
        parser.error("Unknown case.")
    cases = [c for c in all_cases if (not args.suite or c.suite in args.suite)
             and (not args.case or c.id in args.case) and (not args.protocol_only or c.tz_scenario)]
    if not cases:
        parser.error("No cases selected.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    output = args.output or Path("eval-results") / f"{stamp}-{uuid4().hex[:6]}"
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        parser.error("--output must be a new or empty directory.")
    output.mkdir(parents=True, exist_ok=True)
    adapters = list(ADAPTERS) if args.adapter == "both" else [args.adapter]
    results = asyncio.run(evaluate(cases, adapters, args))
    write(output, all_cases, cases, results, adapters, args)
    passed = sum(result["hard_pass"] for result in results)
    print(f"Hard Gate {passed}/{len(results)}. Reports in {output.resolve()}")
    if all(result["error"] for result in results):
        return 2
    return int(args.fail_on_hard_gate and passed != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
