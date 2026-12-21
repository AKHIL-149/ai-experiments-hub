"""Putting the results of a run together into one answer, in plain words.

No model is involved: the wording is fixed, every number comes from a step's result, and anything that
could not be found is said so instead of being filled in. The answer also checks the plan's constraints
(a total budget) against what was found."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ..gateway.story import NAMES
from ..planner.plan import Plan, Ref
from .run import OK, RunResult, StepRun

MAX_EVENTS_SHOWN = 4


def who(service: str | None) -> str:
    return NAMES.get(service or "", (service or "a service").replace("_", " "))


def day(text: str) -> str:
    try:
        return date.fromisoformat(text).strftime("%a %d %b")
    except (TypeError, ValueError):
        return str(text)


def money(eur: float) -> str:
    """Small amounts in cents, larger in euros."""
    return f"{eur * 100:.1f} cents" if eur < 1 else f"{eur:.2f} euros"


def ago(seconds: float) -> str:
    s = int(seconds)
    if s < 90:
        return f"{s} second{'s' if s != 1 else ''} ago"
    if s < 5400:
        return f"{round(s / 60)} minutes ago"
    return f"{round(s / 3600)} hours ago"


def euros(x) -> str:
    return f"{float(x):,.2f}".rstrip("0").rstrip(".") if float(x) != int(float(x)) else f"{int(float(x)):,}"


@dataclass
class Check:
    name: str
    ok: bool | None            # None: could not be checked
    message: str

    def to_dict(self) -> dict:
        return {"name": self.name, "ok": self.ok, "message": self.message}


@dataclass
class Answer:
    question: str
    headline: str
    lines: list[str] = field(default_factory=list)       # one per step that worked, in plan order
    problems: list[str] = field(default_factory=list)    # what could not be found, and why
    checks: list[Check] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # assumptions the planner made
    complete: bool = False                               # every step worked
    cost: str = ""                                       # what this run cost and what the cache saved (empty if not tracked)

    @property
    def text(self) -> str:
        out = [self.headline, *[f"- {l}" for l in self.lines]]
        out += [f"- NOT FOUND: {p}" for p in self.problems]
        out += [f"* {c.message}" for c in self.checks]
        if self.cost:
            out.append(f"Cost: {self.cost}")
        out += [f"(Note: {n})" for n in self.notes]
        return "\n".join(out)

    def to_dict(self) -> dict:
        return {"question": self.question, "headline": self.headline, "lines": self.lines, "problems": self.problems,
                "checks": [c.to_dict() for c in self.checks], "notes": self.notes, "complete": self.complete, "cost": self.cost, "text": self.text}


def _line(plan_step, run: StepRun) -> str:
    text = _core(plan_step, run)
    if run.cache == "stale":
        text += f" [an earlier answer from {ago(run.age_s)}, because the service did not respond]"
    return text


def _core(plan_step, run: StepRun) -> str:
    n, name = run.normalized, run.name
    a = run.args
    via = f" ({who(run.service)} answered because {who(run.tried[0].split('__')[0])} was not responding)" if run.via_fallback and run.tried else ""
    if name == "weather.forecast":
        return (f"{n['city']} on {day(n['date'])}: {n['summary']}, {n['low_c']} to {n['high_c']} °C, "
                f"{n['rain_chance_pct']}% chance of rain")
    if name == "flight.search":
        head = f"Flights {a['origin']} to {a['destination']} on {day(a['date'])}: "
        if not n:
            return head + "none found"
        best = min(n, key=lambda f: f["price_eur"])
        return head + f"{len(n)} found, cheapest {best['airline']} at {best['departs']} for {euros(best['price_eur'])} euros"
    if name == "hotel.search":
        nights = a.get("nights", 1)
        head = f"Hotels in {a['city']} from {day(a['start_date'])} for {nights} night{'s' if nights != 1 else ''}: "
        if not n:
            return head + "none match" + (" (try a higher price limit)" if "max_price_per_night" in a else "") + via
        best = min(n, key=lambda h: h["total_price"])
        return (head + f"{len(n)} found, cheapest {best['name']} ({best['stars']} stars) at {euros(best['total_price'])} euros "
                f"in total ({euros(best['price_per_night'])} a night){via}")
    if name == "events.list":
        head = f"Events in {a['city']} ({day(a['date_from'])} to {day(a['date_to'])}): "
        if not n:
            return head + "nothing on"
        shown = [f"{e['name']} on {day(e['date'])} ({'free' if not e['price_eur'] else euros(e['price_eur']) + ' euros'})"
                 for e in n[:MAX_EVENTS_SHOWN]]
        more = f", and {len(n) - MAX_EVENTS_SHOWN} more" if len(n) > MAX_EVENTS_SHOWN else ""
        return head + f"{len(n)} found: " + "; ".join(shown) + more
    if name == "currency.convert":
        if "amount" in run.from_refs:
            return f"The cheapest hotel total, {euros(n['amount'])} {n['from']}, is about {euros(n['result'])} {n['to']}"
        return f"{euros(n['amount'])} {n['from']} is {euros(n['result'])} {n['to']}"
    if name == "currency.rates":
        return "Rates against the euro: " + ", ".join(f"{k} {v:g}" for k, v in n["rates"].items() if k != n["base"])
    return f"{run.why or name}: done"


def _budget_check(plan: Plan, run: RunResult) -> Check | None:
    budget = plan.constraints.get("budget_total_eur")
    if budget is None:
        return None
    hotels = [s for s in run.steps if s.name == "hotel.search"]
    flights = [s for s in run.steps if s.name == "flight.search"]
    parts, missing = [], []
    for s in hotels:
        if s.status == OK and s.normalized:
            parts.append((f"cheapest hotel in {s.args['city']}", min(h["total_price"] for h in s.normalized)))
        else:
            missing.append(f"hotel in {s.args.get('city', '?')}" if s.args else "a hotel")
    for s in flights:
        if s.status == OK and s.normalized:
            parts.append((f"cheapest flight to {s.args['destination']}", min(f["price_eur"] for f in s.normalized)))
        else:
            missing.append("a flight")
    label = f"Budget of {euros(budget)} euros"
    if missing or not parts:
        return Check("budget", None, f"{label}: could not be checked, because I have no price for {', '.join(missing) or 'a hotel'}.")
    total = round(sum(p for _, p in parts), 2)
    sums = " + ".join(f"{euros(p)} ({l})" for l, p in parts) if len(parts) > 1 else f"The {parts[0][0]} costs"
    sums = sums + (" =" if len(parts) > 1 else "")
    note = " Events are not counted."
    if total <= budget:
        return Check("budget", True, f"{label}: within budget. {sums} {euros(total)} euros, {euros(round(budget - total, 2))} to spare.{note}")
    return Check("budget", False, f"{label}: over budget. {sums} {euros(total)} euros, {euros(round(total - budget, 2))} too much.{note}")


def _cost_text(run: RunResult) -> str:
    spent, saved = run.cost_eur, run.saved_eur
    hits, shared, stale = run.count("hit"), run.count("shared"), run.count("stale")
    if not (spent or saved or hits or shared or stale):
        return ""
    paid = sum(1 for s in run.steps if s.cost_eur > 0)
    parts = [f"{money(spent)} for {paid} paid lookup{'s' if paid != 1 else ''}" if paid else "nothing was paid for"]
    free = hits + shared
    if free:
        parts.append(f"{free} answer{'s' if free != 1 else ''} came from the cache or a shared call and saved {money(saved)}")
    if stale:
        parts.append(f"{stale} answer{'s were older ones' if stale != 1 else ' was an older one'}, used because the service did not respond")
    return "; ".join(parts) + "."


def build_answer(plan: Plan, run: RunResult) -> Answer:
    if run.refused:
        return Answer(plan.question, "I did not run this plan because it did not pass the checks.", problems=list(run.problems))
    ok = [s for s in run.steps if s.status == OK]
    ans = Answer(plan.question, "", notes=list(plan.notes), complete=run.ok)
    by_id = {s.id: s for s in plan.steps}
    for s in run.steps:
        if s.status == OK:
            ans.lines.append(_line(by_id[s.id], s))
        else:
            what = s.why or s.name
            ans.problems.append(f"{what}: {s.message or s.kind or 'no answer'}")
    check = _budget_check(plan, run)
    if check:
        ans.checks.append(check)
    shown = plan.constraints.get("display_currency")
    if shown and not any(s.name == "currency.convert" for s in run.steps) and any(s.name == "hotel.search" for s in run.steps):
        ans.checks.append(Check("display_currency", None, f"Prices are in euros; I could not convert them to {shown}."))
    ans.cost = _cost_text(run)
    total = len(run.steps)
    ans.headline = (f"Here is what I found ({total} lookup{'s' if total != 1 else ''}, all worked)." if run.ok else
                    f"Here is what I found ({len(ok)} of {total} lookups worked)." if ok else
                    "I could not find anything: none of the lookups worked.")
    return ans
