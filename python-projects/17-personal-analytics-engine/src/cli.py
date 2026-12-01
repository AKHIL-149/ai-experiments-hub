"""Command line: make the synthetic person, import a source, look at what is stored, forget it, encrypt the database.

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
                return _import(conn, args)
    except (ConnectorError, VaultError, CliError, NetworkBlocked) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
