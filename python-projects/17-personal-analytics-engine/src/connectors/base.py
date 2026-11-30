"""What every connector produces: plain events that already have the private parts left out.

A connector reads one export or folder and yields `Event`s. It decides, at the source, what is worth keeping
(a domain, not a full address; a subject, not a message body), so nothing sensitive is ever held in memory
longer than it takes to read it, and never reaches the database.
"""
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterator

KINDS = {"visit", "commit", "meeting", "allday", "note", "email_sent", "email_received"}
SOURCE_KINDS = {"chrome", "git", "ics", "notes", "mbox"}
MAX_WARNINGS = 20


class ConnectorError(Exception):
    """The source could not be read at all (missing, wrong format, git failed...)."""


@dataclass(frozen=True)
class Event:
    kind: str
    ext_id: str                 # stable id inside the source, so importing twice does not duplicate
    start_ts: int               # UTC epoch seconds
    end_ts: int | None = None
    tz_offset_min: int = 0      # local offset (minutes east of UTC) at that moment
    title: str | None = None
    category: str | None = None  # domain / repository / calendar / folder / other party's domain
    value: float | None = None   # one number: lines changed, words, attendees, recipients...
    meta: dict = field(default_factory=dict)


class Connector:
    kind = ""

    def __init__(self, identity: str):
        self.identity = identity           # what makes this source "the same one" on a second import
        self.warnings: list[str] = []
        self.skip_reasons: Counter = Counter()

    @property
    def skipped(self) -> int:
        return sum(self.skip_reasons.values())

    def options(self) -> dict:
        return {}

    def warn(self, msg: str) -> None:
        if msg not in self.warnings and len(self.warnings) < MAX_WARNINGS:
            self.warnings.append(msg)

    def skip(self, reason: str) -> None:
        self.skip_reasons[reason] += 1

    def read(self) -> Iterator[Event]:  # pragma: no cover - interface
        raise NotImplementedError
