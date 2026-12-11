"""Command line: make the synthetic person, import a source, look at what is stored, forget it, encrypt the database,
see where the time went, find patterns in it.

    python -m src.cli synth data/synth
    python -m src.cli import chrome data/synth/chrome/History
    python -m src.cli import git data/synth/repo --author maya@example.org
    python -m src.cli import ics data/synth/calendar.ics
    python -m src.cli import notes data/synth/notes
    python -m src.cli import mbox data/synth/mail.mbox --me maya@example.org
    python -m src.cli setup                         find what can be connected, show the paths, ask which; saved as paths only
    python -m src.cli refresh                       read every connected source (and the inbox folder) again; only new events are added
    python -m src.cli sources
    python -m src.cli privacy                       what is stored, per source
    python -m src.cli forget 2 --yes                remove source #2 and everything read from it (without --yes: only says what would go)
    python -m src.cli forget --all --yes
    python -m src.cli timeuse                       time per day: work, comms, leisure, other, meetings, focus (last 14 days)
    python -m src.cli timeuse --day 2026-03-04      one day's sessions and focus blocks
    python -m src.cli classes                       which domains count as work, comms, leisure; the most visited unclassified ones
    python -m src.cli insights                      trends, weekday and time-of-week patterns, changes, unusual days and weeks
    python -m src.cli insights --evidence weekday:meeting_min:Wed      the rows one finding rests on
    python -m src.cli insights --truth data/synth/truth.json           score the findings against the synthetic person's key
    python -m src.cli ask "Which weekday do I have the most meetings?"  a question in plain words
    python -m src.cli report                        the last 28 days as one HTML file with charts (offline; readable by you only)
    python -m src.cli report --period month:2026-03 --json march.json   another period, and its numbers as JSON
    python -m src.cli forecast                      the next 7 days, from methods kept only if they beat plain baselines
    python -m src.cli suggest                       comparisons written in advance, shown only if they hold on later weeks
    python -m src.cli serve                         the web app at http://127.0.0.1:8017 (this computer only, read-only)
    python -m src.cli export                        everything as one zip of CSV and JSON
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

from src.connectors.base import SOURCE_KINDS, ConnectorError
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
from src.services.connect import (ConnectError, build_connector, describe, load_config, refresh, remove_source, run_setup,
                                  save_config)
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

    st = sub.add_parser("setup", help="connect your data: finds the usual places, shows the exact paths, asks which to connect")
    st.add_argument("--yes", action="store_true", help="answer every question with its default (connect everything found, then read it)")
    st.add_argument("--git-root", action="append", default=[], metavar="DIR", help="a folder to search for git repositories (repeat for several)")
    st.add_argument("--notes", action="append", default=[], metavar="DIR", help="a folder of Markdown or text notes (repeat for several)")
    st.add_argument("--me", action="append", default=[], metavar="ADDRESS", help="your own email address (repeat for several)")
    st.add_argument("--no-titles", action="store_true", help="keep no titles of meetings and notes, no commit or mail subjects")
    st.add_argument("--downloads", metavar="DIR", help="where to look for .ics and .mbox files (default: ~/Downloads)")
    st.add_argument("--show", action="store_true", help="only list the connected sources")
    st.add_argument("--remove", type=int, metavar="N", help="disconnect source number N from --show (data already read stays; use 'forget' to erase it)")
    st.add_argument("--no-read", action="store_true", help="save the choices but do not read anything yet")
    rf = sub.add_parser("refresh", help="read every connected source and the inbox folder again; only new events are added")
    rf.add_argument("--only", choices=sorted(SOURCE_KINDS), help="read just this kind of source")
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
    ins = sub.add_parser("insights", help="patterns with their evidence, size and significance")
    ins.add_argument("--all", action="store_true", help="also list what was tested and not found, and unusual days told as part of a week")
    ins.add_argument("--evidence", metavar="ID", help="show one finding in full: method, numbers and the rows behind it")
    ins.add_argument("--rows", type=int, default=40, help="evidence rows to print (default: %(default)s)")
    ins.add_argument("--perms", type=int, default=999, help="shuffles per test (default: %(default)s)")
    ins.add_argument("--seed", type=int, default=0, help="seed for the shuffles (default: %(default)s)")
    ins.add_argument("--alpha", type=float, default=0.05, help="false discovery rate for the correction (default: %(default)s)")
    ins.add_argument("--day-start", type=int, metavar="HOUR", help="hour the day starts, 0-12 (default here: 4)")
    ins.add_argument("--truth", metavar="FILE", help="the synthetic person's truth.json: say which planted patterns were found")
    ask = sub.add_parser("ask", help="a question in plain words, turned into a query plan that code runs")
    ask.add_argument("question")
    ask.add_argument("--parser", choices=["rules", "model"], default="rules",
                     help="who reads the question: the keyword rules (default; they scored as well as the best local model "
                          "on held-out questions) or a local model through Ollama, falling back to the rules if none is running")
    ask.add_argument("--model", help="Ollama model for --parser model (default: PA_MODEL or llama3.1:8b)")
    ask.add_argument("--today", metavar="YYYY-MM-DD", help="the day 'today' means (default: today, or the last day of data if earlier)")
    ask.add_argument("--plan", action="store_true", help="also print the query plan as JSON")
    ask.add_argument("--evidence", action="store_true", help="also print the rows the answer was computed from")
    ask.add_argument("--rows", type=int, default=20, help="table and evidence rows to print (default: %(default)s)")
    rep = sub.add_parser("report", help="one period's numbers, charts and findings as a single offline HTML file")
    rep.add_argument("--period", default="last_days:28",
                     help="last_days:N, last_weeks:N, this_week, last_week, this_month, last_month, month:YYYY-MM, day:YYYY-MM-DD, "
                          "range:YYYY-MM-DD..YYYY-MM-DD or all (default: %(default)s)")
    rep.add_argument("--out", metavar="FILE", help="where to write the HTML (default: reports/report-START-END.html in the data folder)")
    rep.add_argument("--json", metavar="FILE", help="also write every number in the report as JSON")
    rep.add_argument("--today", metavar="YYYY-MM-DD", help="the day periods count back from (default: today, or the last day of data)")
    rep.add_argument("--no-insights", action="store_true", help="leave out the findings (faster: no significance tests)")
    rep.add_argument("--perms", type=int, default=999, help="shuffles per test for the findings (default: %(default)s)")
    fc = sub.add_parser("forecast", help="the next 7 days, from a method kept only if it beat plain baselines on held-out weeks")
    fc.add_argument("--metric", action="append", metavar="NAME",
                    help="forecast only this metric (repeat for several): active_min, work_min, meeting_min, focus_min, commits, "
                         "visits, sent, first_hour, last_hour (default: all)")
    fc.add_argument("--detail", action="store_true", help="also print each day's 80%% range and every backtest week's errors")
    fc.add_argument("--json", metavar="FILE", help="also write every number (forecasts, ranges, backtest errors) as JSON")
    sg = sub.add_parser("suggest", help="comparisons written in advance, shown only if they hold on later weeks they were not found on")
    sg.add_argument("--evidence", metavar="ID", help="print the days behind one comparison")
    sg.add_argument("--perms", type=int, default=999, help="shuffles per test (default: %(default)s)")
    sg.add_argument("--seed", type=int, default=0, help="seed for the shuffles (default: %(default)s)")
    sg.add_argument("--json", metavar="FILE", help="also write every comparison and its numbers as JSON")
    sv = sub.add_parser("serve", help="the web app, on this computer only (read-only: open http://127.0.0.1:8017)")
    sv.add_argument("--host", default="127.0.0.1", help="a loopback address only (default: %(default)s)")
    sv.add_argument("--port", type=int, default=8017, help="(default: %(default)s)")
    ex = sub.add_parser("export", help="everything as one zip of CSV and JSON files (readable by you only)")
    ex.add_argument("--out", metavar="FILE", help="where to write the zip (default: exports/export-DATE.zip in the data folder)")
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
    kind = args.source
    if kind == "chrome":
        options = dict(keep_titles=args.keep_titles)
    elif kind == "git":
        options = dict(author=args.author, keep_subjects=not args.no_subjects)
    elif kind in ("ics", "notes"):
        options = dict(keep_titles=not args.no_titles)
    else:
        options = dict(me=args.me, keep_subjects=not args.no_subjects)
    connector = build_connector(args.source, args.path, tz=args.tz, **options)
    report = import_source(conn, connector, label=args.label)
    print(report.summary())
    for reason, count in report.skip_reasons.items():
        print(f"  skipped {count}: {reason}")
    for w in report.warnings:
        print(f"  warning: {w}")
    return 0


def _ask_in_terminal(question: str, default: str) -> str:
    try:
        answer = input(question)
        return answer if answer.strip() else default          # Enter alone means the answer shown as the default
    except EOFError:
        raise CliError("setup asks questions and needs a terminal: run it there, or add --yes (and --git-root, --notes, --me) to answer without asking") from None


def _refresh(conn, args) -> int:
    settings = get_settings()
    cfg = load_config(settings.sources_path)
    if cfg is None:
        raise CliError(f"nothing is connected yet ({settings.sources_path} does not exist): run 'setup' first")
    result = refresh(conn, cfg, settings.inbox_dir, args.tz, only=getattr(args, "only", None),
                     complain=lambda m: print(m, file=sys.stderr))
    if not result.reports and not result.failures:
        print(f"nothing to read: no connected sources and nothing in {settings.inbox_dir}. Run 'setup', or drop a .ics or .mbox file in that folder.")
        return 0
    print(f"read {len(result.reports)} source(s): {result.inserted} new events, {result.updated} changed"
          + (f"; {len(result.failures)} could not be read" if result.failures else ""))
    return 1 if result.failures else 0


def _setup(args) -> int:
    settings = get_settings()
    if args.show or args.remove is not None:
        cfg = load_config(settings.sources_path)
        if cfg is None:
            raise CliError(f"nothing is connected yet ({settings.sources_path} does not exist)")
        if args.remove is not None:
            gone = remove_source(cfg, args.remove)
            save_config(settings.sources_path, cfg)
            print(f"disconnected {gone['kind']} {gone.get('label') or gone['path']}. What was read from it stays in the database ('sources', then 'forget N --yes' erases it).")
            return 0
        print("\n".join(describe(cfg)) or "no sources connected")
        print(f"inbox folder: {settings.inbox_dir}")
        return 0
    ask = (lambda q, d: d) if args.yes else _ask_in_terminal
    result = run_setup(settings, ask=ask, git_roots=args.git_root, notes_dirs=args.notes, me=args.me,
                       keep_titles=False if args.no_titles else None, downloads=Path(args.downloads) if args.downloads else None,
                       interactive=not args.yes)
    if args.no_read:
        return 0
    if not args.yes and ask("\nRead them now? [Y/n]: ", "y").strip().lower() in ("n", "no"):
        print("Run 'refresh' whenever you want to read them.")
        return 0
    with opened(args) as conn:
        return _refresh(conn, args)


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


def _insights(conn, args) -> int:
    import json

    import pandas as pd

    from src.insights.detect import analyze
    from src.insights.metrics import DEFAULT_PARAMS, build
    from src.model.timeuse import Params
    if args.perms < 99:
        raise CliError("--perms must be at least 99")
    if not 0 < args.alpha < 1:
        raise CliError("--alpha must be between 0 and 1")
    if args.rows < 1:
        raise CliError("--rows must be at least 1")
    try:
        params = Params(day_start_hour=args.day_start) if args.day_start is not None else DEFAULT_PARAMS
    except ValueError as e:
        raise CliError(str(e)) from e
    truth = None
    if args.truth:
        try:
            truth = json.loads(Path(args.truth).read_text())
        except (OSError, ValueError) as e:
            raise CliError(f"cannot read {args.truth}: {e}") from e
    data = build(conn, params, _load_classes(args))
    if data.n_days == 0:
        print("nothing to show: import a source first")
        return 0
    report = analyze(data, n_perm=args.perms, seed=args.seed, alpha=args.alpha)
    if args.evidence:
        item = report.by_id(args.evidence)
        if item is None:
            raise CliError(f"no finding called {args.evidence!r}; the ids are listed by `insights --all`")
        _print_evidence(item, args.rows)
        return 0
    days = data.days["date"]
    print(f"{data.n_days} days ({days.iloc[0]} .. {days.iloc[-1]}, day starts {params.day_start_hour:02d}:00). {report.n_tests} tests "
          f"corrected together (Benjamini-Hochberg, false discovery rate {args.alpha:g}), {args.perms} shuffles each, seed {args.seed}.")
    print("A finding must be unlikely by chance (q) and big enough to matter; unusual days and weeks are measured in robust "
          "standard deviations (z) from what is usual around them.\n")
    shown = report.insights if args.all else report.found
    titles = {"trend": "Trends", "change": "Changes", "weekday": "Weekdays", "hours": "Times of the week",
              "week": "Unusual weeks", "day": "Unusual days"}
    for kind, title in titles.items():
        items = [i for i in shown if i.kind == kind]
        if not items:
            continue
        print(title)
        for i in sorted(items, key=lambda i: (not i.significant, i.q if i.q is not None else -abs(i.z or 0), i.id)):
            mark = "*" if i.significant else " "
            score = f"q={i.q:.3f}" if i.q is not None else f"z={i.z:+.1f}"
            note = ""
            if "explained_by" in i.where:
                note = f"  [told as {', '.join(map(str, i.where['explained_by'])) if isinstance(i.where['explained_by'], list) else i.where['explained_by']}]"
            elif "in_week" in i.where:
                note = f"  [part of the week of {i.where['in_week']}]"
            print(f" {mark} {score:<9} {i.id}{note}\n      {i.statement}")
        print()
    print(f"{len(report.found)} findings" + ("" if args.all else f" ({len(report.insights) - len(report.found)} more tested or flagged "
          "and not reported: --all lists them)") + ". `insights --evidence ID` shows the rows behind one.")
    if truth is not None:
        _print_scorecard(report, truth)
    return 0


def _print_evidence(item, rows: int) -> None:
    print(f"{item.id}  ({'reported' if item.significant else 'not reported'})")
    print(f"  {item.statement}")
    print(f"  method: {item.method}")
    if item.p is not None:
        print(f"  p = {item.p:.4f} from the shuffles; q = {item.q:.4f} after the correction")
    if item.z is not None:
        print(f"  z = {item.z:+.2f}")
    sizes = ", ".join(f"{k} {v:.4g}" if isinstance(v, float) else f"{k} {v}" for k, v in item.effect.items())
    print(f"  size: {sizes}; big enough to matter: {'yes' if item.big_enough else 'no'}")
    for k, v in item.where.items():
        print(f"  {k}: {v}")
    ev = item.evidence
    print(f"\nevidence ({len(ev)} rows{', first ' + str(rows) if len(ev) > rows else ''}):")
    print(ev.head(rows).to_string(index=False, float_format=lambda x: f"{x:.2f}"))


def _print_scorecard(report, truth: dict) -> None:
    from src.insights.evaluate import score
    sc = score(report, truth)
    print(f"\nAgainst the answer key (seed {truth.get('seed')}): {sc.hits} of {len(sc.planted)} planted patterns found")
    for c in sc.planted:
        print(f"  {'found ' if c.found else 'MISSED'}  {c.id}: {c.rule}" + (f"  <- {', '.join(c.matched)}" if c.matched else ""))
        if not c.found and c.detail:
            print(f"            measured: {c.detail}")
    for c in sc.known:
        print(f"  {'found ' if c.found else 'partly' if c.matched else 'MISSED'}  {c.id} (not a pattern, a known event): {c.rule}"
              + (f"; {c.detail}" if c.detail else ""))
    print(f"  {len(sc.false_positives)} findings about the streams planted with no structure (false positives)"
          + (": " + ", ".join(i.id for i in sc.false_positives) if sc.false_positives else ""))
    print(f"  {len(sc.others)} other findings: not in the key, so neither right nor wrong (real features of this random person, or chance)")


def _ask(conn, args) -> int:
    import json
    from datetime import date

    from src.ask.execute import Context, execute
    from src.ask.llm import LLMError, Ollama
    from src.ask.parse import understand
    from src.ask.plan import PlanError
    from src.insights.metrics import DEFAULT_PARAMS, build
    if args.rows < 1:
        raise CliError("--rows must be at least 1")
    today = None
    if args.today:
        try:
            today = date.fromisoformat(args.today)
        except ValueError as e:
            raise CliError(f"--today must be a date like 2026-05-24, not {args.today!r}") from e
    data = build(conn, DEFAULT_PARAMS, _load_classes(args))
    try:
        ctx = Context.of(data, today)
    except PlanError as e:
        raise CliError(str(e)) from e
    client = None
    if args.parser == "model":
        try:
            client = Ollama(model=args.model)
        except LLMError as e:
            raise CliError(str(e)) from e
    last = data.days["date"].iloc[-1]
    parsed = understand(args.question, ctx.today, ctx.first, last, parser=args.parser, client=client)
    if args.plan or parsed.plan is None:
        print(f"plan ({parsed.source}): {json.dumps(parsed.raw)}")
    if parsed.source == "rules (model unavailable)":
        print(f"note: the model could not be used ({parsed.error}), so the keyword rules read the question")
    if parsed.plan is None:
        raise CliError(f"the question could not be turned into a plan that can be run: {parsed.error}")
    try:
        result = execute(parsed.plan, ctx)
    except PlanError as e:
        raise CliError(str(e)) from e
    print(f"Understood as: {result.understood}")
    print(result.answer)
    for n in result.notes:
        print(f"  note: {n}")
    fmt = lambda x: f"{x:.2f}"  # noqa: E731
    plan = parsed.plan
    single = plan.kind == "measure" and plan.by == "none" and plan.compare is None      # the sentence already says it all
    if len(result.table) and plan.kind != "unsupported" and not single:
        t = result.table
        print(f"\n{t.head(args.rows).to_string(index=False, float_format=fmt)}" + (f"\n({len(t)} rows, first {args.rows})" if len(t) > args.rows else ""))
    if args.evidence:
        ev = result.evidence
        if len(ev):
            print(f"\nevidence ({len(ev)} rows{', first ' + str(args.rows) if len(ev) > args.rows else ''}):")
            print(ev.head(args.rows).to_string(index=False, float_format=fmt))
        else:
            print("\nevidence: no rows")
    return 0


def _report(conn, args) -> int:
    import json
    from datetime import date

    from src.insights.detect import analyze, fmt
    from src.insights.metrics import DEFAULT_PARAMS, build
    from src.report.build import ReportError, as_json, build_report
    from src.report.page import render, write
    if args.perms < 99:
        raise CliError("--perms must be at least 99")
    today = None
    if args.today:
        try:
            today = date.fromisoformat(args.today)
        except ValueError as e:
            raise CliError(f"--today must be a date like 2026-05-24, not {args.today!r}") from e
    data = build(conn, DEFAULT_PARAMS, _load_classes(args))
    try:
        if data.n_days == 0:
            raise ReportError("there is no data yet: import a source first")
        insights = None if args.no_insights else analyze(data, n_perm=args.perms)
        report = build_report(data, args.period, today=today, insights=insights)
    except ReportError as e:
        raise CliError(str(e)) from e
    out = Path(args.out) if args.out else get_settings().data_dir / "reports" / f"report-{report.start}-{report.end}.html"
    write(out, render(report))
    if args.json:
        write(Path(args.json), json.dumps(as_json(report), indent=1, default=str) + "\n")
    print(f"{report.start} to {report.end} ({report.n_days} days)")
    for n in report.notes:
        print(f"  note: {n}")
    for k in report.kpis:
        value = fmt(k.value, "min") if k.unit == "min" else f"{k.value:,.0f}"
        change = f"  ({k.change:+.0%} against the {report.n_days} days before)" if k.change is not None else ""
        print(f"  {k.label + (' (average)' if k.unit == 'min' else ''):<28} {value}{change}")
    if insights is not None:
        nf, ns = len(report.findings), len(report.spanning)
        print(f"  {nf} finding{'s' if nf != 1 else ''} in this period, {ns} across all the data")
    print(f"wrote {out}" + (f" and {args.json}" if args.json else "") + " (readable by you only)")
    return 0


def _short(value: float, unit: str) -> str:
    """A forecast number in a narrow column: 2h10, 45m, 09:30, 3.5."""
    if value != value:
        return "-"
    if unit == "min":
        m = int(round(value))
        return f"{m // 60}h{m % 60:02d}" if m >= 60 else f"{m}m"
    if unit == "clock":
        total = int(round(value * 60)) % 1440
        return f"{total // 60:02d}:{total % 60:02d}"
    return f"{value:.1f}"


def _forecast(conn, args) -> int:
    import json
    from datetime import date, timedelta

    from src.forecast.backtest import HORIZON, MIN_GAIN, ForecastError, as_json, model_label, run
    from src.insights.detect import fmt
    from src.insights.metrics import DEFAULT_PARAMS, WEEKDAY_NAMES, build
    from src.report.page import write
    data = build(conn, DEFAULT_PARAMS, _load_classes(args))
    try:
        b = run(data, args.metric)
    except ForecastError as e:
        raise CliError(str(e)) from e
    end = b.start + timedelta(days=HORIZON - 1)
    print(f"Forecast for {b.start} to {end}, the {HORIZON} days after your data ends"
          + (f" (your data ends on {b.last}, before today)" if b.last < date.today() - timedelta(days=1) else "") + ".")
    print(f"Each method forecast {len(b.origins)} past weeks from the days before them: the first {b.n_validation} weeks chose "
          f"a method, the last {b.n_heldout} judged it. A method is kept only if its error on those {b.n_heldout} weeks is at least "
          f"{MIN_GAIN:.0%} below the better plain baseline's (the same weekday last week, or the mean of the last 28 days).\n")
    width = max(len(r.label) for r in b.results)
    for r in b.results:
        cand, base = r.heldout_mae[r.chosen], r.baseline_heldout
        unit = "min" if r.unit == "clock" else r.unit                     # a clock error is a number of hours
        err = (lambda x: fmt(x * 60, "min")) if r.unit == "clock" else (lambda x: fmt(x, unit))
        if r.kept:
            head = f"kept: {model_label(r.chosen)}"
            why = (f"off by {err(cand)} a day against {err(base)}, {r.gain:.0%} less; better in {r.wins} of {r.weeks_compared} "
                   f"held-out weeks")
        else:
            head = f"baseline: {model_label(r.fallback)}"
            gain = "no better" if r.gain is None or r.gain <= 0 else f"only {r.gain:.0%} better"
            why = f"the best other method ({model_label(r.chosen)}) was {gain} on the held-out weeks ({err(cand)} against {err(base)})"
        cover = f"; the 80% range held {r.coverage:.0%} of held-out days" if r.coverage is not None else ""
        print(f"  {r.label:<{width}}  {head}")
        print(f"  {'':<{width}}  {why}{cover}")
        if r.used == "weekday_mean_since_change" and r.change_day:
            print(f"  {'':<{width}}  the level changed around {r.change_day}, so only the days since then are used")
    days = b.results[0].forecast
    print("\n  " + " " * width + "".join(f"{WEEKDAY_NAMES[w][:3]} {d.day:>2}".rjust(9) for d, w in zip(days["date"], days["weekday"])))
    for r in b.results:
        print(f"  {r.label:<{width}}" + "".join(_short(v, r.unit).rjust(9) for v in r.forecast["value"]))
    if args.detail:
        for r in b.results:
            print(f"\n{r.label}: each day's forecast and 80% range")
            for _, f in r.forecast.iterrows():
                print(f"  {WEEKDAY_NAMES[f['weekday']][:3]} {f['date']}  {fmt(f['value'], r.unit):>14}   "
                      f"{fmt(f['low'], r.unit)} to {fmt(f['high'], r.unit)}")
            print(f"  backtest: error a day per week ({'hours' if r.unit == 'clock' else r.unit})")
            w = r.weekly.copy()
            w.columns = ["week of", "split", "same weekday", "28-day mean", "weekday median", "since change"]
            print("  " + w.to_string(index=False, float_format=lambda x: f"{x:.2f}").replace("\n", "\n  "))
    if args.json:
        write(Path(args.json), json.dumps(as_json(b), indent=1) + "\n")
        print(f"\nwrote {args.json} (readable by you only)")
    return 0


def _suggest(conn, args) -> int:
    import json

    from src.forecast.backtest import ForecastError
    from src.forecast.suggest import ASSOCIATION, MIN_GROUP, as_json, suggest
    from src.insights.metrics import DEFAULT_PARAMS, build
    from src.report.page import write
    if args.perms < 99:
        raise CliError("--perms must be at least 99")
    data = build(conn, DEFAULT_PARAMS, _load_classes(args))
    try:
        cut, items = suggest(data, n_perm=args.perms, seed=args.seed)
    except ForecastError as e:
        raise CliError(str(e)) from e
    if args.evidence:
        item = next((s for s in items if s.id == args.evidence), None)
        if item is None:
            raise CliError(f"no comparison {args.evidence!r}: choose from {', '.join(s.id for s in items)}")
        print(f"{item.id}: {item.question}  ({item.status})")
        print(item.evidence.to_string(index=False, float_format=lambda x: f"{x:.2f}"))
        return 0
    print(f"{len(items)} comparisons, written before looking at any data. Each is tested on the days before {cut} and shown only "
          f"if it is clear there, big enough to matter, and holds again (the same way, at least half as large) from {cut} on.\n")
    shown = [s for s in items if s.shown]
    for s in shown:
        print(f"  {s.statement}")
        print(f"    {s.advice}" if s.advice else "    (no suggestion: the difference goes the other way from the one advice could act on)")
    if shown:
        print(f"  {ASSOCIATION}\n")
    else:
        print("  Nothing to suggest: no comparison passed.\n")
    rest = [s for s in items if not s.shown]
    if rest:
        print("Not shown:")
    for s in rest:
        e, l_ = s.earlier, s.later
        if s.status == "too few days":
            why = (f"before {cut}: {e['n_in']} days in the group and {e['n_out']} not; from then: {l_['n_in']} and {l_['n_out']} "
                   f"({MIN_GROUP} needed on each side)")
        elif s.status == "not clear on the earlier weeks":
            why = f"q = {e['q']:.2f} after the correction"
        else:
            why = s.statement
            if s.status == "did not hold on the later weeks":
                why += f" From {cut} the difference was {l_['diff']:+.2f}, against {e['diff']:+.2f} before."
        print(f"  {s.id}: {s.question}\n    {s.status}: {why}")
    if args.json:
        write(Path(args.json), json.dumps(as_json(cut, items), indent=1) + "\n")
        print(f"\nwrote {args.json} (readable by you only)")
    return 0


def _snapshot(conn, args):
    from src.export import Snapshot
    return Snapshot.read(conn, _load_classes(args))


def _export(conn, args) -> int:
    from datetime import date

    from src.export import bundle
    from src.report.page import write
    snap = _snapshot(conn, args)
    out = Path(args.out) if args.out else get_settings().data_dir / "exports" / f"export-{date.today()}.zip"
    data = bundle(snap)
    write(out, data)
    print(f"wrote {out} ({len(data):,} bytes; {len(snap.events):,} events, {snap.data.n_days} days; readable by you only)")
    return 0


def _serve(snap, args) -> int:
    from src.web.serve import ServeError, check_host, serve
    try:
        host = check_host(args.host)
    except ServeError as e:
        raise CliError(str(e)) from e
    if not 0 < args.port < 65536:
        raise CliError("--port must be between 1 and 65535")
    print(f"serving {snap.data.n_days} days of data at http://{host}:{args.port}  (this computer only; read-only; Ctrl+C stops it)")
    serve(snap, host, args.port)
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
            if args.cmd == "setup":
                return _setup(args)
            with opened(args) as conn:
                if args.cmd == "refresh":
                    return _refresh(conn, args)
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
                if args.cmd == "insights":
                    return _insights(conn, args)
                if args.cmd == "ask":
                    return _ask(conn, args)
                if args.cmd == "report":
                    return _report(conn, args)
                if args.cmd == "forecast":
                    return _forecast(conn, args)
                if args.cmd == "suggest":
                    return _suggest(conn, args)
                if args.cmd == "export":
                    return _export(conn, args)
                if args.cmd == "serve":
                    snap = _snapshot(conn, args)
                else:
                    return _import(conn, args)
            return _serve(snap, args)           # the database is closed (and an encrypted one sealed) before serving
    except (ConnectorError, VaultError, CliError, NetworkBlocked, ClassRulesError, ConnectError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
