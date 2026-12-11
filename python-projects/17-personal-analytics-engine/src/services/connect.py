"""Connecting your data the easy way: `setup` finds what is there and asks, `refresh` reads all of it again.

    setup     looks in the usual places (Chrome's profiles, Downloads, folders you name), shows the exact paths it found and asks
              which to connect. Looking only lists file names; nothing is read until you say yes. Your answers are saved as paths
              and choices in one small file (sources.json, readable by you only). No data is ever kept in it.
    refresh   reads every connected source again and adds what is new. Importing is repeatable, so nothing is counted twice.
              It also reads anything you dropped in the inbox folder: *.ics, *.mbox, and a folder called notes.

Nothing runs in the background. A source is read when you run `refresh`, from the path you approved, and never changed.
"""
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from src.connectors.base import SOURCE_KINDS, Connector, ConnectorError
from src.connectors.chrome import ChromeHistory
from src.connectors.git import GitHistory, git_user_email
from src.connectors.ics import IcsCalendar
from src.connectors.mbox import MailArchive
from src.connectors.notes import MarkdownNotes
from src.services.ingest import ImportReport, import_source

CONFIG_VERSION = 1
MAX_DEPTH = 3                       # how far below a folder you name to look for git repositories
MAX_REPOS = 200
SKIP_DIRS = {"node_modules", "venv", ".venv", "env", "__pycache__", "site-packages", "build", "dist", "target", "Library", "Pods"}
COMMON_CODE_DIRS = ("code", "Code", "Developer", "dev", "projects", "Projects", "src", "repos", "workspace",
                    "Documents/GitHub", "Documents/Code", "GitHub")


class ConnectError(Exception):
    """The sources file or a setup answer is not usable."""


# ------------------------------------------------------------------------------------------------ the saved choices
@dataclass
class Config:
    me: list = field(default_factory=list)          # your own addresses: they pick your commits and tell sent mail from received
    keep_titles: bool = True                        # titles of meetings and notes, subjects of commits and mails (page titles: never, unless asked)
    sources: list = field(default_factory=list)     # {"kind", "path", "label", and for git "mine_only"}

    def paths(self) -> set:
        return {_key(s["kind"], s["path"]) for s in self.sources}


def _key(kind: str, path) -> tuple:
    return kind, str(Path(path).expanduser().resolve())


def clean_addresses(values) -> list:
    out = []
    for v in values:
        v = str(v).strip().lower()
        if "@" in v and " " not in v and v not in out:
            out.append(v)
    return out


def load_config(path: Path) -> Config | None:
    """The saved choices, or None if there is no file. A file that cannot be understood is refused with the reason."""
    path = Path(path)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConnectError(f"cannot read {path} ({e}); fix it or delete it and run setup again") from e
    if not isinstance(raw, dict) or raw.get("version") != CONFIG_VERSION:
        raise ConnectError(f"{path} is not a sources file this version understands (version {CONFIG_VERSION})")
    me, titles, sources = raw.get("me", []), raw.get("keep_titles", True), raw.get("sources", [])
    if not isinstance(me, list) or not isinstance(titles, bool) or not isinstance(sources, list):
        raise ConnectError(f"{path}: 'me' must be a list, 'keep_titles' true or false, 'sources' a list")
    checked = []
    for i, s in enumerate(sources, 1):
        if not isinstance(s, dict) or s.get("kind") not in SOURCE_KINDS or not isinstance(s.get("path"), str) or not s["path"]:
            raise ConnectError(f"{path}: source {i} needs a 'kind' ({', '.join(sorted(SOURCE_KINDS))}) and a 'path'")
        if s.get("label") is not None and not isinstance(s["label"], str):
            raise ConnectError(f"{path}: source {i}: 'label' must be text")
        for k in ("mine_only", "keep_titles"):
            if k in s and not isinstance(s[k], bool):
                raise ConnectError(f"{path}: source {i}: '{k}' must be true or false")
        checked.append({k: s[k] for k in ("kind", "path", "label", "mine_only", "keep_titles") if k in s})
    return Config(me=clean_addresses(me), keep_titles=titles, sources=checked)


def save_config(path: Path, cfg: Config) -> None:
    """Written whole or not at all, readable by you only."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"version": CONFIG_VERSION, "me": cfg.me, "keep_titles": cfg.keep_titles, "sources": cfg.sources},
                      indent=2, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ------------------------------------------------------------------------------------------------ building connectors
def build_connector(kind: str, path, *, tz: str, author: str | None = None, me=(), keep_titles: bool = True,
                    keep_subjects: bool = True) -> Connector:
    if kind == "chrome":
        return ChromeHistory(path, keep_titles=keep_titles, tz=tz)
    if kind == "git":
        return GitHistory(path, author=author, keep_subjects=keep_subjects)
    if kind == "ics":
        return IcsCalendar(path, keep_titles=keep_titles, tz=tz)
    if kind == "notes":
        return MarkdownNotes(path, keep_titles=keep_titles, tz=tz)
    return MailArchive(path, me=list(me), keep_subjects=keep_subjects)


# ------------------------------------------------------------------------------------------------ finding things
def chrome_histories(home: Path, platform: str = sys.platform) -> list:
    """(profile name, History file) for each Chrome or Chromium profile that has one."""
    if platform == "darwin":
        bases = [home / "Library" / "Application Support" / "Google" / "Chrome", home / "Library" / "Application Support" / "Chromium"]
    elif platform.startswith("win"):
        bases = [home / "AppData" / "Local" / "Google" / "Chrome" / "User Data", home / "AppData" / "Local" / "Chromium" / "User Data"]
    else:
        bases = [home / ".config" / "google-chrome", home / ".config" / "chromium"]
    found = []
    for base in bases:
        if not base.is_dir():
            continue
        brand = "Chromium" if base.parent.name == "Chromium" or base.name.lower() == "chromium" else "Chrome"
        for profile in sorted(p for p in base.iterdir() if p.is_dir() and (p.name == "Default" or re.fullmatch(r"Profile \d+", p.name))):
            history = profile / "History"
            if history.is_file():
                found.append((f"{brand} ({profile.name})", history))
    return found


def git_repositories(root: Path) -> tuple:
    """(repositories found below root, whether the list was cut short). Hidden folders, installed packages and links are not entered."""
    root = Path(root).expanduser().resolve()
    repos, cut = [], False
    if not root.is_dir():
        return repos, cut
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        if ".git" in dirnames or ".git" in filenames:         # a submodule or worktree has .git as a file
            repos.append(here)
            if len(repos) > MAX_REPOS:
                return repos[:MAX_REPOS], True
            dirnames[:] = []                                   # what is inside a repository is not another one to list
            continue
        if len(here.parts) - base_depth >= MAX_DEPTH:
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
    return repos, cut


def files_with_suffix(folder: Path, suffix: str) -> list:
    """Regular files directly inside folder whose name ends in suffix (any case); not looking deeper."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".") and p.name.lower().endswith(suffix))


def code_folders(home: Path) -> list:
    """Folders that often hold code and exist; two names for one folder (a link, or 'code' and 'Code' on a case-insensitive disk) are listed once."""
    out = []
    for d in COMMON_CODE_DIRS:
        p = home / d
        if p.is_dir() and not any(p.samefile(q) for q in out):
            out.append(p)
    return out


def parse_choice(answer: str, n: int):
    """Which of n numbered items an answer picks: [] for none, all of them for Enter or yes, or the numbers given (1,3-4). None if unclear."""
    a = answer.strip().lower()
    if a in ("", "y", "yes", "a", "all"):
        return list(range(n))
    if a in ("n", "no", "none", "skip", "s"):
        return []
    picked = set()
    for part in a.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            return None
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        if lo < 1 or hi < lo or hi > n:
            return None
        picked.update(range(lo - 1, hi))
    return sorted(picked)


# ------------------------------------------------------------------------------------------------ setup
@dataclass
class SetupResult:
    config: Config
    added: int
    path: Path


def run_setup(settings, *, ask: Callable[[str, str], str], say: Callable[[str], None] = print, home: Path | None = None,
              platform: str = sys.platform, git_roots=(), notes_dirs=(), me=(), keep_titles: bool | None = None,
              downloads: Path | None = None, interactive: bool = True) -> SetupResult:
    """Find what can be connected, ask about each group, and save the answers. `ask(question, default)` returns the answer."""
    home = Path(home) if home else Path.home()
    downloads = Path(downloads) if downloads else home / "Downloads"
    cfg = load_config(settings.sources_path) or Config()
    first_time = not cfg.sources and not cfg.me
    have = cfg.paths()
    added = 0

    def pick(heading: str, items: list) -> list:
        """items: (label, path). Shows them numbered and returns the chosen ones."""
        items = [(label, p) for label, p in items if _key("*", p)[1] not in {k[1] for k in have}]
        if not items:
            return []
        say(heading)
        for i, (label, p) in enumerate(items, 1):
            say(f"  {i}. {label}  {p}")
        while True:
            chosen = parse_choice(ask(f"Connect {'it' if len(items) == 1 else 'these'}? [Y = all, n = none, or numbers like 1,3]: ", "y"), len(items))
            if chosen is not None:
                return [items[i] for i in chosen]
            say("  please answer y, n, or numbers from the list")

    def add(kind: str, path: Path, label: str, **extra) -> None:
        nonlocal added
        k = _key(kind, path)
        if k in cfg.paths():
            return
        cfg.sources.append({"kind": kind, "path": k[1], "label": label, **extra})
        added += 1

    say("Looking in the usual places. This only lists names; nothing is read until you say yes.\n")

    # your address(es)
    if me:
        cfg.me = clean_addresses(me)
    elif not cfg.me:
        guess = git_user_email() or ""
        shown = guess or "none"
        answer = ask(f"Your email address(es), comma separated. They pick out your own commits and tell sent mail from received [{shown}]: ", guess)
        cfg.me = clean_addresses(re.split(r"[,\s]+", answer))
    if keep_titles is not None:
        cfg.keep_titles = keep_titles
    elif first_time:
        cfg.keep_titles = ask("Keep the titles of meetings and notes and the subjects of commits and mails (page titles are never kept)? [Y/n]: ",
                              "y").strip().lower() not in ("n", "no")

    # Chrome
    chrome = chrome_histories(home, platform)
    if not chrome:
        say("Chrome: no history file found in the usual place.")
    for label, p in pick("Chrome history (Chrome can stay open; a copy is read):", chrome):
        add("chrome", p, label, keep_titles=False)

    # git
    roots = [Path(r).expanduser() for r in git_roots]
    if not roots and interactive:
        suggestions = code_folders(home)
        if suggestions:
            say("\nFolders that often hold code: " + ", ".join(str(s) for s in suggestions))
        while True:
            answer = ask("Folder to search for git repositories (Enter when done): ", "").strip()
            if not answer:
                break
            root = Path(answer).expanduser()
            if not root.is_dir():
                say(f"  {root} is not a folder")
                continue
            roots.append(root)
            repos, cut = git_repositories(root)
            say(f"  found {len(repos)} repositories in {root}" + (f" (stopped at {MAX_REPOS}; name a deeper folder to see others)" if cut else ""))
            chosen = pick("Git repositories:", [(r.name, r) for r in repos])
            mine = None
            if chosen and cfg.me:
                mine = ask(f"Count only commits by {cfg.me[0]}? [Y/n]: ", "y").strip().lower() not in ("n", "no")
            for label, r in chosen:
                add("git", r, label, mine_only=bool(mine))
        roots = []
    for root in roots:
        repos, _ = git_repositories(root)
        for label, r in pick(f"Git repositories in {root}:", [(r.name, r) for r in repos]):
            add("git", r, label, mine_only=bool(cfg.me))

    # calendars and mail waiting in Downloads
    calendars = files_with_suffix(downloads, ".ics")
    for label, p in pick(f"Calendar files in {downloads}:", [(p.name, p) for p in calendars]):
        add("ics", p, label)
    mailboxes = files_with_suffix(downloads, ".mbox")
    if mailboxes and not cfg.me:
        say(f"Mail files found in {downloads} but no address of yours is known, so sent and received cannot be told apart; skipped.")
        mailboxes = []
    for label, p in pick(f"Mail files in {downloads}:", [(p.name, p) for p in mailboxes]):
        add("mbox", p, label)

    # notes
    notes = [Path(n).expanduser() for n in notes_dirs]
    if not notes and interactive:
        while True:
            answer = ask("Folder of Markdown or text notes (Enter when done): ", "").strip()
            if not answer:
                break
            folder = Path(answer).expanduser()
            if folder.is_dir():
                notes.append(folder)
            else:
                say(f"  {folder} is not a folder")
    for folder in notes:
        if not folder.is_dir():
            raise ConnectError(f"no such notes folder: {folder}")
        add("notes", folder, folder.name or "notes")

    save_config(settings.sources_path, cfg)
    settings.inbox_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(settings.inbox_dir, 0o700)
    say("")
    say(f"Saved {len(cfg.sources)} connected source(s) to {settings.sources_path} ({added} new). It holds paths and choices only.")
    say(f"Files you drop in {settings.inbox_dir} (*.ics, *.mbox, a folder named notes) are read too; no setup needed.")
    return SetupResult(cfg, added, settings.sources_path)


def describe(cfg: Config) -> list:
    out = []
    for i, s in enumerate(cfg.sources, 1):
        extra = " (only my commits)" if s.get("mine_only") else ""
        out.append(f"{i}. {s['kind']:<6} {s.get('label') or '-':<28} {s['path']}{extra}")
    return out


def remove_source(cfg: Config, number: int) -> dict:
    if not 1 <= number <= len(cfg.sources):
        raise ConnectError(f"no connected source number {number} (see 'setup --show')")
    return cfg.sources.pop(number - 1)


# ------------------------------------------------------------------------------------------------ refresh
@dataclass
class Task:
    kind: str
    label: str
    path: str
    build: Callable[[], Connector]


@dataclass
class RefreshResult:
    reports: list = field(default_factory=list)       # ImportReport, one per source read
    failures: list = field(default_factory=list)      # (label, reason)

    @property
    def inserted(self) -> int:
        return sum(r.inserted for r in self.reports)

    @property
    def updated(self) -> int:
        return sum(r.updated for r in self.reports)


def inbox_tasks(inbox: Path, cfg: Config, tz: str) -> list:
    tasks = []
    inbox = Path(inbox).expanduser()
    if not inbox.is_dir():
        return tasks
    for p in files_with_suffix(inbox, ".ics"):
        tasks.append(Task("ics", p.name, str(p), lambda p=p: build_connector("ics", p, tz=tz, keep_titles=cfg.keep_titles)))
    for p in files_with_suffix(inbox, ".mbox"):
        tasks.append(Task("mbox", p.name, str(p), lambda p=p: build_connector(
            "mbox", p, tz=tz, me=cfg.me, keep_subjects=cfg.keep_titles)))
    notes = inbox / "notes"
    if notes.is_dir():
        tasks.append(Task("notes", "inbox notes", str(notes), lambda: build_connector("notes", notes, tz=tz, keep_titles=cfg.keep_titles)))
    return tasks


def planned(cfg: Config, inbox: Path, tz: str, only: str | None = None) -> list:
    tasks = []
    for s in cfg.sources:
        kind, path = s["kind"], s["path"]
        keep = s.get("keep_titles", False if kind == "chrome" else cfg.keep_titles)
        author = cfg.me[0] if kind == "git" and s.get("mine_only") and cfg.me else None
        tasks.append(Task(kind, s.get("label") or Path(path).name, path,
                          lambda kind=kind, path=path, keep=keep, author=author: build_connector(
                              kind, path, tz=tz, author=author, me=cfg.me, keep_titles=keep, keep_subjects=keep)))
    seen = {_key(t.kind, t.path) for t in tasks}
    tasks += [t for t in inbox_tasks(inbox, cfg, tz) if _key(t.kind, t.path) not in seen]
    if only:
        tasks = [t for t in tasks if t.kind == only]
    return tasks


def refresh(conn, cfg: Config, inbox: Path, tz: str, *, only: str | None = None, say: Callable[[str], None] = print,
            complain: Callable[[str], None] | None = None) -> RefreshResult:
    """Read every connected source and everything in the inbox. One source failing does not stop the others."""
    complain = complain or say
    result = RefreshResult()
    for t in planned(cfg, inbox, tz, only):
        if t.kind == "mbox" and not cfg.me:
            result.failures.append((t.label, "no address of yours is known, so sent and received cannot be told apart (run setup --me ADDRESS)"))
            complain(f"error: {t.label}: {result.failures[-1][1]}")
            continue
        try:
            report: ImportReport = import_source(conn, t.build(), label=t.label)
        except ConnectorError as e:
            result.failures.append((t.label, str(e)))
            complain(f"error: {t.label}: {e}")
            continue
        result.reports.append(report)
        say(report.summary())
        for reason, count in report.skip_reasons.items():
            say(f"  skipped {count}: {reason}")
        for w in report.warnings:
            say(f"  warning: {w}")
    return result
