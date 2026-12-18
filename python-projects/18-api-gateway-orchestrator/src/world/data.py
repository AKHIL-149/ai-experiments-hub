"""The pretend world: fixed, invented data that every service draws from.

Nothing here is real. The same question always gets the same answer (values come
from a hash of the question, never from the clock or a random generator), so a
test or a demo can be repeated exactly.
"""
from __future__ import annotations

import hashlib
import math
from datetime import date

# city key -> (display name, country, latitude, longitude, yearly mean C, seasonal swing C, price tier)
CITIES: dict[str, tuple[str, str, float, float, float, float, float]] = {
    "lisbon": ("Lisbon", "Portugal", 38.72, -9.14, 17.5, 6.0, 1.00),
    "porto": ("Porto", "Portugal", 41.15, -8.61, 15.5, 6.0, 0.85),
    "madrid": ("Madrid", "Spain", 40.42, -3.70, 15.0, 10.0, 1.05),
    "barcelona": ("Barcelona", "Spain", 41.39, 2.17, 16.5, 8.0, 1.15),
    "paris": ("Paris", "France", 48.86, 2.35, 12.0, 8.5, 1.55),
    "rome": ("Rome", "Italy", 41.90, 12.50, 16.0, 8.5, 1.20),
    "berlin": ("Berlin", "Germany", 52.52, 13.40, 10.0, 9.5, 1.10),
    "london": ("London", "United Kingdom", 51.51, -0.13, 11.0, 6.5, 1.70),
}

# Units of currency per 1 EUR.
RATES: dict[str, float] = {
    "EUR": 1.0, "USD": 1.08, "GBP": 0.85, "CHF": 0.96, "JPY": 163.5, "INR": 90.2,
}

AIRLINES = ["Aerolux", "BlueJet", "NorthWing", "Sunpath", "Riverair"]
HOTEL_WORDS_A = ["Grand", "Central", "Garden", "Riverside", "Old Town", "Plaza", "Harbour", "Hillside"]
HOTEL_WORDS_B = ["Cosy", "Urban", "Maple", "Skyline", "Courtyard", "Lantern", "Park", "Market"]
HOTEL_KINDS = ["Hotel", "Inn", "Suites", "House", "Lodge"]
EVENT_TEMPLATES = [
    ("Street food festival", "food", 0.0),
    ("Jazz night", "music", 18.0),
    ("Old town walking tour", "tour", 15.0),
    ("Open-air cinema", "film", 9.0),
    ("Art museum late opening", "art", 12.0),
    ("Craft market", "shopping", 0.0),
    ("Football match", "sport", 35.0),
    ("Orchestra in the park", "music", 25.0),
]


class UnknownCity(KeyError):
    """The name is not one of the cities of the pretend world."""


def h(*parts: object) -> int:
    """A stable whole number from the parts (the same parts always give the same number)."""
    text = "|".join(str(p) for p in parts)
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def city_key(name: str) -> str:
    key = (name or "").strip().lower()
    if key not in CITIES:
        raise UnknownCity(name)
    return key


def parse_day(text: str) -> date:
    return date.fromisoformat(text)


def haversine_km(a: str, b: str) -> float:
    _, _, la1, lo1, *_ = CITIES[a]
    _, _, la2, lo2, *_ = CITIES[b]
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = p2 - p1, math.radians(lo2 - lo1)
    x = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(x))


def weather_for(city: str, day: date) -> dict:
    key = city_key(city)
    name, _, _, _, mean, swing, _ = CITIES[key]
    season = -math.cos(2 * math.pi * (day.timetuple().tm_yday - 15) / 365.0)  # cold in January
    noise = (h("wx", key, day.isoformat()) % 7) - 3
    high = round(mean + swing * season + 4 + noise)
    low = high - 5 - (h("wl", key, day.isoformat()) % 4)
    rain = min(95, max(5, round(40 - 25 * season + ((h("wr", key, day.isoformat()) % 31) - 15))))
    if rain >= 60:
        summary = "rainy"
    elif high >= 26:
        summary = "hot and sunny"
    elif rain <= 20:
        summary = "sunny"
    else:
        summary = "mixed, some cloud"
    return {"city": name, "date": day.isoformat(), "high_c": high, "low_c": low,
            "rain_chance_pct": rain, "summary": summary}


def flights_for(origin: str, destination: str, day: date) -> list[dict]:
    o, d = city_key(origin), city_key(destination)
    if o == d:
        raise ValueError("origin and destination are the same city")
    km = haversine_km(o, d)
    out = []
    for i in range(4):
        n = h("fl", o, d, day.isoformat(), i)
        depart_min = 6 * 60 + i * 4 * 60 + (n % 50)
        duration = round(40 + km / 13.0 + (n >> 8) % 15)
        price = round((38 + km * 0.085) * (0.8 + (n >> 16) % 60 / 100.0), 2)
        out.append({
            "flight_id": f"{AIRLINES[n % len(AIRLINES)][:2].upper()}{100 + n % 900}",
            "airline": AIRLINES[n % len(AIRLINES)],
            "origin": CITIES[o][0], "destination": CITIES[d][0], "date": day.isoformat(),
            "departs": f"{depart_min // 60 % 24:02d}:{depart_min % 60:02d}",
            "duration_min": duration, "price_eur": price,
        })
    return sorted(out, key=lambda f: f["price_eur"])


def hotels_for(city: str, day: date, nights: int, *, supplier: str) -> list[dict]:
    """Five hotels per city. Supplier "a" and "b" are two different companies with their own lists."""
    key = city_key(city)
    name, _, _, _, _, _, tier = CITIES[key]
    words = HOTEL_WORDS_A if supplier == "a" else HOTEL_WORDS_B
    factor = 1.0 if supplier == "a" else 1.06
    out = []
    for i in range(5):
        n = h("ho", supplier, key, i)
        stars = 2 + n % 4
        base = (28 + 22 * stars) * tier * factor
        wobble = 0.92 + (h("hp", supplier, key, i, day.isoformat()) % 17) / 100.0
        per_night = round(base * wobble, 2)
        out.append({
            "hotel_id": f"{supplier.upper()}-{key[:3].upper()}-{i + 1}",
            "name": f"{words[n % len(words)]} {HOTEL_KINDS[(n >> 4) % len(HOTEL_KINDS)]} {name}",
            "city": name, "stars": stars, "rating": round(6.5 + (n >> 8) % 30 / 10.0, 1),
            "price_per_night_eur": per_night, "nights": nights,
            "total_eur": round(per_night * nights, 2), "check_in": day.isoformat(),
        })
    return sorted(out, key=lambda x: x["price_per_night_eur"])


def events_for(city: str, start: date, end: date) -> list[dict]:
    key = city_key(city)
    name = CITIES[key][0]
    out = []
    day = start
    count = 0
    while day <= end and count < 60:
        n = h("ev", key, day.isoformat())
        for j in range(n % 3):  # 0, 1 or 2 events a day
            title, kind, price = EVENT_TEMPLATES[h("et", key, day.isoformat(), j) % len(EVENT_TEMPLATES)]
            out.append({"event_id": f"E-{key[:3].upper()}-{day.strftime('%m%d')}-{j + 1}",
                        "name": title, "category": kind, "city": name,
                        "date": day.isoformat(), "price_eur": price})
        day = date.fromordinal(day.toordinal() + 1)
        count += 1
    return out


def convert(amount: float, src: str, dst: str) -> float:
    s, t = src.upper(), dst.upper()
    if s not in RATES or t not in RATES:
        raise KeyError(s if s not in RATES else t)
    return round(amount / RATES[s] * RATES[t], 2)
