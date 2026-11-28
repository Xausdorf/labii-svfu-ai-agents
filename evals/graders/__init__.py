"""Independent hard checks and a post-hoc soft rubric."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
