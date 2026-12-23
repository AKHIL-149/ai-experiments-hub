"""The rule-based planner: no model, same question gives the same plan every time.

It reads the question with the fact extractors, decides which jobs it asks for (weather,
flights, hotels, events, currency), and fills in each job's arguments. When something needed is
missing it asks instead of guessing; when it must fill a gap (no date given) it says so in the plan's notes.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import facts as F
from .guards import CAN_DO, pre_check
from .plan import CLARIFY, MAX_STEPS, PLAN, REFUSED, Plan, PlanResult, Ref, Step

WEATHER = re.compile(r"\b(weather|forecast|rain|rains|rained|raining|rainy|temperature|umbrella|sunny|sun|sunshine|warm|hot|cold|chilly|freezing|frost|frosty|windy|stormy|storm|cloudy|drizzle|showers|humid|snow|snows|snowed|snowing|snowy|degrees)\b", re.I)
FLIGHT = re.compile(r"\b(flights?|fly|flying|airfares?|planes?|airplanes?|aeroplanes?|airlines?|(?:plane|air)\s+tickets?)\b", re.I)
HOTEL = re.compile(r"\b(hotels?|hostels?|inns?|motels?|guesthouses?|bnb|stay|stays|staying|rooms?|(?<!\bto )(?<!\bin )(?<!\bbefore )beds?|accommodation|lodging|sleep)\b", re.I)
EVENTS = re.compile(r"\b(events?|what'?s\s+on|what\s+is\s+on|things\s+to\s+do|concerts?|festivals?|activities|happening|going\s+on|nightlife|exhibitions?|gigs?|(?:anything|something)\s+(?:on|to\s+do))\b", re.I)
STRONG_TRIP = re.compile(r"\b(plan|itinerary|getaway|city\s+break|vacation|holiday)\b", re.I)
WEAK_TRIP = re.compile(r"\b(trip|visit|visiting|weekend)\b", re.I)
MAX_CITIES = 3


class RulePlanner:
    name = "rules"

    def __init__(self, cities: list[str], today: date | None = None) -> None:
        self.cities = list(cities)
        self.today = today or date.today()

    async def plan(self, question: str) -> PlanResult:
        return self.plan_sync(question)

    def plan_sync(self, question: str) -> PlanResult:
        refusal = pre_check(question, self.cities, self.name)
        if refusal:
            return refusal
        text = question.strip()

        conv = F.parse_conversion(text)
        rates = F.mentions_exchange_rates(text)
        specific = {k for k, rx in (("weather", WEATHER), ("flight", FLIGHT), ("hotel", HOTEL), ("events", EVENTS)) if rx.search(text)}
        route = F.find_route(text, self.cities)
        trip = bool(STRONG_TRIP.search(text)) or (bool(WEAK_TRIP.search(text)) and not specific and not conv and not rates)
        wants = set(specific)
        if trip and (route.destination or route.others):
            wants |= {"weather", "hotel", "events"}
            if route.origin:
                wants.add("flight")
        if not wants and not conv and not rates:
            return self._no(REFUSED, "I am not sure how to answer that with the services I can use. " + CAN_DO)

        plan = Plan(question=text)
        dates = F.parse_dates(text, self.today)
        budget = F.parse_budget(text)
        display = F.parse_display_currency(text) if not conv else None
        plan.notes += dates.notes

        if dates.past:
            return self._no(REFUSED, F.past_message(dates))
        if budget and budget.currency != "EUR":
            return self._no(CLARIFY, "Hotel and flight prices here are in euros. Could you give the budget in euros?")

        steps: list[Step] = []
        add = lambda name, args, why: steps.append(Step(f"s{len(steps) + 1}", name, args, why))
        needs_date = bool(wants & {"weather", "flight", "hotel", "events"})
        if needs_date and not dates.first:
            if month := F.vague_month(text):
                when = month if month.endswith("month") else month.title()
                return self._no(CLARIFY, f"Which date in {when} do you mean? For example: the 12th, or the last Friday.")
            sat = F.upcoming_weekday(self.today, 5)
            dates.first = dates.last = sat
            plan.notes.append(f"No date was given, so I used the next Saturday ({sat.isoformat()}).")
        places = list(route.others or ([route.destination] if route.destination else []))
        if wants & {"weather", "hotel", "events"} and not places:
            return self._no(CLARIFY, "Which city do you mean? " + f"I know: {', '.join(self.cities)}.")
        if len(places) > MAX_CITIES:
            plan.notes.append(f"I only looked at the first {MAX_CITIES} cities you named.")
            places = places[:MAX_CITIES]

        if "weather" in wants:
            days = [dates.first + timedelta(days=i) for i in range(min(dates.span_days, 3))]
            if dates.span_days > 3:
                plan.notes.append(f"The forecast covers the first 3 of {dates.span_days} days.")
            others = (len(places) * (("hotel" in wants) + ("events" in wants)) + ("flight" in wants)
                      + bool(conv or rates) + bool(display and display != "EUR" and "hotel" in wants))
            if others + len(places) * len(days) > MAX_STEPS:      # crowded: one forecast a city
                days = days[:1]
                plan.notes.append("There was a lot to look up, so the forecast covers the first day only.")
            for city in places:
                for d in days:
                    add("weather.forecast", {"city": city, "date": d.isoformat()}, f"weather in {city} on {d.isoformat()}")
        if "flight" in wants:
            if not route.origin or not route.destination:
                return self._no(CLARIFY, "Where are you flying from and to? For example: flights from Madrid to Lisbon.")
            if route.origin == route.destination:
                return self._no(CLARIFY, "The two cities are the same. Where are you flying from and to?")
            add("flight.search", {"origin": route.origin, "destination": route.destination, "date": dates.first.isoformat()},
                f"flights from {route.origin} to {route.destination} on {dates.first.isoformat()}")
        hotel_step = None
        if "hotel" in wants:
            nights, note = F.parse_nights(text, dates)
            if note:
                plan.notes.append(note)
            if nights is None:
                nights = 1
                plan.notes.append("No length of stay was given, so I looked for 1 night.")
            for city in places:
                args = {"city": city, "start_date": dates.first.isoformat(), "nights": nights}
                if budget and budget.per_night:
                    args["max_price_per_night"] = budget.amount
                add("hotel.search", args, f"hotels in {city} from {dates.first.isoformat()} for {nights} night{'s' if nights != 1 else ''}")
                hotel_step = hotel_step or steps[-1]
        if "events" in wants:
            for city in places:
                add("events.list", {"city": city, "date_from": dates.first.isoformat(), "date_to": (dates.last or dates.first).isoformat()},
                    f"what is on in {city}")
        if conv:
            amount, src, dst = conv
            add("currency.convert", {"amount": amount, "from": src, "to": dst}, f"{amount:g} {src} in {dst}")
        elif rates:
            add("currency.rates", {}, "exchange rates")
        if display and display != "EUR" and hotel_step is not None:
            add("currency.convert", {"amount": Ref(hotel_step.id, ("normalized", 0, "total_price")), "from": "EUR", "to": display},
                f"the cheapest hotel total in {display}")
            plan.notes.append(f"Hotel prices are in euros; I also converted the cheapest total to {display}.")
        if display and display != "EUR":
            plan.constraints["display_currency"] = display
        if budget and not budget.per_night:
            plan.constraints["budget_total_eur"] = budget.amount
        if budget and budget.assumed_currency:
            plan.notes.append("No currency was given for the budget, so I took euros.")
        if len(steps) > MAX_STEPS:
            return self._no(REFUSED, "That asks for too many things at once. Try fewer cities or one question at a time.")
        plan.steps = steps
        return PlanResult(PLAN, plan=plan, planner=self.name)

    def _no(self, status: str, message: str) -> PlanResult:
        return PlanResult(status, message=message, planner=self.name)
