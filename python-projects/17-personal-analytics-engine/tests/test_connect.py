"""setup and refresh: finding what can be connected, asking, saving only paths and choices, and reading it all again."""
import json
import os
import shutil
import sqlite3
import stat
import subprocess
from pathlib import Path

import pytest

from src.cli import main
from src.connectors.git import git_user_email
from src.core.config import Settings, get_settings
from src.core.db import connect
from src.services import connect as C
from src.services.connect import (Config, ConnectError, chrome_histories, code_folders, files_with_suffix, git_repositories,
                                  load_config, parse_choice, refresh, run_setup, save_config)

ME = "maya@example.org"


def settings_in(tmp: Path) -> Settings:
    return Settings(data_dir=tmp / "data", db_path=tmp / "data" / "a.db", tz="Europe/Berlin", classes_path=tmp / "data" / "classes.json",
                    sources_path=tmp / "data" / "sources.json", inbox_dir=tmp / "data" / "inbox")


def scripted(*answers):
    """An ask() that gives the given answers in order and records each question; an empty string means pressing Enter (the default)."""
    given, asked = list(answers), []

    def ask(question, default):
        asked.append(question)
        assert given, f"asked more than expected: {question}"
        answer = given.pop(0)
        return default if answer == "" else answer
    ask.asked, ask.left = asked, given
    return ask


@pytest.fixture
def home(tmp_path, synth):
    """A home folder laid out like a real one, filled with the synthetic person: Chrome profile, Downloads, a code folder."""
    out, _ = synth
    h = tmp_path / "home"
    chrome = h / "Library" / "Application Support" / "Google" / "Chrome" / "Default"
    chrome.mkdir(parents=True)
    shutil.copy(out / "chrome" / "History", chrome / "History")
    (h / "Downloads").mkdir()
    shutil.copy(out / "calendar.ics", h / "Downloads" / "calendar.ics")
    shutil.copy(out / "mail.mbox", h / "Downloads" / "mail.mbox")
    (h / "code").mkdir()
    shutil.copytree(out / "repo", h / "code" / "maya-repo")
    return h


@pytest.fixture
def notes(tmp_path, synth):
    folder = tmp_path / "notes"
    shutil.copytree(synth[0] / "notes", folder)
    return folder


def setup_all(tmp_path, home, notes, **kw):
    s = settings_in(tmp_path)
    kw = {"git_roots": [home / "code"], "notes_dirs": [notes], "me": [ME], **kw}
    result = run_setup(s, ask=kw.pop("ask", lambda q, d: d), say=lambda m: None, home=home, platform="darwin", interactive=False, **kw)
    return s, result


# ------------------------------------------------------------------------------------------------ answers
@pytest.mark.parametrize("answer,n,expected", [
    ("", 3, [0, 1, 2]), ("y", 2, [0, 1]), ("YES", 1, [0]), ("all", 2, [0, 1]), ("n", 3, []), ("none", 3, []), ("s", 3, []),
    ("2", 3, [1]), ("1,3", 3, [0, 2]), ("1-3", 4, [0, 1, 2]), (" 2 , 1 ", 3, [0, 1]), ("3,3", 3, [2]),
    ("0", 3, None), ("4", 3, None), ("3-1", 3, None), ("1,x", 3, None), ("maybe", 3, None), ("1-9", 3, None), ("-1", 3, None),
])
def test_parse_choice(answer, n, expected):
    assert parse_choice(answer, n) == expected


# ------------------------------------------------------------------------------------------------ the saved file
def test_config_round_trip_is_private_and_whole(tmp_path):
    path = tmp_path / "d" / "sources.json"
    cfg = Config(me=[ME], keep_titles=False, sources=[{"kind": "git", "path": "/x/r", "label": "r", "mine_only": True},
                                                      {"kind": "chrome", "path": "/x/History", "label": "c", "keep_titles": False}])
    save_config(path, cfg)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in path.parent.iterdir()] == ["sources.json"]          # no temporary file left behind
    back = load_config(path)
    assert back.me == [ME] and back.keep_titles is False and back.sources == cfg.sources


def test_a_failed_save_leaves_the_old_file_and_no_leftovers(tmp_path, monkeypatch):
    path = tmp_path / "sources.json"
    save_config(path, Config(me=[ME]))
    before = path.read_text()
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        save_config(path, Config(me=["other@example.org"]))
    monkeypatch.undo()
    assert path.read_text() == before and [p.name for p in tmp_path.iterdir()] == ["sources.json"]


def test_no_file_means_nothing_connected(tmp_path):
    assert load_config(tmp_path / "none.json") is None


@pytest.mark.parametrize("text,reason", [
    ("{not json", "cannot read"),
    ("[]", "not a sources file"),
    ('{"version": 2, "sources": []}', "not a sources file"),
    ('{"version": 1, "me": "a@b", "sources": []}', "must be a list"),
    ('{"version": 1, "keep_titles": "yes", "sources": []}', "keep_titles"),
    ('{"version": 1, "sources": {}}', "sources"),
    ('{"version": 1, "sources": ["x"]}', "source 1 needs"),
    ('{"version": 1, "sources": [{"kind": "twitter", "path": "/x"}]}', "source 1 needs"),
    ('{"version": 1, "sources": [{"kind": "git"}]}', "source 1 needs"),
    ('{"version": 1, "sources": [{"kind": "git", "path": ""}]}', "source 1 needs"),
    ('{"version": 1, "sources": [{"kind": "git", "path": "/x", "label": 3}]}', "'label' must be text"),
    ('{"version": 1, "sources": [{"kind": "git", "path": "/x", "mine_only": "yes"}]}', "'mine_only' must be true or false"),
    ('{"version": 1, "sources": [{"kind": "ics", "path": "/x", "keep_titles": 1}]}', "'keep_titles' must be true or false"),
])
def test_a_file_that_cannot_be_understood_is_refused_with_the_reason(tmp_path, text, reason):
    path = tmp_path / "sources.json"
    path.write_text(text)
    with pytest.raises(ConnectError, match=reason):
        load_config(path)


def test_unknown_keys_are_dropped_and_addresses_cleaned(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"version": 1, "me": [" A@B.org ", "a@b.org", "no-at", "x y@z"], "sources": [
        {"kind": "ics", "path": "/x/c.ics", "password": "hunter2"}]}))
    cfg = load_config(path)
    assert cfg.me == ["a@b.org"] and cfg.sources == [{"kind": "ics", "path": "/x/c.ics"}]


# ------------------------------------------------------------------------------------------------ finding things
@pytest.mark.parametrize("platform,parts", [
    ("darwin", ("Library", "Application Support", "Google", "Chrome")),
    ("linux", (".config", "google-chrome")),
    ("win32", ("AppData", "Local", "Google", "Chrome", "User Data")),
])
def test_chrome_profiles_are_found_where_each_system_keeps_them(tmp_path, platform, parts):
    base = tmp_path.joinpath(*parts)
    for name in ("Default", "Profile 2", "Profile 10", "Guest Profile", "System Profile", "Profile x", "Crashpad"):
        (base / name).mkdir(parents=True)
        (base / name / "History").write_text("x")
    (base / "Profile 3").mkdir()                                   # a profile that never recorded history
    found = chrome_histories(tmp_path, platform)
    assert [label for label, _ in found] == ["Chrome (Default)", "Chrome (Profile 10)", "Chrome (Profile 2)"]
    assert all(p.name == "History" and p.is_file() for _, p in found)


def test_chromium_is_named_as_such_and_other_systems_dirs_are_ignored(tmp_path):
    (tmp_path / ".config" / "chromium" / "Default").mkdir(parents=True)
    (tmp_path / ".config" / "chromium" / "Default" / "History").write_text("x")
    (tmp_path / "Library" / "Application Support" / "Google" / "Chrome" / "Default").mkdir(parents=True)
    (tmp_path / "Library" / "Application Support" / "Google" / "Chrome" / "Default" / "History").write_text("x")
    assert [l for l, _ in chrome_histories(tmp_path, "linux")] == ["Chromium (Default)"]
    assert [l for l, _ in chrome_histories(tmp_path, "darwin")] == ["Chrome (Default)"]
    assert chrome_histories(tmp_path / "empty", "linux") == []


def test_chromium_on_macos_is_found_too(tmp_path):
    base = tmp_path / "Library" / "Application Support"
    for brand, name in (("Google/Chrome", "Default"), ("Chromium", "Profile 1")):
        (base / brand / name).mkdir(parents=True)
        (base / brand / name / "History").write_text("x")
    assert [l for l, _ in chrome_histories(tmp_path, "darwin")] == ["Chrome (Default)", "Chromium (Profile 1)"]


def make_repo(path: Path, dotgit_file=False):
    path.mkdir(parents=True, exist_ok=True)
    if dotgit_file:
        (path / ".git").write_text("gitdir: ../elsewhere\n")
    else:
        (path / ".git").mkdir()
    return path


def test_git_repositories_are_found_below_a_folder_but_not_inside_each_other_or_in_junk(tmp_path):
    root = tmp_path / "code"
    a, b = make_repo(root / "a"), make_repo(root / "group" / "b")
    make_repo(a / "vendor" / "inner")                               # inside a repository: not listed
    make_repo(root / "node_modules" / "pkg")
    make_repo(root / ".hidden" / "h")
    make_repo(root / "venv" / "lib" / "v")
    sub = make_repo(root / "group" / "sub", dotgit_file=True)       # a submodule: .git is a file
    make_repo(root / "l1" / "l2" / "l3" / "deep")                   # too deep (4 below root)
    shallow = make_repo(root / "l1" / "l2" / "ok")
    repos, cut = git_repositories(root)
    assert sorted(repos) == sorted([a, b, sub, shallow]) and cut is False
    assert git_repositories(tmp_path / "missing") == ([], False)
    assert git_repositories(a)[0] == [a]                            # the folder itself may be a repository


def test_git_repository_search_is_capped_and_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "MAX_REPOS", 3)
    for i in range(5):
        make_repo(tmp_path / f"r{i}")
    repos, cut = git_repositories(tmp_path)
    assert len(repos) == 3 and cut is True
    monkeypatch.setattr(C, "MAX_REPOS", 5)
    repos, cut = git_repositories(tmp_path)
    assert len(repos) == 5 and cut is False                         # exactly as many as the cap is not "cut short"


def test_links_are_not_followed_when_searching(tmp_path):
    outside = make_repo(tmp_path / "outside" / "secret-repo")
    root = tmp_path / "code"
    root.mkdir()
    (root / "link").symlink_to(outside.parent)
    assert git_repositories(root) == ([], False)


def test_files_are_listed_by_ending_only_directly_inside_the_folder(tmp_path):
    for name in ("a.ics", "B.ICS", ".hidden.ics", "c.mbox", "notes.txt"):
        (tmp_path / name).write_text("x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deep.ics").write_text("x")
    (tmp_path / "dir.ics").mkdir()
    assert [p.name for p in files_with_suffix(tmp_path, ".ics")] == ["B.ICS", "a.ics"]
    assert [p.name for p in files_with_suffix(tmp_path, ".mbox")] == ["c.mbox"]
    assert files_with_suffix(tmp_path / "nope", ".ics") == []


def test_code_folders_lists_each_real_folder_once(tmp_path):
    (tmp_path / "code").mkdir()
    (tmp_path / "dev").symlink_to(tmp_path / "code")                # two names for one folder; "Code" is a third on a case-insensitive disk
    (tmp_path / "Documents" / "GitHub").mkdir(parents=True)
    assert code_folders(tmp_path) == [tmp_path / "code", tmp_path / "Documents" / "GitHub"]


def test_git_user_email_reads_what_git_is_configured_with(tmp_path, monkeypatch):
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[user]\n\temail = me@example.org\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    assert git_user_email() == "me@example.org"
    cfg.write_text("[user]\n\tname = Only A Name\n")
    assert git_user_email() is None
    failed = subprocess.CompletedProcess([], 1, stdout="half@example.org\n", stderr="")      # an answer from a failed run is not an answer
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: failed)
    assert git_user_email() is None
    monkeypatch.undo()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no git")))
    assert git_user_email() is None


# ------------------------------------------------------------------------------------------------ setup
def test_setup_shows_every_exact_path_before_asking_and_reads_nothing(tmp_path, home):
    s, log = settings_in(tmp_path), []
    answers = scripted("y", "y", "y", "y")

    def asking(q, d):
        log.append(("ask", q))
        return answers(q, d) if callable(answers) else d
    result = run_setup(s, ask=asking, say=lambda m: log.append(("say", m)), home=home, platform="darwin", git_roots=[home / "code"],
                       me=[ME], keep_titles=True, interactive=False)
    paths = [home / "Library" / "Application Support" / "Google" / "Chrome" / "Default" / "History", home / "code" / "maya-repo",
             home / "Downloads" / "calendar.ics", home / "Downloads" / "mail.mbox"]
    question_at = [i for i, (k, _) in enumerate(log) if k == "ask"]
    assert len(question_at) == 4
    for q, path in zip(question_at, paths):                            # the path is on screen before the question about it
        assert any(str(path) in m for k, m in log[:q] if k == "say")
    assert not s.db_path.exists()                                       # nothing was read
    assert result.added == 4 and [x["kind"] for x in result.config.sources] == ["chrome", "git", "ics", "mbox"]


def test_choosing_by_number_connects_only_those(tmp_path, home, notes):
    (home / "code" / "second").mkdir()
    shutil.copytree(home / "code" / "maya-repo", home / "code" / "second" / "r2")
    s = settings_in(tmp_path)
    ask = scripted("n", "2", "n", "n")                    # chrome: none; repos (listed as maya-repo, r2): number 2; calendar none; mail none
    result = run_setup(s, ask=ask, say=lambda m: None, home=home, platform="darwin", git_roots=[home / "code"], me=[ME], keep_titles=True,
                       interactive=False)
    assert [(x["kind"], x["label"]) for x in result.config.sources] == [("git", "r2")]


def test_an_unclear_answer_is_asked_again(tmp_path, home):
    s, said = settings_in(tmp_path), []
    ask = scripted("perhaps", "7", "n", "n", "n")
    result = run_setup(s, ask=ask, say=said.append, home=home, platform="darwin", me=[ME], keep_titles=True, interactive=False)
    assert result.config.sources == [] and said.count("  please answer y, n, or numbers from the list") == 2
    assert ask.left == []


def test_running_setup_again_offers_only_what_is_new(tmp_path, home, notes):
    s, first = setup_all(tmp_path, home, notes)
    assert first.added == 5
    (home / "Downloads" / "later.ics").write_text((home / "Downloads" / "calendar.ics").read_text())
    ask = scripted("y")                                                 # only the new calendar is offered
    second = run_setup(s, ask=ask, say=lambda m: None, home=home, platform="darwin", git_roots=[home / "code"], notes_dirs=[notes],
                       interactive=False)
    assert second.added == 1 and len(second.config.sources) == 6 and ask.left == []
    third = run_setup(s, ask=scripted(), say=lambda m: None, home=home, platform="darwin", git_roots=[home / "code"], notes_dirs=[notes],
                      interactive=False)
    assert third.added == 0 and len(third.config.sources) == 6          # nothing offered, nothing asked, nothing doubled


def test_the_saved_file_holds_paths_and_choices_and_never_data(tmp_path, home, notes):
    s, _ = setup_all(tmp_path, home, notes)
    raw = json.loads(s.sources_path.read_text())
    assert set(raw) == {"version", "me", "keep_titles", "sources"}
    for src in raw["sources"]:
        assert set(src) <= {"kind", "path", "label", "mine_only", "keep_titles"}
        assert Path(src["path"]).is_absolute() and Path(src["path"]).exists()
    assert stat.S_IMODE(s.sources_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(s.inbox_dir.stat().st_mode) == 0o700
    chrome = next(x for x in raw["sources"] if x["kind"] == "chrome")
    assert chrome["keep_titles"] is False                               # page titles are never kept unless the file says so
    assert next(x for x in raw["sources"] if x["kind"] == "git")["mine_only"] is True


def test_mail_is_skipped_when_no_address_is_known(tmp_path, home, monkeypatch):
    monkeypatch.setattr(C, "git_user_email", lambda: None)
    s, said = settings_in(tmp_path), []
    result = run_setup(s, ask=lambda q, d: d, say=said.append, home=home, platform="darwin", keep_titles=True, interactive=False)
    assert not any(x["kind"] == "mbox" for x in result.config.sources) and any("cannot be told apart" in m for m in said)
    assert any(x["kind"] == "ics" for x in result.config.sources)


def test_the_address_git_uses_is_the_default_answer(tmp_path, home, monkeypatch):
    monkeypatch.setattr(C, "git_user_email", lambda: "guess@example.org")
    s, asked = settings_in(tmp_path), []

    def ask(q, d):
        asked.append((q, d))
        return d
    result = run_setup(s, ask=ask, say=lambda m: None, home=home, platform="darwin", keep_titles=True, interactive=False)
    assert result.config.me == ["guess@example.org"] and "[guess@example.org]" in asked[0][0] and asked[0][1] == "guess@example.org"


def test_titles_question_is_asked_once_and_no_titles_overrides(tmp_path, home):
    s = settings_in(tmp_path)
    ask = scripted(ME, "n", "n", "n", "n")             # address, titles: no, then chrome / calendar / mail: none
    asked = []
    first = run_setup(s, ask=lambda q, d: (asked.append(q), ask(q, d))[1], say=lambda m: None, home=home, platform="darwin", interactive=False)
    assert first.config.keep_titles is False and any("Keep the titles" in q for q in asked)
    asked.clear()
    again = run_setup(s, ask=lambda q, d: (asked.append(q), d)[1], say=lambda m: None, home=home, platform="darwin", interactive=False)
    assert not any("Keep the titles" in q or "Your email" in q for q in asked) and again.config.keep_titles is False
    forced = run_setup(s, ask=lambda q, d: "n", say=lambda m: None, home=home, platform="darwin", keep_titles=True, interactive=False)
    assert forced.config.keep_titles is True


def test_a_missing_notes_folder_is_an_error_not_a_silent_skip(tmp_path, home):
    with pytest.raises(ConnectError, match="no such notes folder"):
        run_setup(settings_in(tmp_path), ask=lambda q, d: "n", say=lambda m: None, home=home, platform="darwin", me=[ME],
                  notes_dirs=[tmp_path / "nope"], keep_titles=True, interactive=False)


def test_interactive_setup_asks_for_folders_until_enter_and_rejects_non_folders(tmp_path, home, notes):
    s, said = settings_in(tmp_path), []
    ask = scripted(ME, "y",                        # address, titles
                   "y",                            # chrome
                   str(tmp_path / "nowhere"),      # not a folder: said so, asked again
                   str(home / "code"), "y", "y",   # a folder, its repositories, only my commits
                   "",                             # done with git folders
                   "y", "y",                       # calendar, mail
                   str(tmp_path / "missing-notes"), str(notes), "")
    result = run_setup(s, ask=ask, say=said.append, home=home, platform="darwin", interactive=True)
    assert ask.left == []
    assert sorted(x["kind"] for x in result.config.sources) == ["chrome", "git", "ics", "mbox", "notes"]
    assert any("is not a folder" in m for m in said) and sum("is not a folder" in m for m in said) == 2
    assert any("Folders that often hold code" in m and str(home / "code") in m for m in said)
    assert next(x for x in result.config.sources if x["kind"] == "git")["mine_only"] is True


def test_paths_are_saved_in_their_real_form_so_a_second_name_for_a_folder_is_not_a_second_source(tmp_path, home, notes):
    link = tmp_path / "link-to-notes"
    link.symlink_to(notes)
    s, first = setup_all(tmp_path, home, notes, notes_dirs=[link])
    saved = [x for x in first.config.sources if x["kind"] == "notes"]
    assert [x["path"] for x in saved] == [str(notes.resolve())] and saved[0]["label"] == "link-to-notes"
    again = run_setup(s, ask=scripted(), say=lambda m: None, home=home, platform="darwin", git_roots=[home / "code"], notes_dirs=[notes],
                      interactive=False)
    assert again.added == 0


def test_without_an_address_nothing_asks_about_only_my_commits(tmp_path, home, monkeypatch):
    monkeypatch.setattr(C, "git_user_email", lambda: None)
    s, said = settings_in(tmp_path), []
    ask = scripted("", "y", "n", str(home / "code"), "y", "", "n", "")        # no address, titles, chrome none, folder, repos, (no mine question), done, calendar none, notes done
    result = run_setup(s, ask=ask, say=said.append, home=home, platform="darwin", interactive=True)
    assert result.config.me == [] and not any("only commits by" in q for q in ask.asked)
    assert next(x for x in result.config.sources if x["kind"] == "git")["mine_only"] is False


def test_a_folder_that_does_not_exist_is_not_searched(tmp_path, home):
    s, said = settings_in(tmp_path), []
    ask = scripted("y", "n", str(tmp_path / "nowhere"), "", "n", "n", "")
    run_setup(s, ask=ask, say=said.append, home=home, platform="darwin", me=[ME], keep_titles=True, interactive=True)
    assert any("is not a folder" in m for m in said) and not any("found 0 repositories" in m for m in said)


def test_not_counting_only_my_commits_is_remembered(tmp_path, home):
    s = settings_in(tmp_path)
    ask = scripted(ME, "y", "n", str(home / "code"), "y", "n", "", "n", "n", "")
    result = run_setup(s, ask=ask, say=lambda m: None, home=home, platform="darwin", interactive=True)
    assert next(x for x in result.config.sources if x["kind"] == "git")["mine_only"] is False


# ------------------------------------------------------------------------------------------------ refresh
def rows(db_path):
    c = sqlite3.connect(db_path)
    try:
        return c.execute("SELECT kind, COUNT(*), SUM(title IS NOT NULL) FROM events GROUP BY kind ORDER BY kind").fetchall()
    finally:
        c.close()


def test_refresh_reads_everything_connected_once(tmp_path, home, notes):
    s, setup = setup_all(tmp_path, home, notes)
    lines = []
    with connect(s.db_path) as conn:
        result = refresh(conn, setup.config, s.inbox_dir, "Europe/Berlin", say=lines.append)
        again = refresh(conn, setup.config, s.inbox_dir, "Europe/Berlin", say=lines.append)
    assert len(result.reports) == 5 and result.failures == [] and result.inserted > 3000
    assert again.inserted == 0 and again.updated == 0 and len(again.reports) == 5
    kinds = {k for k, *_ in rows(s.db_path)}
    assert {"visit", "commit", "meeting", "note", "email_sent", "email_received"} <= kinds


def test_refresh_gives_the_same_data_as_importing_by_hand(tmp_path, home, notes, synth):
    out, _ = synth
    s, setup = setup_all(tmp_path, home, notes)
    with connect(s.db_path) as conn:
        refresh(conn, setup.config, s.inbox_dir, "Europe/Berlin", say=lambda m: None)
    by_hand = tmp_path / "hand.db"
    base = ["--db", str(by_hand), "--tz", "Europe/Berlin", "import"]
    assert main(base + ["chrome", str(out / "chrome" / "History")]) == 0
    assert main(base + ["git", str(out / "repo"), "--author", ME]) == 0
    assert main(base + ["ics", str(out / "calendar.ics")]) == 0
    assert main(base + ["notes", str(out / "notes")]) == 0
    assert main(base + ["mbox", str(out / "mail.mbox"), "--me", ME]) == 0
    assert rows(s.db_path) == rows(by_hand)


def test_a_source_imported_by_hand_is_not_doubled_by_refresh(tmp_path, home, notes):
    s, setup = setup_all(tmp_path, home, notes)
    assert main(["--db", str(s.db_path), "--tz", "Europe/Berlin", "import", "ics", str(home / "Downloads" / "calendar.ics")]) == 0
    with connect(s.db_path) as conn:
        before = conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'meeting'").fetchone()[0]
        refresh(conn, setup.config, s.inbox_dir, "Europe/Berlin", only="ics", say=lambda m: None)
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'meeting'").fetchone()[0] == before
        assert conn.execute("SELECT COUNT(*) FROM sources WHERE kind = 'ics'").fetchone()[0] == 1


def test_choices_are_honoured_page_titles_dropped_commits_filtered_titles_optional(tmp_path, home, notes):
    s, setup = setup_all(tmp_path, home, notes)
    with connect(s.db_path) as conn:
        refresh(conn, setup.config, s.inbox_dir, "Europe/Berlin", say=lambda m: None)
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'visit' AND title IS NOT NULL").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'meeting' AND title IS NOT NULL").fetchone()[0] > 0
        assert '"author_filter": true' in conn.execute("SELECT options FROM sources WHERE kind = 'git'").fetchone()[0]
    s2, setup2 = setup_all(tmp_path / "two", home, notes, keep_titles=False)
    with connect(s2.db_path) as conn:
        refresh(conn, setup2.config, s2.inbox_dir, "Europe/Berlin", say=lambda m: None)
        assert conn.execute("SELECT COUNT(*) FROM events WHERE title IS NOT NULL").fetchone()[0] == 0


def test_only_my_commits_is_a_real_filter(tmp_path, home, notes):
    everyone, mine = Config(me=[ME], sources=[{"kind": "git", "path": str(home / "code" / "maya-repo"), "label": "r"}]), \
        Config(me=[ME], sources=[{"kind": "git", "path": str(home / "code" / "maya-repo"), "label": "r", "mine_only": True}])
    counts = []
    for i, cfg in enumerate((everyone, mine)):
        with connect(tmp_path / f"g{i}.db") as conn:
            counts.append(refresh(conn, cfg, tmp_path / "no-inbox", "Europe/Berlin", say=lambda m: None).inserted)
    assert counts[1] < counts[0]                                        # the synthetic repo has a few commits by someone else


def test_the_inbox_is_read_without_setup(tmp_path, home, notes, synth):
    out, _ = synth
    s = settings_in(tmp_path)
    s.inbox_dir.mkdir(parents=True)
    shutil.copy(out / "calendar.ics", s.inbox_dir / "cal.ICS")
    shutil.copy(out / "mail.mbox", s.inbox_dir / "mail.mbox")
    shutil.copytree(out / "notes", s.inbox_dir / "notes")
    (s.inbox_dir / "readme.txt").write_text("ignored")
    (s.inbox_dir / "other").mkdir()
    lines = []
    with connect(s.db_path) as conn:
        result = refresh(conn, Config(me=[ME]), s.inbox_dir, "Europe/Berlin", say=lines.append)
        assert sorted(r.kind for r in result.reports) == ["ics", "mbox", "notes"] and result.failures == []
        assert {r.label for r in result.reports} == {"cal.ICS", "mail.mbox", "inbox notes"}
        again = refresh(conn, Config(me=[ME]), s.inbox_dir, "Europe/Berlin", say=lines.append)
    assert again.inserted == 0


def test_inbox_files_follow_the_titles_choice(tmp_path, synth):
    out, _ = synth
    s = settings_in(tmp_path)
    s.inbox_dir.mkdir(parents=True)
    shutil.copy(out / "calendar.ics", s.inbox_dir / "cal.ics")
    shutil.copy(out / "mail.mbox", s.inbox_dir / "mail.mbox")
    shutil.copytree(out / "notes", s.inbox_dir / "notes")
    with connect(s.db_path) as conn:
        refresh(conn, Config(me=[ME], keep_titles=False), s.inbox_dir, "Europe/Berlin", say=lambda m: None)
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] > 500
        assert conn.execute("SELECT COUNT(*) FROM events WHERE title IS NOT NULL").fetchone()[0] == 0
    with connect(tmp_path / "kept.db") as conn:
        refresh(conn, Config(me=[ME], keep_titles=True), s.inbox_dir, "Europe/Berlin", say=lambda m: None)
        for kind in ("meeting", "note", "email_sent"):
            assert conn.execute("SELECT COUNT(*) FROM events WHERE kind = ? AND title IS NOT NULL", (kind,)).fetchone()[0] > 0


def test_inbox_mail_without_an_address_fails_alone(tmp_path, synth):
    out, _ = synth
    s = settings_in(tmp_path)
    s.inbox_dir.mkdir(parents=True)
    shutil.copy(out / "calendar.ics", s.inbox_dir / "cal.ics")
    shutil.copy(out / "mail.mbox", s.inbox_dir / "mail.mbox")
    complaints = []
    with connect(s.db_path) as conn:
        result = refresh(conn, Config(), s.inbox_dir, "Europe/Berlin", say=lambda m: None, complain=complaints.append)
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind LIKE 'email%'").fetchone()[0] == 0
    assert [r.kind for r in result.reports] == ["ics"] and [f[0] for f in result.failures] == ["mail.mbox"]
    assert complaints and "run setup --me ADDRESS" in complaints[0] and complaints[0].startswith("error: mail.mbox:")


def test_a_source_in_both_the_list_and_the_inbox_is_read_once(tmp_path, synth):
    out, _ = synth
    s = settings_in(tmp_path)
    s.inbox_dir.mkdir(parents=True)
    shutil.copy(out / "calendar.ics", s.inbox_dir / "cal.ics")
    cfg = Config(sources=[{"kind": "ics", "path": str(s.inbox_dir / "cal.ics"), "label": "mine"}])
    with connect(s.db_path) as conn:
        result = refresh(conn, cfg, s.inbox_dir, "Europe/Berlin", say=lambda m: None)
    assert [r.label for r in result.reports] == ["mine"]


def test_one_broken_source_does_not_stop_the_others_and_is_reported(tmp_path, home, notes):
    s, setup = setup_all(tmp_path, home, notes)
    (home / "Downloads" / "calendar.ics").unlink()
    cfg = Config(me=[ME], sources=setup.config.sources + [{"kind": "git", "path": str(tmp_path / "gone"), "label": "gone"}])
    said, complaints = [], []
    with connect(s.db_path) as conn:
        result = refresh(conn, cfg, s.inbox_dir, "Europe/Berlin", say=said.append, complain=complaints.append)
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'commit'").fetchone()[0] > 0
    failed = {label for label, _ in result.failures}
    assert {"calendar.ics", "gone"} <= failed and "Chrome (Default)" not in failed
    assert any(r.kind == "chrome" for r in result.reports) and any(r.kind == "notes" for r in result.reports)
    assert all(c.startswith("error: ") for c in complaints) and len(complaints) == len(result.failures)


def test_refresh_says_what_it_skipped_and_what_changed(tmp_path, synth):
    out, _ = synth
    s = settings_in(tmp_path)
    (s.inbox_dir / "notes").mkdir(parents=True)
    shutil.copy(out / "calendar.ics", s.inbox_dir / "cal.ics")
    note = s.inbox_dir / "notes" / "idea.md"
    note.write_text("# First title\n\nsome words here\n")
    lines = []
    with connect(s.db_path) as conn:
        first = refresh(conn, Config(), s.inbox_dir, "Europe/Berlin", say=lines.append)
        assert first.updated == 0 and any(l.startswith("  skipped ") and "excluded repeat" in l for l in lines)
        note.write_text("# Second title\n\nsome words here\n")
        second = refresh(conn, Config(), s.inbox_dir, "Europe/Berlin", say=lines.append)
    assert second.updated == 1 and second.inserted == 0


def test_only_limits_refresh_to_one_kind(tmp_path, home, notes):
    s, setup = setup_all(tmp_path, home, notes)
    with connect(s.db_path) as conn:
        result = refresh(conn, setup.config, s.inbox_dir, "Europe/Berlin", only="git", say=lambda m: None)
        assert [r.kind for r in result.reports] == ["git"]
        assert {r[0] for r in conn.execute("SELECT kind FROM sources")} == {"git"}


def test_refresh_never_changes_the_files_it_reads(tmp_path, home, notes):
    s, setup = setup_all(tmp_path, home, notes)

    def snapshot():
        out = {}
        for base in (home / "Library", home / "Downloads", home / "code", notes):
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    out[str(p)] = (p.stat().st_size, p.read_bytes())
        return out
    before = snapshot()
    with connect(s.db_path) as conn:
        refresh(conn, setup.config, s.inbox_dir, "Europe/Berlin", say=lambda m: None)
    assert snapshot() == before


# ------------------------------------------------------------------------------------------------ the commands
@pytest.fixture
def env(tmp_path, home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PA_DATA_DIR", str(tmp_path / "data"))
    for k in ("PA_DB_PATH", "PA_SOURCES", "PA_INBOX"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(C, "git_user_email", lambda: None)
    return tmp_path / "data"


def pa(*args):
    return main(["--tz", "Europe/Berlin", *args])


def test_settings_say_where_the_choices_and_the_inbox_live(tmp_path, monkeypatch):
    monkeypatch.setenv("PA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.delenv("PA_SOURCES", raising=False)
    monkeypatch.delenv("PA_INBOX", raising=False)
    s = get_settings()
    assert s.sources_path == tmp_path / "d" / "sources.json" and s.inbox_dir == tmp_path / "d" / "inbox"
    monkeypatch.setenv("PA_SOURCES", str(tmp_path / "s.json"))
    monkeypatch.setenv("PA_INBOX", str(tmp_path / "in"))
    s = get_settings()
    assert s.sources_path == tmp_path / "s.json" and s.inbox_dir == tmp_path / "in"


def test_setup_yes_connects_what_is_found_and_reads_it(env, home, notes, capsys):
    assert pa("setup", "--yes", "--me", ME, "--git-root", str(home / "code"), "--notes", str(notes)) == 0
    out = capsys.readouterr().out
    assert "Saved 5 connected source(s)" in out and "read 5 source(s)" in out and "new events" in out
    assert (env / "analytics.db").exists() and (env / "sources.json").exists()
    assert pa("sources") == 0
    listing = capsys.readouterr().out
    assert all(k in listing for k in ("chrome", "git", "ics", "notes", "mbox"))


def test_setup_yes_asks_about_nothing_and_no_titles_is_kept(env, home, notes, capsys):
    assert (home / "code").is_dir()
    assert pa("setup", "--yes", "--no-titles", "--me", ME) == 0
    out = capsys.readouterr().out
    assert "Folders that often hold code" not in out and "Folder to search" not in out                     # no questions at all, so no suggestions for an answer
    assert load_config(env / "sources.json").keep_titles is False
    with connect(env / "analytics.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind IN ('meeting', 'email_sent')").fetchone()[0] > 0
        assert conn.execute("SELECT COUNT(*) FROM events WHERE title IS NOT NULL").fetchone()[0] == 0


def test_import_by_hand_honours_no_titles(tmp_path, synth, capsys):
    out, _ = synth
    db = tmp_path / "h.db"
    base = ["--db", str(db), "--tz", "Europe/Berlin", "import"]
    assert main(base + ["ics", str(out / "calendar.ics"), "--no-titles"]) == 0
    assert main(base + ["notes", str(out / "notes"), "--no-titles"]) == 0
    with connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] > 100
        assert conn.execute("SELECT COUNT(*) FROM events WHERE title IS NOT NULL").fetchone()[0] == 0
    other = tmp_path / "k.db"
    assert main(["--db", str(other), "--tz", "Europe/Berlin", "import", "ics", str(out / "calendar.ics")]) == 0
    with connect(other) as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE title IS NOT NULL").fetchone()[0] > 0


def test_setup_no_read_saves_choices_and_reads_nothing(env, home, notes, capsys):
    assert pa("setup", "--yes", "--no-read", "--me", ME, "--git-root", str(home / "code")) == 0
    assert (env / "sources.json").exists() and not (env / "analytics.db").exists()
    assert "new events" not in capsys.readouterr().out


def test_refresh_before_setup_says_what_to_do(env, capsys):
    assert pa("refresh") == 1
    assert "run 'setup' first" in capsys.readouterr().err


def test_refresh_command_adds_only_what_is_new(env, home, notes, capsys):
    pa("setup", "--yes", "--me", ME, "--git-root", str(home / "code"), "--notes", str(notes))
    capsys.readouterr()
    assert pa("refresh") == 0
    assert "0 new events, 0 changed" in capsys.readouterr().out
    (env / "inbox").mkdir(exist_ok=True)
    shutil.copy(home / "Downloads" / "calendar.ics", env / "inbox" / "again.ics")
    assert pa("refresh", "--only", "ics") == 0
    only = capsys.readouterr().out
    assert "again.ics (ics)" in only and "(chrome)" not in only and "(git)" not in only and "read 2 source(s)" in only


def test_refresh_command_fails_loudly_but_still_reads_the_rest(env, home, notes, capsys):
    pa("setup", "--yes", "--me", ME, "--git-root", str(home / "code"), "--notes", str(notes), "--no-read")
    (home / "Downloads" / "calendar.ics").unlink()
    capsys.readouterr()
    assert pa("refresh") == 1
    cap = capsys.readouterr()
    assert "error: calendar.ics: no such file" in cap.err
    assert "read 4 source(s)" in cap.out and "1 could not be read" in cap.out


def test_refresh_with_nothing_connected_and_an_empty_inbox_says_so(env, capsys):
    save_config(env / "sources.json", Config())
    assert pa("refresh") == 0
    assert "nothing to read" in capsys.readouterr().out


def test_a_broken_sources_file_is_an_error_not_a_crash(env, capsys):
    env.mkdir()
    (env / "sources.json").write_text("{oops")
    assert pa("refresh") == 1
    assert "cannot read" in capsys.readouterr().err
    assert pa("setup", "--yes") == 1


def test_setup_without_a_terminal_explains_itself(env, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda q="": (_ for _ in ()).throw(EOFError()))
    assert pa("setup") == 1
    assert "needs a terminal" in capsys.readouterr().err


def test_setup_show_and_remove(env, home, notes, capsys):
    pa("setup", "--yes", "--no-read", "--me", ME, "--git-root", str(home / "code"), "--notes", str(notes))
    capsys.readouterr()
    assert pa("setup", "--show") == 0
    shown = capsys.readouterr().out
    assert "1. chrome" in shown and "(only my commits)" in shown and "inbox folder:" in shown
    assert pa("setup", "--remove", "2") == 0
    out = capsys.readouterr().out
    assert "disconnected git maya-repo" in out and "forget N --yes" in out
    assert [x["kind"] for x in load_config(env / "sources.json").sources] == ["chrome", "ics", "mbox", "notes"]
    for bad in ("9", "0", "-1"):
        assert pa("setup", "--remove", bad) == 1
        assert f"no connected source number {bad}" in capsys.readouterr().err
    assert [x["kind"] for x in load_config(env / "sources.json").sources] == ["chrome", "ics", "mbox", "notes"]     # none of them removed anything
    (env / "sources.json").unlink()
    assert pa("setup", "--show") == 1


def test_interactive_setup_through_the_terminal(env, home, notes, monkeypatch, capsys):
    answers = iter([ME, "y", "y", str(home / "code"), "y", "y", "", "y", "y", str(notes), "", "y"])
    monkeypatch.setattr("builtins.input", lambda q="": next(answers))
    assert pa("setup") == 0
    assert "read 5 source(s)" in capsys.readouterr().out
    assert list(answers) == []


def test_declining_to_read_now_leaves_the_database_alone(env, home, notes, monkeypatch, capsys):
    answers = iter([ME, "y", "n", "", "n", "n", "", "n"])
    monkeypatch.setattr("builtins.input", lambda q="": next(answers))
    assert pa("setup") == 0
    assert "Run 'refresh' whenever you want" in capsys.readouterr().out
    assert not (env / "analytics.db").exists()


def test_pressing_enter_in_the_terminal_takes_the_default(env, home, monkeypatch, capsys):
    monkeypatch.setattr(C, "git_user_email", lambda: "guess@example.org")
    monkeypatch.setattr("builtins.input", lambda q="": "")           # Enter for everything
    assert pa("setup", "--no-read") == 0
    cfg = load_config(env / "sources.json")
    assert cfg.me == ["guess@example.org"] and cfg.keep_titles is True and sorted(x["kind"] for x in cfg.sources) == ["chrome", "ics", "mbox"]


def test_refresh_works_on_an_encrypted_database(env, home, notes, monkeypatch, capsys):
    pa("setup", "--yes", "--me", ME, "--git-root", str(home / "code"))
    monkeypatch.setenv("PA_PASS", "correct horse")
    assert pa("--passphrase-env", "PA_PASS", "encrypt") == 0
    capsys.readouterr()
    assert pa("refresh") == 1 and "encrypted" in capsys.readouterr().err
    assert pa("--passphrase-env", "PA_PASS", "refresh") == 0
    assert "0 new events, 0 changed" in capsys.readouterr().out
