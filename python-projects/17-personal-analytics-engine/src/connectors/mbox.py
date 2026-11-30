"""An email archive (.mbox, as Google Takeout or Apple Mail export it): one event per message, headers only.

Kept: when, sent or received, how many people it went to, the other side's *domain*, the subject (optional),
whether it was a reply, and opaque hashes that link a thread together. Dropped: the body, attachments, and every
email address (the addresses you give as yours are only used to tell sent from received, and are not stored).
Messages are read with a header-only parser, so bodies are not even loaded.
"""
import hashlib
import mailbox
from datetime import timezone
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Iterator

from src.connectors.base import Connector, ConnectorError, Event


def _h(s: str) -> str:
    return hashlib.sha1(s.strip().encode("utf-8", "replace")).hexdigest()[:12]


def _domain(addr: str) -> str | None:
    return addr.rsplit("@", 1)[1].lower().strip(">") if "@" in addr else None


class MailArchive(Connector):
    kind = "mbox"

    def __init__(self, path, *, me: list[str], keep_subjects: bool = True):
        self.path = Path(path).expanduser()
        super().__init__(str(self.path.resolve()))
        self.me = {a.strip().lower() for a in me if a.strip()}
        if not self.me:
            raise ConnectorError("give at least one of your own addresses (me=...), or sent and received cannot be told apart")
        self.keep_subjects = keep_subjects

    def options(self) -> dict:
        return {"keep_subjects": self.keep_subjects}

    def read(self) -> Iterator[Event]:
        if not self.path.is_file():
            raise ConnectorError(f"no such file: {self.path}")
        box = mailbox.mbox(str(self.path), create=False)
        parser = BytesParser(policy=policy.default)
        try:
            keys = list(box.iterkeys())
        except Exception as e:  # a file that is not an mbox at all
            raise ConnectorError(f"not a mailbox file ({e})") from e
        for key in keys:
            try:
                msg = parser.parsebytes(box.get_bytes(key), headersonly=True)
            except Exception:
                self.skip("unreadable message")
                continue
            ev = self._event(msg, key)
            if ev:
                yield ev
        box.close()

    def _event(self, msg, key) -> Event | None:
        raw_date = msg.get("Date")
        try:
            dt = parsedate_to_datetime(str(raw_date)) if raw_date else None
        except (TypeError, ValueError):
            dt = None
        if dt is None:
            self.skip("no readable Date header")
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        start = int(dt.timestamp())
        off = dt.utcoffset()
        senders = [a.lower() for _, a in getaddresses([str(msg.get("From", ""))]) if a]
        to_cc = [a.lower() for _, a in getaddresses([str(x) for x in msg.get_all("To", []) + msg.get_all("Cc", [])]) if a]
        sent = any(a in self.me for a in senders)
        other = (to_cc[0] if to_cc else None) if sent else (senders[0] if senders else None)
        subject = str(msg.get("Subject", "")).strip() or None
        message_id = str(msg.get("Message-ID", "")).strip()
        refs = str(msg.get("References", "")).split()
        in_reply = str(msg.get("In-Reply-To", "")).strip()
        root = refs[0] if refs else (in_reply or message_id)
        own_id = _h(message_id) if message_id else _h(f"{raw_date}|{senders}|{subject}|{key}")
        reply = bool(in_reply or refs) or (subject or "").lower().startswith(("re:", "aw:", "sv:"))
        bulk = bool(msg.get("List-Unsubscribe") or msg.get("List-Id")) or str(msg.get("Precedence", "")).lower() in ("bulk", "list", "junk")
        return Event(
            kind="email_sent" if sent else "email_received", ext_id=own_id, start_ts=start,
            tz_offset_min=int(off.total_seconds() // 60) if off else 0,
            title=subject if self.keep_subjects else None, category=_domain(other) if other else None,
            value=float(len(to_cc)),
            meta={"thread": _h(root) if root else own_id, "reply": reply, "bulk": bulk},
        )
