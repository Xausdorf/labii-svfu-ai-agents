"""Run one model turn at a time against explicitly registered tools."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from inspect import signature
from typing import Any
from uuid import uuid4

from jsonschema import Draft202012Validator


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    handler: Callable[..., Any]
    # Keep disabled tools in the registry so trace names use the registered identifier.
    enabled: bool = True


@dataclass(frozen=True)
class Call:
    name: str
    arguments: dict[str, Any] | None
    # Scope and overrides come from the server, not from model arguments.
    allowed_tools: frozenset[str] | None = None
    argument_overrides: dict[str, Any] | None = None


@dataclass(frozen=True)
class Observation:
    call: Call
    value: Any = None
    error: str | None = None


Model = Callable[[str, tuple[ToolSpec, ...], tuple[Observation, ...]], Call | str]


class ToolFailure(RuntimeError):
    """Allow tools to expose a fixed failure code without exposing exception text."""

    def __init__(self, status: str, *, hint: str | None = None):
        if status not in {"timeout", "http_500", "confirmation_required", "invalid_file", "invalid_presentation"}:
            raise ValueError("Unrecognized tool failure")
        self.status = status
        self.hint = hint


def _invoke(tool: Tool | None, call: Call) -> Observation:
    if tool is None:
        return Observation(call, error="unknown_tool")
    if not tool.enabled or (call.allowed_tools is not None and call.name not in call.allowed_tools):
        return Observation(call, error="tool_not_available")

    validator = Draft202012Validator(tool.spec.parameters, format_checker=Draft202012Validator.FORMAT_CHECKER)
    if not isinstance(call.arguments, dict) or not validator.is_valid(call.arguments):
        return Observation(call, error="invalid_arguments")
    if call.argument_overrides:
        call = replace(call, arguments={**call.arguments, **call.argument_overrides})
        if not validator.is_valid(call.arguments):
            return Observation(call, error="invalid_arguments")

    try:
        signature(tool.handler).bind(**call.arguments)
    except TypeError:
        return Observation(call, error="invalid_arguments")

    try:
        return Observation(call, value=tool.handler(**call.arguments))
    except ToolFailure as error:
        return Observation(call, {"hint": error.hint} if error.hint else None, error=error.status)
    except TimeoutError:
        return Observation(call, error="timeout")
    except ValueError:
        return Observation(call, error="invalid_arguments")
    except Exception:
        # Tool failures can contain credentials or document text.
        return Observation(call, error="tool_error")


def run(
    prompt: str,
    model: Model,
    tools: Iterable[Tool],
    *,
    max_calls: int = 5,
    on_trace: Callable[[dict[str, str]], None] | None = None,
) -> str:
    """Return the model's answer. Each attempted tool call consumes one step."""
    if max_calls < 0:
        raise ValueError("max_calls must be nonnegative")
    registry: dict[str, Tool] = {}
    for tool in tools:
        if tool.spec.name in registry:
            raise ValueError(f"Duplicate tool name: {tool.spec.name}")
        registry[tool.spec.name] = tool

    specs = tuple(tool.spec for tool in registry.values() if tool.enabled)
    observations: list[Observation] = []
    request_id, trace_id = uuid4().hex, uuid4().hex
    while True:
        step = model(prompt, specs, tuple(observations))
        if isinstance(step, str):
            return step
        if not isinstance(step, Call):
            raise TypeError("Expected a Call or a final answer")
        tool = registry.get(step.name) if isinstance(step.name, str) else None
        if len(observations) >= max_calls:
            if on_trace is not None:
                on_trace({
                    "request_id": request_id, "trace_id": trace_id,
                    "tool": tool.spec.name if tool else "<unknown>", "status": "call_limit",
                })
            raise RuntimeError("Tool call limit exceeded")

        result = _invoke(tool, step)
        observations.append(result)
        if on_trace is not None:
            on_trace({
                "request_id": request_id,
                "trace_id": trace_id,
                "tool": tool.spec.name if tool else "<unknown>",
                "status": result.error or "ok",
            })
