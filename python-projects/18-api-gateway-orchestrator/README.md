# 18 - AI-Powered API Gateway & Orchestrator

You ask a question in plain English. The gateway works out which web services (APIs) can answer
it, calls them, copes when one breaks, and gives back one answer, while showing what it did.

The demo story is a **trip concierge**: *"Plan a weekend in Lisbon under 300 euros"* needs weather,
flights, hotels, currency and events, from six different services. The gateway is the one
place you ask, and the side panel shows the work behind the answer: which services it called,
which call failed, what it retried, what came from the cache, what it cost.

**Status: steps 1 and 2 of 8 are built** (the pretend services and OpenAPI reader; the gateway core with retries,
limits, circuit breaker and fallback). Nothing here calls a language model yet.

| Step | What | State |
|---|---|---|
| 1 | A pretend world of six web services with their own OpenAPI specs and switchable failures; a reader that turns any OpenAPI spec into a catalog | done |
| 2 | Gateway core: argument checks, timeouts, retries with back-off, per-service rate limits and circuit breaker, copies of a service, fallback to another service that does the same job | done |
| 3 | Planner: a question becomes an ordered plan of API calls (function calling; local model or a fixed rule-based planner) | |
| 4 | Orchestration: run the plan, independent calls in parallel, combine the results | |
| 5 | Cache and cost: cache rules per service, cost per call, "how much did this save" | |
| 6 | GraphQL layer over the REST services; mock-API generation from a spec | |
| 7 | Web app with a live timeline, a "break the hotel service" button and an "ask again" button | |
| 8 | Evaluation on questions not used while building, a narrated video tour, optional hosted demo | |

## Why a pretend world

Real APIs need keys, cost money, change without warning and cannot be told to fail on cue. The
pretend services are ordinary FastAPI apps with invented data, so the same question always gets
the same answer (values come from a hash of the question, never the clock or a random number)
and a failure can be switched on for a test or a demo.

| Service | Port | What it does |
|---|---|---|
| weather | 9101 | forecast for a city and day; list of cities |
| flights | 9102 | flights between two cities on a day |
| hotels_a (StayWell) | 9103 | hotels in a city, priced per night |
| hotels_b (RoomFinder) | 9104 | the same job for another company, with different field names |
| currency | 9105 | exchange rates, conversion |
| events | 9106 | what is on in a city between two days |

Each publishes its own `/openapi.json`. Every operation carries an `x-capability` tag
(for example `hotel.search`); the two hotel companies share one, so the gateway can later use
one as a stand-in for the other.

**Switchable failures** (per service): `slow`, `error` (always fails with a chosen status),
`flaky` (every Nth call fails; a counter, so a test can predict it), `rate_limit` (N calls per
window, then 429 with Retry-After). `/health` and the admin switch are never affected, so a broken
service can still say so and be fixed.

## The OpenAPI reader

Reads OpenAPI 3.0 and 3.1 (JSON or YAML, from a file or from a service's own address) into
operations, and shows each one to a language model as a function-calling definition. A catalog
holds many services, finds operations by words, and groups the ones that do the same job.

A spec is text written by someone else, so it is treated as untrusted:

- only references inside the document are followed, never a file or a web address
- recursion depth, file size (2 MB) and number of operations (500) are capped; a type that
  contains itself does not loop
- operation and service names must be plain names
- summaries and descriptions are stripped of control characters and cut to a safe length,
  because they will end up in front of a language model (a spec could otherwise carry
  instructions meant for it)
- YAML is read with the safe loader (a test checks a hostile file runs nothing)

## The gateway (step 2)

`Gateway.call("weather__get_forecast", {...})` calls one operation; `Gateway.call_capability("hotel.search", {...})`
does a *job* with whichever service offers it. Neither ever raises for a failed call: the answer is
a `CallResult` that says whether it worked, why not, and every attempt on the way (the data the
web app's timeline will show).

For each call, in order:

1. **Arguments are checked first** against the operation's schema; wrong ones come back as
   `invalid_args` and nothing is sent. Numbers and booleans written as text ("2", "true") are
   accepted when the schema asks for them. An argument can fill a `{placeholder}` in the path
   (encoded; `..` and empty are refused) but can never change where the request goes.
2. **Circuit breaker**: after N failed calls in a row a service is left alone for a cooldown, then one
   probe is let through; success closes it, failure leaves it alone for a full cooldown again.
3. **Own rate limit** per service (token bucket): wait a little if allowed, otherwise refuse
   without sending. This says nothing about the service's health, so the breaker ignores it.
4. **Send with a time limit.** Redirects are never followed; answers over 1 MB are refused.
5. **Retry what is worth retrying** (timeouts, connection errors, 408/429/500/502/503/504) with waits
   that grow (0.2 s, 0.4 s, ...) and vary a little so clients do not retry in step, honouring
   `Retry-After` (but not waiting for more than 5 s, and never past a total time budget). 4xx errors
   are not retried: the request is the problem, and the service answering counts as healthy.
   POST/PATCH are not retried unless allowed. Each retry goes to the next **copy** of the
   service, which is also how load is spread.
6. **Fallback by capability**: arguments are given by *meaning* (`city`, `start_date`,
   `max_price_per_night`) and fitted to each service's own names (`city`/`location`,
   `check_in`/`from_date`). A service that cannot take every argument asked for is not used:
   quietly dropping "under 150 euros" would change the answer. Only failures that are the
   service's fault move on to the next service; a request problem is returned as it is. Answers
   come back in shared field names too, so two companies' results look the same.

Services say what a field means with the `x-concept` extension in their spec; a spec that does
not is taken at its word (the field's own name).

Time comes from an injected clock and sleep, so the tests run instantly and exactly.

## Try it

```bash
pip install -r requirements.txt
python -m src.world --list      # show the services and ports
python -m src.world             # run all six on this computer only (127.0.0.1); Ctrl+C stops them
python -m src.gateway           # the gateway story, in plain words (about 4 seconds)
python -m pytest                # 259 tests, about 7 seconds
```

Then, for example:

```bash
curl "http://127.0.0.1:9101/forecast?city=Lisbon&date=2026-05-16"
curl -X POST http://127.0.0.1:9103/_admin/chaos -H 'content-type: application/json' -d '{"mode":"error","status":503}'
```

## Verification

- 259 tests (114 for step 1, 145 for step 2): the data is deterministic and sane (summer warmer than winter in every city,
  flights and hotels sorted, totals match nights); every service, including bad input
  (unknown city, bad date, zero or 31 nights); every failure mode and its limits (including a
  rate limit of zero); the reader on good and hostile specs; the catalog; the runner starting
  and stopping all six services on both Ctrl+C and a stop request.
- **Break-test, step 1: 62 deliberate bugs planted one at a time, all 62 caught** (the first pass caught
  54; the 8 that got through were 2 typos in my own script and 6 missing checks, now closed).
- **Break-test, step 2: 100 deliberate bugs in the retry, limit, breaker, argument and fallback code, all
  caught.** The first pass caught 91 of 103: 3 survivors were redundant code (deleted), 1 was
  equivalent (rewritten so the question cannot arise), and 8 were real test gaps, now closed
  (for example "false" as text was read as true, and a probe refused by our own rate limit could
  have left the breaker stuck).
- Real defects found while building: a rate limit of 0 crashed instead of answering 429; the
  failure switch also blocked the health check and the admin switch, so "break the service"
  would have broken the "fix it" button too; with six servers in one process only the last heard
  Ctrl+C, so the others kept running.
- Defects found while building step 2: a legitimate empty `204` answer would have been called
  "too large"; a 501 (not implemented) was retried because retrying followed the error kind and not
  the status; the "every service failed" message listed the last service twice and left out the first.

## Layout

```
src/world/      pretend services (data.py, chaos.py, services.py, __main__.py runner)
src/catalog/    OpenAPI reader (openapi.py), operation models, searchable catalog
src/gateway/    gateway.py (calls, retries, fallback), policy.py (settings), limits.py (rate limiter,
                circuit breaker), args.py (checking, request building, shared field names),
                result.py (what a call returns), story.py (the plain-words walk-through)
tests/          259 tests (gwkit.py: fake clock and scripted fake service)
```

## Limits (so far)

- The pretend world is eight cities, fixed rates and invented prices; it says nothing about the real world.
- Only JSON bodies and query/path parameters are turned into function-calling definitions
  (headers and cookies are left for the gateway to fill in).
- Swagger 2.0 is refused rather than converted.
- Fallback assumes the services behind one capability mean the same unit (all prices here are euros);
  converting between units is not attempted.
- Rate limiting and the breaker live in one gateway process; sharing them between several gateways
  (Redis) comes with the cache in step 5.
- Header and cookie parameters (for example API keys) are not filled in yet.
