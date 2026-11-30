"""A folder of Markdown notes (Obsidian, plain files, an export): one event per note, at the time it was last edited.

Kept: when it changed, how many words, the title (optional), the folder it sits in. The text of the note is read
to count words and find the first heading and is then forgotten. Hidden folders (.obsidian, .git, .trash) are skipped.
"""
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Iterator

from src.connectors.base import Connector, ConnectorError, Event
from src.core.tzutil import get_tz, offset_minutes

MAX_NOTE_BYTES = 5 * 1024 * 1024
EXTENSIONS = (".md", ".markdown")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
_WIKILINK = re.compile(r"\[\[[^\]]+\]\]")


def _strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        m = re.match(r"^---\s*\n.*?\n---\s*\n", text, flags=re.S)
        if m:
            return text[m.end():]
    return text


class MarkdownNotes(Connector):
    kind = "notes"

    def __init__(self, folder, *, keep_titles: bool = True, tz: str = "UTC"):
        self.folder = Path(folder).expanduser()
        super().__init__(str(self.folder.resolve()))
        self.keep_titles = keep_titles
        self.tz = get_tz(tz)

    def options(self) -> dict:
        return {"keep_titles": self.keep_titles}

    def read(self) -> Iterator[Event]:
        if not self.folder.is_dir():
            raise ConnectorError(f"no such folder: {self.folder}")
        root = self.folder.resolve()
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                if name.startswith(".") or not name.lower().endswith(EXTENSIONS):
                    continue
                path = Path(dirpath) / name
                try:
                    yield from self._note(path, root)
                except OSError as e:
                    self.skip(f"unreadable file ({e.__class__.__name__})")

    def _note(self, path: Path, root: Path) -> Iterator[Event]:
        st = path.stat()
        if st.st_size > MAX_NOTE_BYTES:
            self.skip("larger than 5 MB")
            return
        text = _strip_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        title = None
        headings = 0
        for line in text.splitlines():
            m = _HEADING.match(line)
            if m:
                headings += 1
                title = title or m.group(1)
        rel = path.relative_to(root)
        words = len(text.split())
        ts = int(st.st_mtime)
        created = getattr(st, "st_birthtime", None)
        folder = rel.parts[0] if len(rel.parts) > 1 else "(root)"
        yield Event(
            kind="note", ext_id=rel.as_posix(), start_ts=ts, tz_offset_min=offset_minutes(ts, self.tz),
            title=(title or path.stem) if self.keep_titles else None, category=folder, value=float(words),
            meta={"words": words, "headings": headings, "links": len(_WIKILINK.findall(text)),
                  "created_ts": int(created) if created else None},
        )
