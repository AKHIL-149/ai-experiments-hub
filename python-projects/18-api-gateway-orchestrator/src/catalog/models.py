"""What the gateway knows about an API after reading its OpenAPI spec."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


class SpecError(ValueError):
    """The spec cannot be used (wrong format, unsafe reference, too big, ...)."""


@dataclass(frozen=True)
class Param:
    name: str
    location: str            # query | path | header | cookie
    required: bool
    schema: dict
    description: str = ""


@dataclass(frozen=True)
class Operation:
    service: str
    operation_id: str
    method: str              # GET, POST, ...
    path: str
    summary: str
    description: str
    params: tuple[Param, ...]
    body_schema: dict | None
    body_required: bool
    success_status: int
    response_schema: dict | None
    tags: tuple[str, ...]
    capability: str | None   # from the x-capability extension, e.g. "hotel.search"
    deprecated: bool = False

    @property
    def tool_name(self) -> str:
        """A name a language model's function-calling accepts: letters, digits, _ and -."""
        return f"{self.service}__{self.operation_id}"

    def tool_schema(self) -> dict:
        """The operation as a function-calling definition (what the planner is shown)."""
        props: dict[str, dict] = {}
        required: list[str] = []
        for p in self.params:
            if p.location not in ("query", "path"):
                continue                      # the gateway fills headers and cookies itself
            prop = dict(p.schema)
            if p.description and "description" not in prop:
                prop["description"] = p.description
            props[p.name] = prop
            if p.required:
                required.append(p.name)
        if self.body_schema is not None:
            props["body"] = self.body_schema
            if self.body_required:
                required.append("body")
        text = self.summary or self.operation_id
        if self.description:
            text = f"{text}. {self.description}"
        return {"name": self.tool_name, "description": text,
                "parameters": {"type": "object", "properties": props, "required": required}}


@dataclass(frozen=True)
class ApiSpec:
    service: str
    title: str
    version: str
    description: str
    base_url: str
    operations: tuple[Operation, ...] = field(default_factory=tuple)


_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def check_service_name(name: str) -> str:
    if not _NAME.match(name or ""):
        raise SpecError(f"service name {name!r} must be lowercase letters, digits and _ (max 32)")
    return name
