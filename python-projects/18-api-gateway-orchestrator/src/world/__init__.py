"""The pretend world: a set of invented web services the gateway can learn about and call."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI

from .chaos import Chaos
from .services import (currency_app, events_app, flights_app, hotels_a_app,
                       hotels_b_app, weather_app)

# service name -> (app builder, port when run on its own)
SERVICES = {
    "weather": (weather_app, 9101),
    "flights": (flights_app, 9102),
    "hotels_a": (hotels_a_app, 9103),
    "hotels_b": (hotels_b_app, 9104),
    "currency": (currency_app, 9105),
    "events": (events_app, 9106),
}


@dataclass
class World:
    apps: dict[str, FastAPI]
    chaos: dict[str, Chaos]

    def reset(self) -> None:
        for c in self.chaos.values():
            c.reset()
            c.reset_counts()


def build_world() -> World:
    apps, chaos = {}, {}
    for name, (build, _port) in SERVICES.items():
        chaos[name] = Chaos()
        apps[name] = build(chaos[name])
    return World(apps, chaos)
