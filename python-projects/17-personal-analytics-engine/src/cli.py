"""Command line: make the synthetic person, import a source, look at what is stored, forget it, encrypt the database,
see where the time went.

    python -m src.cli synth data/synth
    python -m src.cli import chrome data/synth/chrome/History
    python -m src.cli import git data/synth/repo --author maya@example.org
    python -m src.cli import ics data/synth/calendar.ics
    python -m src.cli import notes data/synth/notes
    python -m src.cli import mbox data/synth/mail.mbox --me maya@example.org
    python -m src.cli sources
    python -m src.cli privacy                       what is stored, per source
    python -m src.cli forget 2 --yes                remove source #2 and everything read from it (without --yes: only says what would go)
    python -m src.cli forget --all --yes
    python -m src.cli timeuse                       time per day: work, comms, leisure, other, meetings, focus (last 14 days)
    python -m src.cli timeuse --day 2026-03-04      one day's sessions and focus blocks
    python -m src.cli classes                       which domains count as work, comms, leisure; the most visited unclassified ones
    PA_PASSPHRASE=... python -m src.cli --passphrase-env PA_PASSPHRASE encrypt     seal the database under a passphrase
    PA_PASSPHRASE=... python -m src.cli --passphrase-env PA_PASSPHRASE sources     every command then needs the passphrase

Nothing here is allowed to reach another computer: every command runs with the network guard on.
"""
import argparse
import getpass
import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from src.connectors.base import ConnectorError
from src.connectors.chrome import ChromeHistory
from src.connectors.git import GitHistory
from src.connectors.ics import IcsCalendar
from src.connectors.mbox import MailArchive
from src.connectors.notes import MarkdownNotes
from src.core.config import get_settings
from src.core.db import connect
from src.core.privacy import NetworkBlocked, forbid_network, forget_all, forget_source, storage_report
from src.core.vault import Vault, VaultError, is_encrypted
from src.model.classes import ClassRulesError, Classes
from src.services.ingest import import_source


class CliError(Exception):
    pass


def _fmt(ts) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d") if ts else "-"


def build_parser() -> argparse.ArgumentParser:
    s = get_settings()
    p = argparse.ArgumentParser(prog="python -m src.cli", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default=str(s.db_path), help="database file (default: %(default)s)")
    p.add_argument("--tz", default=s.tz, help="time zone that 'local time' means (default: %(default)s)")
    p.add_argument("--passphrase-env", metavar="NAME", help="read the database passphrase from this environment variable")
    p.add_argument("--ask-passphrase", action="store_true", help="ask for the database passphrase")
    p.add_argument("--classes", metavar="FILE", help=f"activity rules, JSON (default: {s.classes_path}, if it exists)")
    sub = p.add_subparsers(dest="cmd", required=True)

    syn = sub.add_parser("synth", help="write the synthetic person's files into a folder")
    syn.add_argument("out")
    syn.add_argument("--days", type=int, default=140)
    syn.add_argument("--seed", type=int, default=7)

    imp = sub.add_parser("import", help="read one source into the database")
    kinds = imp.add_subparsers(dest="source", required=True)
    c = kinds.add_parser("chrome"); c.add_argument("path"); c.add_argument("--keep-titles", action="store_true")
    g = kinds.add_parser("git"); g.add_argument("path"); g.add_argument("--author"); g.add_argument("--no-subjects", action="store_true")
    i = kinds.add_parser("ics"); i.add_argument("path"); i.add_argument("--no-titles", action="store_true")
    n = kinds.add_parser("notes"); n.add_argument("path"); n.add_argument("--no-titles", action="store_true")
    m = kinds.add_parser("mbox"); m.add_argument("path"); m.add_argument("--me", action="append", required=True, help="your address (repeat for several)")
    m.add_argument("--no-subjects", action="store_true")
    for sp in (c, g, i, n, m):
        sp.add_argument("--label")

    sub.add_parser("sources", help="list what has been imported")
    sub.add_parser("privacy", help="say what is stored, per source")
    f = sub.add_parser("forget", help="remove a source (or everything) and what was read from it")
    f.add_argument("source_id", nargs="?", type=int)
    f.add_argument("--all", action="store_true")
    f.add_argument("--yes", action="store_true", help="really do it (without this it only says what would be removed)")
    sub.add_parser("encrypt", help="seal the existing database file under a passphrase")
    t = sub.add_parser("timeuse", help="time per day by kind of activity, sessions and focus blocks")
    t.add_argument("--days", type=int, default=14, help="how many of the latest days to show (default: %(default)s)")
    t.add_argument("--day", metavar="YYYY-MM-DD", help="show one day's sessions and focus blocks")
    t.add_argument("--session-gap", type=int, metavar="MIN", help="minutes between events that still count as one session (default: 15)")
    t.add_argument("--focus-min", type=int, metavar="MIN", help="shortest focus block in minutes (default: 25)")
    t.add_argument("--day-start", type=int, metavar="HOUR", help="hour the day starts, 0-12 (default: 0; 4 counts 01:00 as the night before)")
    cl = sub.add_parser("classes", help="which domains count as work, comms or leisure, and the most visited unclassified ones")
    cl.add_argument("--top", type=int, default=15)
    return p


def _passphrase(args, *, confirm: bool = False) -> str | None:
    if args.passphrase_env:
        value = os.environ.get(args.passphrase_env)
        if not value:
            raise CliError(f"environment variable {args.passphrase_env} is not set or empty")
        return value
    if args.ask_passphrase:
        value = getpass.getpass("Database passphrase: ")
        if confirm and getpass.getpass("Again: ") != value:
            raise CliError("the two passphrases differ")
        if not value:
            raise CliError("an empty passphrase protects nothing")
        return value
    return None


@contextmanager
def opened(args):
    """The database as a connection; an encrypted one is opened with the passphrase and sealed again on the way out."""
    path = Path(args.db)
    secret = _passphrase(args)
    encrypted = is_encrypted(path)
    if encrypted and secret is None:
        raise CliError("this database is encrypted: give --passphrase-env NAME or --ask-passphrase")
    if secret is not None and path.exists() and not encrypted:
        raise CliError("this database is not encrypted: run 'encrypt' first, or leave the passphrase option out")
    if secret is None:
        conn = connect(path)
        try:
            yield conn
        finally:
            conn.close()
        return
    vault = Vault(path, secret)
    try:
        yield vault.conn
    finally:
        vault.close()


def _encrypt(args) -> int:
    path = Path(args.db)
    if is_encrypted(path):
        raise CliError("this database is already encrypted")
    if not path.exists():
        raise CliError(f"no such database: {path}")
    secret = _passphrase(args, confirm=True)
    if secret is None:
        raise CliError("give the passphrase with --passphrase-env NAME or --ask-passphrase")
    original = sqlite3.connect(path)
    snapshot = sqlite3.connect(":memory:")
    try:
        original.backup(snapshot)                      # a consistent copy, including anything still in the write-ahead log; the original is only read
        data = snapshot.serialize()
        n_events = snapshot.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    except sqlite3.DatabaseError as e:
        raise CliError(f"cannot read {path} as a database ({e})") from e
    finally:
        original.close()
        snapshot.close()
    staged = path.with_name(path.name + ".sealing")
    try:
        with Vault(staged, secret) as v:
            v.load_plain(data)
            v.conn.commit()
        with Vault(staged, secret) as check:       # open it again with the passphrase before anything is replaced
            if check.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] != n_events:
                raise CliError("the sealed copy does not match the original: nothing was changed")
        os.replace(staged, path)
    finally:
        if staged.exists():
            staged.unlink()
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(str(path) + suffix)
        if side.exists():
            side.unlink()
    print(f"sealed {path} ({n_events} events). The old readable file was replaced, but a disk may still hold its old bytes "
          "in freed space: turn on full-disk encryption (FileVault) if that matters.")
    return 0


def _sources(conn) -> int:
    rows = conn.execute(
        "SELECT s.id, s.kind, s.label, s.last_imported_at, COUNT(e.id) n, MIN(e.start_ts) a, MAX(e.start_ts) b "
        "FROM sources s LEFT JOIN events e ON e.source_id = s.id GROUP BY s.id ORDER BY s.id").fetchall()
    if not rows:
        print("nothing imported yet")
    for r in rows:
        print(f"#{r['id']} {r['kind']:<6} {r['label']:<28} {r['n']:>7} events  {_fmt(r['a'])} .. {_fmt(r['b'])}")
    return 0


def _privacy(conn) -> int:
    report = storage_report(conn)
    if not report:
        print("nothing stored")
    for r in report:
        titles = "no titles or subjects stored" if r["titles_stored"] == 0 else f"{r['titles_stored']} of {r['events']} events have a title or subject stored"
        print(f"#{r['id']} {r['kind']} {r['label']}: {r['events']} events, {_fmt(r['first_ts'])} .. {_fmt(r['last_ts'])}; {titles}; "
              f"{r['distinct_categories']} distinct domains/folders/calendars; extra fields: {', '.join(r['meta_keys']) or 'none'}")
    return 0


def _forget(conn, args) -> int:
    if args.all == (args.source_id is not None):
        raise CliError("say which source to forget (its number from 'sources'), or --all")
    if args.all:
        n_sources = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        n_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        if not args.yes:
            print(f"would remove everything: {n_sources} sources, {n_events} events. Add --yes to do it.")
            return 0
        forget_all(conn)
        print(f"removed {n_sources} sources and {n_events} events, and rewrote the file without them")
        return 0
    row = conn.execute("SELECT s.kind, s.label, COUNT(e.id) n FROM sources s LEFT JOIN events e ON e.source_id = s.id WHERE s.id = ? GROUP BY s.id",
                       (args.source_id,)).fetchone()
    if row is None:
        raise CliError(f"no source number {args.source_id} (see 'sources')")
    if not args.yes:
        print(f"would remove source #{args.source_id} {row['kind']} {row['label']} and its {row['n']} events. Add --yes to do it.")
        return 0
    forget_source(conn, args.source_id)
    print(f"removed source #{args.source_id} {row['kind']} {row['label']} and its {row['n']} events, and rewrote the file without them")
    return 0


def _import(conn, args) -> int:
    if args.source == "chrome":
        connector = ChromeHistory(args.path, keep_titles=args.keep_titles, tz=args.tz)
    elif args.source == "git":
        connector = GitHistory(args.path, author=args.author, keep_subjects=not args.no_subjects)
    elif args.source == "ics":
        connector = IcsCalendar(args.path, keep_titles=not args.no_titles, tz=args.tz)
    elif args.source == "notes":
        connector = MarkdownNotes(args.path, keep_titles=not args.no_titles, tz=args.tz)
    else:
        connector = MailArchive(args.path, me=args.me, keep_subjects=not args.no_subjects)
    report = import_source(conn, connector, label=args.label)
    print(report.summary())
    for reason, count in report.skip_reasons.items():
        print(f"  skipped {count}: {reason}")
    for w in report.warnings:
        print(f"  warning: {w}")
    return 0


def _load_classes(args) -> Classes:
    if args.classes:
        return Classes.from_file(args.classes)
    default = get_settings().classes_path
    return Classes.from_file(default) if default.exists() else Classes()


def _hhmm(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m // 60}:{m % 60:02d}" if m else "-"


def _clock(hour) -> str:
    if hour != hour:          # NaN: nothing that day
        return "  -  "
    total = int(round(hour * 60))
    day, rest = divmod(total, 24 * 60)
    return ("+1 " if day else "") + f"{rest // 60:02d}:{rest % 60:02d}"


def _local(ts: int, offset_min: int) -> str:
    return datetime.fromtimestamp(int(ts) + int(offset_min) * 60, timezone.utc).strftime("%H:%M")


WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _timeuse(conn, args) -> int:
    from src.model.timeuse import Params, compute_from_db
    overrides = {}
    if args.session_gap is not None:
        overrides["session_gap_s"] = args.session_gap * 60
    if args.focus_min is not None:
        overrides["focus_min_s"] = args.focus_min * 60
    if args.day_start is not None:
        overrides["day_start_hour"] = args.day_start
    try:
        params = Params(**overrides)
    except ValueError as e:
        raise CliError(str(e)) from e
    tu = compute_from_db(conn, params, _load_classes(args))
    daily = tu.daily
    if daily.empty:
        print("nothing to show: import a source first")
        return 0
    if args.day:
        try:
            wanted = datetime.strptime(args.day, "%Y-%m-%d").date()
        except ValueError as e:
            raise CliError("--day needs a date like 2026-03-04") from e
        rows = daily[daily["date"] == wanted]
        if rows.empty:
            raise CliError(f"{wanted} is outside the data ({daily['date'].iloc[0]} .. {daily['date'].iloc[-1]})")
        _print_days(rows)
        sessions = tu.sessions[tu.sessions["local_date"] == wanted]
        print(f"\n{len(sessions)} sessions")
        for r in sessions.itertuples(index=False):
            print(f"  {_local(r.start_ts, r.tz_offset_min)}-{_local(r.end_ts, r.tz_offset_min)}  active {_hhmm(r.active_s / 60):>5}"
                  f"  work {_hhmm(r.work_s / 60):>5}  meetings {_hhmm(r.meeting_s / 60):>5}  "
                  f"{r.visits} visits, {r.commits} commits, {r.notes} notes, {r.sent} sent, {r.meetings} meetings")
        focus = tu.focus[tu.focus["local_date"] == wanted]
        print(f"\n{len(focus)} focus blocks")
        for r in focus.itertuples(index=False):
            print(f"  {_local(r.start_ts, r.tz_offset_min)}-{_local(r.end_ts, r.tz_offset_min)}  {_hhmm(r.minutes):>5}"
                  f"  {r.n_events} events, {r.switches} switches between sites/repositories, {r.glances} glances")
    else:
        if args.days < 1:
            raise CliError("--days must be at least 1")
        _print_days(daily.tail(args.days))
    p = tu.params
    print(f"\nsettings: session gap {p.session_gap_s // 60} min, credit {p.credit_s // 60} min after each event, focus blocks of "
          f"{p.focus_min_s // 60}+ min with idle gaps up to {p.focus_gap_s // 60} min, day starts {p.day_start_hour:02d}:00. "
          "Received email and all-day entries are not counted as activity.")
    return 0


def _print_days(rows) -> None:
    print(f"{'date':<10} {'day':<3} {'work':>5} {'comms':>5} {'leis.':>5} {'other':>5} {'meet':>5} {'focus':>5} {'blk':>3}  {'first':>8} {'last':>8}")
    for r in rows.itertuples(index=False):
        print(f"{r.date.isoformat():<10} {WEEKDAYS[r.weekday]:<3} {_hhmm(r.work_min):>5} {_hhmm(r.comms_min):>5} {_hhmm(r.leisure_min):>5} "
              f"{_hhmm(r.other_min):>5} {_hhmm(r.meeting_min):>5} {_hhmm(r.focus_min):>5} {r.focus_blocks:>3}  "
              f"{_clock(r.first_hour):>8} {_clock(r.last_hour):>8}")


def _classes(conn, args) -> int:
    classes = _load_classes(args)
    source = args.classes or (get_settings().classes_path if get_settings().classes_path.exists() else "built-in defaults only")
    rows = conn.execute("SELECT category, COUNT(*) n FROM events WHERE kind = 'visit' GROUP BY category ORDER BY n DESC, category").fetchall()
    groups: dict[str, list] = {c: [] for c in ("work", "comms", "leisure", "other")}
    for r in rows:
        groups[classes.of_domain(r["category"])].append((r["category"] or "(none)", r["n"]))
    print(f"rules: {source}")
    for cls in ("work", "comms", "leisure"):
        items = groups[cls]
        shown = ", ".join(f"{d} {n}" for d, n in items[:6]) or "-"
        print(f"{cls:<8} {sum(n for _, n in items):>7} visits  {shown}")
    other = groups["other"]
    print(f"{'other':<8} {sum(n for _, n in other):>7} visits  (not in any list; most visited first)")
    for d, n in other[: args.top]:
        print(f"           {n:>7}  {d}")
    print('\nTo place a domain, write a JSON file like {"work": ["example.com"], "leisure": ["news.example.net"]} '
          "and pass it with --classes (or save it as the default file above).")
    return 0


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        with forbid_network():
            if args.cmd == "synth":
                from src.synth.persona import generate
                truth = generate(Path(args.out), seed=args.seed, days=args.days)
                print(f"wrote the synthetic person ({truth['days']} days) to {args.out}; expected counts: {truth['counts']}")
                return 0
            if args.cmd == "encrypt":
                return _encrypt(args)
            with opened(args) as conn:
                if args.cmd == "sources":
                    return _sources(conn)
                if args.cmd == "privacy":
                    return _privacy(conn)
                if args.cmd == "forget":
                    return _forget(conn, args)
                if args.cmd == "timeuse":
                    return _timeuse(conn, args)
                if args.cmd == "classes":
                    return _classes(conn, args)
                return _import(conn, args)
    except (ConnectorError, VaultError, CliError, NetworkBlocked, ClassRulesError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
