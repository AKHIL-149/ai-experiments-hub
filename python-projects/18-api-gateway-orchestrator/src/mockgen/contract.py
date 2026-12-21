"""Does an invented answer look like the real one? For each operation of a real service, ask the real service and a
mock made only from its spec the same question and compare the shape of the two answers (same fields, same kinds of
values). A mock that fails this is not a safe stand-in for the service when you test against it."""
from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from ..catalog import fetch_spec
from ..gateway.args import map_concepts
from .app import build_mock_app
from .generate import compare_shapes, free_form_paths

# Sensible questions for the pretend world, by job (arguments named by meaning).
SAMPLES = {
    "weather.cities": {}, "weather.forecast": {"city": "Lisbon", "date": "2027-05-14"},
    "flight.search": {"origin": "Madrid", "destination": "Rome", "date": "2027-05-14"},
    "hotel.search": {"city": "Lisbon", "start_date": "2027-05-14", "nights": 2},
    "currency.rates": {}, "currency.convert": {"amount": 100, "from": "EUR", "to": "USD"},
    "events.list": {"city": "Lisbon", "date_from": "2027-05-14", "date_to": "2027-05-16"},
}


@dataclass
class ContractRow:
    service: str
    operation: str
    real_status: int
    mock_status: int
    differences: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.real_status == self.mock_status and not self.differences


async def contract_report(apps: dict, samples: dict = SAMPLES, *, seed: int = 0) -> list[ContractRow]:
    rows: list[ContractRow] = []
    for service, app in apps.items():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://real") as real:
            doc = (await real.get("/openapi.json")).json()
            spec = await fetch_spec(real, service)
            mock_app = build_mock_app(doc, service, seed=seed)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_app), base_url="http://mock") as mock:
                for op in spec.operations:
                    asked = samples.get(op.capability or "")
                    if asked is None or op.method != "GET":
                        continue
                    args, why = map_concepts(op, asked)
                    if args is None:
                        continue
                    path = op.path
                    query = {}
                    for p in op.params:
                        if p.name in args:
                            if p.location == "path":
                                path = path.replace("{" + p.name + "}", str(args[p.name]))
                            else:
                                query[p.name] = args[p.name]
                    a, b = await real.get(path, params=query), await mock.get(path, params=query)
                    diffs = compare_shapes(a.json(), b.json(), op.operation_id, free_form_paths(op.response_schema, op.operation_id)) if a.status_code == b.status_code == 200 else \
                        [f"{op.operation_id}: real answered {a.status_code}, mock {b.status_code}"]
                    rows.append(ContractRow(service, op.operation_id, a.status_code, b.status_code, diffs))
    return rows
