"""Запустить локальный GigaChat на синтетическом каталоге конкурса."""

import argparse
import json
import sys
from pathlib import Path

from .courses import Catalog
from .local_model import DEFAULT_URL, LocalModel


DATA_DIR = Path(__file__).resolve().parents[1] / "demo"
DEMO_DAY = "2026-12-02"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", default="ИС-21", help="группа в учебном каталоге")
    parser.add_argument("--question", default="Что сдавать по JOIN?")
    parser.add_argument("--local-model", default="ai-sage/GigaChat4-37B-A4B")
    parser.add_argument("--local-base-url", default=DEFAULT_URL)
    parser.add_argument("--trace", action="store_true", help="вывести события в stderr")
    args = parser.parse_args()
    model = LocalModel(args.local_model, args.local_base_url)
    catalog = Catalog(DATA_DIR, {"db", "analytics"})
    result = model.ask(catalog, args.question, DEMO_DAY, args.group)
    if args.trace:
        for event in result["trace"]:
            print(json.dumps(event, ensure_ascii=False), file=sys.stderr)
    print(result["answer"])


if __name__ == "__main__":
    main()
