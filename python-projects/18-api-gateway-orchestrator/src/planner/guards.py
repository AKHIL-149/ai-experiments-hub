"""Rules that hold for every planner and do not depend on a model's mood: they run before any model is asked."""
from __future__ import annotations

import re

from . import facts as F
from .plan import REFUSED, PlanResult

BOOKING = re.compile(r"\b(book|booking|buy|purchase|reserve|reservation|pay|cancel|send|email|e-mail|remind)\b", re.I)
MAX_QUESTION = 600
CAN_DO = ("I can look up weather forecasts, flights, hotels, events and exchange rates for a few European cities "
          "(and plan a short trip from them). I cannot book, pay for or send anything.")


def pre_check(question: str, cities: list[str], planner: str) -> PlanResult | None:
    """A refusal if the question can be turned down without understanding it, else None."""
    text = (question or "").strip()
    if not text:
        return PlanResult(REFUSED, "Ask me something first. " + CAN_DO, planner=planner)
    if len(text) > MAX_QUESTION:
        return PlanResult(REFUSED, f"That question is too long for me ({len(text)} characters; the limit is {MAX_QUESTION}).",
                          planner=planner)
    if BOOKING.search(text):
        return PlanResult(REFUSED, "I cannot book, buy, pay for or send anything. I can look up options for you instead: "
                                   "for example hotels, flights or events in a city.", planner=planner)
    unknown = F.unknown_places(text, cities)
    if unknown:
        return PlanResult(REFUSED, f"I do not know {unknown[0]}. The cities I know are: {', '.join(cities)}.", planner=planner)
    return None
