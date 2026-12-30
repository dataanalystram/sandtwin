"""Workflow and recording data models (plain dataclasses, JSON round-trippable)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ACTIONS = {"goto", "fill", "click", "select", "check", "press"}


@dataclass
class Step:
    action: str
    selector: str = ""
    value: str = ""
    url: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise ValueError(f"unknown action {self.action!r}")
        if self.action == "goto" and not self.url:
            raise ValueError("goto needs url")
        if self.action in {"fill", "click", "select", "check"} and not self.selector:
            raise ValueError(f"{self.action} needs selector")


@dataclass
class Workflow:
    name: str
    steps: list[Step]
    description: str = ""

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Workflow:
        return cls(name=d["name"], description=d.get("description", ""), steps=[Step(**s) for s in d["steps"]])

    @classmethod
    def load(cls, path: str | Path) -> Workflow:
        return cls.from_dict(json.loads(Path(path).read_text()))


@dataclass
class NetCall:
    method: str
    url: str
    status: int
    resource_type: str
    request_body: Any = None
    response_json: Any = None


@dataclass
class RecordedStep:
    index: int
    action: str
    selector: str
    value: str
    url_before: str
    url_after: str
    title: str
    dom_file: str
    screenshot_file: str
    events: list[dict[str, Any]] = field(default_factory=list)
    network: list[NetCall] = field(default_factory=list)
    input_type: str = ""
    field_name: str = ""
    ok: bool = True
    error: str = ""


@dataclass
class Recording:
    app: str
    workflow: str
    base_url: str
    viewport: tuple[int, int]
    steps: list[RecordedStep]
    redaction_counts: dict[str, int] = field(default_factory=dict)
    created_at: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, default=str)

    @classmethod
    def load(cls, path: str | Path) -> Recording:
        d = json.loads(Path(path).read_text())
        steps = []
        for s in d["steps"]:
            s["network"] = [NetCall(**n) for n in s.get("network", [])]
            steps.append(RecordedStep(**s))
        d["steps"] = steps
        d["viewport"] = tuple(d["viewport"])
        return cls(**d)
