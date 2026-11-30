"""Reads one source into the database. Safe to repeat: the same source imported twice changes nothing."""
import hashlib
import json
import time
from dataclasses import dataclass, field

from src.connectors.base import KINDS, SOURCE_KINDS, Connector, ConnectorError

MIN_TS = 946684800        # 2000-01-01: anything earlier is a broken clock, not an event
MAX_TS = 4102444800       # 2100-01-01


@dataclass
class ImportReport:
    source_id: int
    kind: str
    label: str
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    skip_reasons: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    def summary(self) -> str:
        parts = [f"{self.inserted} new", f"{self.updated} changed", f"{self.unchanged} already there"]
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        return f"{self.label} ({self.kind}): " + ", ".join(parts)


def _row(ev) -> tuple:
    return (ev.kind, ev.start_ts, ev.end_ts, ev.tz_offset_min, ev.title, ev.category, ev.value,
            json.dumps(ev.meta, sort_keys=True, separators=(",", ":")))


def import_source(conn, connector: Connector, *, label: str | None = None) -> ImportReport:
    """All or nothing: if reading fails half way, the database is left exactly as it was."""
    if connector.kind not in SOURCE_KINDS:
        raise ConnectorError(f"unknown source kind {connector.kind!r}")
    path_hash = hashlib.sha1(connector.identity.encode()).hexdigest()
    label = label or connector.identity.rstrip("/").rsplit("/", 1)[-1] or connector.kind
    now = int(time.time())
    options = json.dumps(connector.options(), sort_keys=True)
    with conn:   # one transaction: commit at the end, roll back on any error
        found = conn.execute("SELECT id FROM sources WHERE kind = ? AND path_hash = ?", (connector.kind, path_hash)).fetchone()
        if found:
            source_id = found["id"]
            conn.execute("UPDATE sources SET label = ?, options = ?, last_imported_at = ? WHERE id = ?", (label, options, now, source_id))
        else:
            source_id = conn.execute(
                "INSERT INTO sources (kind, label, path_hash, options, first_imported_at, last_imported_at) VALUES (?,?,?,?,?,?)",
                (connector.kind, label, path_hash, options, now, now)).lastrowid
        report = ImportReport(source_id=source_id, kind=connector.kind, label=label)
        for ev in connector.read():
            if ev.kind not in KINDS or not ev.ext_id or not (MIN_TS <= ev.start_ts <= MAX_TS) \
                    or (ev.end_ts is not None and ev.end_ts < ev.start_ts):
                connector.skip("event the database would not accept (bad kind, id, time or end before start)")
                continue
            new = _row(ev)
            old = conn.execute(
                "SELECT kind, start_ts, end_ts, tz_offset_min, title, category, value, meta FROM events WHERE source_id = ? AND ext_id = ?",
                (source_id, ev.ext_id)).fetchone()
            if old is None:
                conn.execute(
                    "INSERT INTO events (source_id, ext_id, kind, start_ts, end_ts, tz_offset_min, title, category, value, meta) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)", (source_id, ev.ext_id, *new))
                report.inserted += 1
            elif tuple(old) != new:
                conn.execute(
                    "UPDATE events SET kind=?, start_ts=?, end_ts=?, tz_offset_min=?, title=?, category=?, value=?, meta=? "
                    "WHERE source_id = ? AND ext_id = ?", (*new, source_id, ev.ext_id))
                report.updated += 1
            else:
                report.unchanged += 1
    report.skipped = connector.skipped
    report.skip_reasons = dict(connector.skip_reasons)
    report.warnings = list(connector.warnings)
    return report
