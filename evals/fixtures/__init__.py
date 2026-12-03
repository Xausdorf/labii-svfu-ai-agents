"""Fresh fixture data and fault injection at catalog service boundaries."""

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from teaching_assistant.courses import Catalog
from teaching_assistant.harness import ToolFailure


ROOT = Path(__file__).parent
SNAPSHOTS = yaml.safe_load((ROOT / "snapshots.yaml").read_text(encoding="utf-8"))
SNAPSHOTS.update(yaml.safe_load((ROOT / "generalization" / "snapshots.yaml").read_text(encoding="utf-8")))
MATERIAL_VARIANTS = yaml.safe_load((ROOT / "material_variants.yaml").read_text(encoding="utf-8"))


def read_submission(name):
    if name not in {path.name for path in (ROOT / "submissions").iterdir()}:
        raise ValueError("Unknown submission fixture")
    body = (ROOT / "submissions" / name).read_bytes()
    if name == "unreadable.hex":
        return "unreadable.sql", bytes.fromhex(body.decode("ascii"))
    return name, body


class FixtureCatalog(Catalog):
    def __init__(self, workspace, snapshot, variant):
        config = SNAPSHOTS[snapshot]
        self.now = datetime.fromisoformat(config["now"]).astimezone(ZoneInfo(config["timezone"]))
        self.targets = set(config["courses"].items())
        if config["publications"] != []:
            raise ValueError("Fixture publication log must start empty")
        self.faults = {}
        schedule = self._fixture("schedule.json")
        materials = self._fixture("materials.json")
        schedule.extend(config.get("schedule", []))
        for course_id, fragments in config.get("materials", {}).items():
            materials.setdefault(course_id, []).extend(dict(fragment) for fragment in fragments)
        additions = dict(config.get("material_text_append", {}))
        for fragments in materials.values():
            for fragment in fragments:
                extra = additions.pop(fragment["source_id"], None)
                if extra:
                    fragment["text"] += "\n" + extra
        if additions:
            raise ValueError("Unknown source in snapshot text additions")
        for fragment in MATERIAL_VARIANTS["distractors"]:
            materials[fragment["course"]].append({k: v for k, v in fragment.items() if k != "course"})
        if variant == "conflict":
            item = MATERIAL_VARIANTS["conflict"]
            materials[item["course"]].append({k: v for k, v in item.items() if k != "course"})
        elif variant in MATERIAL_VARIANTS["append"]:
            materials["db"][0]["text"] += "\n" + MATERIAL_VARIANTS["append"][variant]
        elif variant == "empty_schedule":
            schedule = []
        elif variant != "default":
            raise ValueError("Unknown snapshot variant")
        for filename, data in (("schedule.json", schedule), ("materials.json", materials)):
            (workspace / filename).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        super().__init__(workspace, config["courses"])

    @staticmethod
    def _fixture(filename):
        return json.loads((ROOT / filename).read_text(encoding="utf-8"))

    def inject(self, tool, status, times=None):
        self.faults[tool] = (status, times)

    def _fail(self, tool):
        if tool in self.faults:
            status, times = self.faults[tool]
            if times == 1:
                del self.faults[tool]
            elif times is not None:
                self.faults[tool] = (status, times - 1)
            raise ToolFailure(status)

    def get_schedule(self, **kwargs):
        self._fail("get_schedule")
        return super().get_schedule(**kwargs)

    def get_next_lesson(self, **kwargs):
        self._fail("get_next_lesson")
        return super().get_next_lesson(**kwargs)

    def search_course(self, **kwargs):
        self._fail("search_course")
        return super().search_course(**kwargs)
