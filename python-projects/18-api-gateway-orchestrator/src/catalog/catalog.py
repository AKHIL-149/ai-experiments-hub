"""All the APIs the gateway knows about, searchable and ready to hand to a language model."""
from __future__ import annotations

import re

from .models import ApiSpec, Operation, SpecError

_WORD = re.compile(r"[a-z0-9]+")
_FILLER = frozenset("a an and are at be by can do for from get has how i in is it me my of on or the to what when where which with you".split())


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower())) - _FILLER


class Catalog:
    def __init__(self) -> None:
        self._specs: dict[str, ApiSpec] = {}
        self._tools: dict[str, Operation] = {}

    def add(self, spec: ApiSpec) -> None:
        if spec.service in self._specs:
            raise SpecError(f"service {spec.service!r} is already in the catalog")
        self._specs[spec.service] = spec
        for op in spec.operations:
            self._tools[op.tool_name] = op

    def services(self) -> list[ApiSpec]:
        return list(self._specs.values())

    def spec(self, service: str) -> ApiSpec:
        return self._specs[service]

    def operations(self) -> list[Operation]:
        return list(self._tools.values())

    def get(self, tool_name: str) -> Operation | None:
        return self._tools.get(tool_name)

    def by_capability(self, capability: str) -> list[Operation]:
        """Every operation that does the same job (stand-ins for each other when one fails)."""
        return [o for o in self._tools.values() if o.capability == capability]

    def tool_schemas(self, *, only: list[str] | None = None) -> list[dict]:
        ops = [self._tools[n] for n in only if n in self._tools] if only is not None else self.operations()
        return [o.tool_schema() for o in ops if not o.deprecated]

    def search(self, text: str, limit: int = 8) -> list[Operation]:
        """The operations whose words overlap the question most (for catalogs too big to show whole)."""
        q = _words(text)
        scored = []
        for op in self._tools.values():
            hay = _words(" ".join([op.summary, op.description, op.operation_id.replace("_", " "),
                                   op.capability or "", " ".join(op.tags),
                                   " ".join(p.name for p in op.params)]))
            score = len(q & hay)
            if score:
                scored.append((-score, op.tool_name, op))
        return [op for *_, op in sorted(scored)[:limit]]

    def describe(self) -> str:
        """A plain-words list, for people."""
        lines = []
        for spec in self._specs.values():
            lines.append(f"{spec.title} ({spec.service}, v{spec.version})")
            for op in spec.operations:
                lines.append(f"  {op.method} {op.path} - {op.summary or op.operation_id}")
        return "\n".join(lines)
