"""Command line: make the synthetic person, import a source, look at what is in the database.

    python -m src.cli synth data/synth
    python -m src.cli import chrome data/synth/chrome/History
    python -m src.cli import git data/synth/repo --author maya@example.org
    python -m src.cli import ics data/synth/calendar.ics
    python -m src.cli import notes data/synth/notes
    python -m src.cli import mbox data/synth/mail.mbox --me maya@example.org
    python -m src.cli sources
"""
import argparse
import sys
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
from src.services.ingest import import_source


def _fmt(ts) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d") if ts else "-"


def build_parser() -> argparse.ArgumentParser:
    s = get_settings()
    p = argparse.ArgumentParser(prog="python -m src.cli", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default=str(s.db_path), help="database file (default: %(default)s)")
    p.add_argument("--tz", default=s.tz, help="time zone that 'local time' means (default: %(default)s)")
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
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "synth":
        from src.synth.persona import generate
        truth = generate(Path(args.out), seed=args.seed, days=args.days)
        print(f"wrote the synthetic person ({truth['days']} days) to {args.out}; expected counts: {truth['counts']}")
        return 0
    conn = connect(args.db)
    try:
        if args.cmd == "sources":
            rows = conn.execute(
                "SELECT s.id, s.kind, s.label, s.last_imported_at, COUNT(e.id) n, MIN(e.start_ts) a, MAX(e.start_ts) b "
                "FROM sources s LEFT JOIN events e ON e.source_id = s.id GROUP BY s.id ORDER BY s.id").fetchall()
            if not rows:
                print("nothing imported yet")
            for r in rows:
                print(f"#{r['id']} {r['kind']:<6} {r['label']:<28} {r['n']:>7} events  {_fmt(r['a'])} .. {_fmt(r['b'])}")
            return 0
        if args.source == "chrome":
            conn_ = ChromeHistory(args.path, keep_titles=args.keep_titles, tz=args.tz)
        elif args.source == "git":
            conn_ = GitHistory(args.path, author=args.author, keep_subjects=not args.no_subjects)
        elif args.source == "ics":
            conn_ = IcsCalendar(args.path, keep_titles=not args.no_titles, tz=args.tz)
        elif args.source == "notes":
            conn_ = MarkdownNotes(args.path, keep_titles=not args.no_titles, tz=args.tz)
        else:
            conn_ = MailArchive(args.path, me=args.me, keep_subjects=not args.no_subjects)
        report = import_source(conn, conn_, label=args.label)
        print(report.summary())
        for reason, count in report.skip_reasons.items():
            print(f"  skipped {count}: {reason}")
        for w in report.warnings:
            print(f"  warning: {w}")
        return 0
    except ConnectorError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
