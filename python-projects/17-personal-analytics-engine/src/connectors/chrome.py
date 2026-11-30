"""Chrome (or any Chromium browser) history: one event per page visit, keeping only the site's domain.

Chrome keeps its History file locked while it runs, so a copy is read, never the original. The address is cut
down to its host name at once: no path, no query string (they often hold tokens and search terms). Page titles
are dropped unless asked for.
"""
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit

from src.connectors.base import Connector, ConnectorError, Event
from src.core.tzutil import get_tz, offset_minutes

WEBKIT_EPOCH_OFFSET = 11644473600   # seconds between 1601-01-01 (Chrome's zero) and 1970-01-01
MAX_VISIT_SECONDS = 24 * 3600       # a longer "visit" is a Chrome bookkeeping error, not a day on one page


class ChromeHistory(Connector):
    kind = "chrome"

    def __init__(self, path, *, keep_titles: bool = False, tz: str = "UTC"):
        self.path = Path(path).expanduser()
        super().__init__(str(self.path.resolve()))
        self.keep_titles = keep_titles
        self.tz = get_tz(tz)
        self.tz_name = tz

    def options(self) -> dict:
        return {"keep_titles": self.keep_titles}

    def read(self) -> Iterator[Event]:
        if not self.path.is_file():
            raise ConnectorError(f"no such file: {self.path}")
        with tempfile.TemporaryDirectory(prefix="pa-chrome-") as tmp:
            copy = Path(tmp) / "History"
            shutil.copy2(self.path, copy)
            for suffix in ("-wal", "-shm"):   # a history still in Chrome's write-ahead log is part of the history
                side = Path(str(self.path) + suffix)
                if side.is_file():
                    shutil.copy2(side, Path(str(copy) + suffix))
            try:
                conn = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
                rows = conn.execute(
                    "SELECT v.id, v.visit_time, v.visit_duration, v.transition, u.url, u.title "
                    "FROM visits v JOIN urls u ON u.id = v.url ORDER BY v.id"
                )
                yield from self._events(rows)
                conn.close()
            except sqlite3.DatabaseError as e:
                raise ConnectorError(f"not a Chrome history file ({e})") from e

    def _events(self, rows) -> Iterator[Event]:
        for vid, vtime, vdur, transition, url, title in rows:
            parts = urlsplit(url or "")
            host = (parts.hostname or "").lower()
            if parts.scheme not in ("http", "https") or not host:
                self.skip("not a web page (chrome://, file://, about:...)")
                continue
            if host.startswith("www."):
                host = host[4:]
            start = int(vtime / 1_000_000) - WEBKIT_EPOCH_OFFSET
            seconds = int(vdur / 1_000_000) if vdur else 0
            end = start + seconds if 0 < seconds <= MAX_VISIT_SECONDS else None
            yield Event(
                kind="visit", ext_id=str(vid), start_ts=start, end_ts=end,
                tz_offset_min=offset_minutes(start, self.tz),
                title=(title or None) if self.keep_titles else None,
                category=host, meta={"nav": int(transition or 0) & 0xFF},
            )
