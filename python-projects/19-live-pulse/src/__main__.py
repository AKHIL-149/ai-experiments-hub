"""python -m src [--seconds N] : read the live feeds and count them.   python -m src status : show the last minutes."""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from datetime import timezone

from redis.asyncio import from_url

from . import config, trends
from .bus import Bus
from .news import NewsFeed, RedisSeen
from .pipeline import Pipeline
from .sources import FEEDS
from .store import Store
from .webhook import WebhookFeed


def report(p: Pipeline, stopped: bool = False) -> None:
    now = time.monotonic()
    parts = [f"{name}: {'stopped' if stopped else 'live' if s.alive(now) else 'DOWN'} {s.kept} kept of {s.messages}" + (f" ({s.error})" if s.error else "")
             for name, s in p.status.items()]
    news = p.feeds.get("news")
    for outlet, why in getattr(news, "problems", {}).items():
        parts.append(f"{outlet} not answering ({why})")
    print(" | ".join(parts) + f" | saved {p.saved}" + (f" | {p.problem}" if p.problem else ""), flush=True)


async def run(seconds: float | None) -> None:
    print(f'Your own events: POST {{"text": "..."}} as JSON to http://127.0.0.1:{config.WEBHOOK_PORT}/hook', flush=True)
    redis = from_url(config.REDIS_URL, decode_responses=True)
    store = Store()
    feeds = dict(FEEDS, news=NewsFeed(RedisSeen(redis)), webhook=WebhookFeed())
    pipeline = Pipeline(Bus(redis), store, feeds, within={"news": config.NEWS_EVERY_S * 2.5})
    try:
        await pipeline.run(seconds, report=report)
    finally:
        report(pipeline, stopped=True)
        pipeline.store.close()
        await redis.aclose()


def status() -> None:
    store = Store()
    rows = store.recent(10)
    store.close()
    if not rows:
        print("Nothing recorded in the last 10 minutes. Start the feeds with: python -m src")
        return
    print("minute (UTC)  source      events  seconds covered")
    for minute, source, events, seconds in rows:
        print(f"{minute.astimezone(timezone.utc):%H:%M}         {source:<10} {events:>7}  {seconds:>3}/60")


def feeling(score: float | None) -> str:
    if score is None:
        return ""
    return "positive" if score >= 0.15 else "negative" if score <= -0.15 else "mixed"


def show_trends() -> None:
    store = Store()
    found, covered = store.trending(time.time())
    store.close()
    if not covered:
        print("Nothing recent. Start the sources with: python -m src")
        return
    learning = [s for s, (_, before) in covered.items() if before < trends.LEARNING_MIN]
    if learning:
        print(f"Still learning what is usual for {', '.join(sorted(learning))} "
              f"(needs {trends.LEARNING_MIN} minutes of history): those are only the most mentioned right now.")
    print(f"\nLast {trends.WINDOW_MIN} minutes{'':<22}mentions  vs usual  mood      seen on")
    for t in found:
        times = "learning" if t.learning else "new" if t.times is None else f"{t.times:.1f}x"
        print(f"  {t.term[:38]:<38} {t.people:>7}  {times:>8}  {feeling(t.mood):<9} {', '.join(sorted(t.sources))}")
    if not found:
        print("  nothing stands out")


def show_topic(term: str) -> None:
    store = Store()
    rows = store.topic(term)
    store.close()
    if not rows:
        print(f"No saved mentions of {term!r} in the last hour.")
        return
    print("minute (UTC)  source      mentions  mood")
    for minute, source, people, scored, total in rows:
        print(f"{minute.astimezone(timezone.utc):%H:%M}         {source:<10} {people:>8}  {feeling(total / scored if scored else None)}")


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m src")
    ap.add_argument("command", nargs="?", choices=["run", "status", "trends", "topic"], default="run")
    ap.add_argument("term", nargs="*", help="for topic: the word or name to follow")
    ap.add_argument("--seconds", type=float, help="stop after this long (default: until Ctrl+C)")
    args = ap.parse_args()
    try:
        if args.command == "status":
            status()
        elif args.command == "trends":
            show_trends()
        elif args.command == "topic":
            if not args.term:
                ap.error("say which topic, e.g. python -m src topic christmas")
            show_topic(" ".join(args.term))
        else:
            asyncio.run(run(args.seconds))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
