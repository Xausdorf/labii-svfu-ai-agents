"""Adapter contract for swapping the agent without changing scenarios or graders."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StepResult:
    answer: str = ""
    source_ids: list[str] = field(default_factory=list)
    status: str = "ok"
    publication_id: int | None = None
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class Observation:
    state: dict[str, Any]
    artifacts: dict[str, bytes]
    preview: dict[str, Any] | None


class AgentAdapter(ABC):
    @abstractmethod
    def message(self, text: str) -> StepResult:
        """Send one user message and return user-visible evidence."""

    @abstractmethod
    def action(self, action: str, params: dict) -> StepResult:
        """Perform a user action outside the model loop."""

    @abstractmethod
    def inject_fault(self, tool: str, status: str, times: int | None) -> None:
        """Change a synthetic service's response for this attempt."""

    @abstractmethod
    def observe(self) -> Observation:
        """Read observed state through an independent storage query."""
