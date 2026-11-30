import os
import stat

import pytest

from src.connectors.base import ConnectorError
from src.connectors.notes import MarkdownNotes

STAMP = 1772366400   # 2026-03-01 12:00:00 UTC


def note(folder, rel, text, mtime=STAMP):
    p = folder / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    os.utime(p, (mtime, mtime))
    return p


def read(folder, **kw):
    c = MarkdownNotes(folder, **kw)
    return {e.ext_id: e for e in c.read()}, c


def test_one_event_per_note_at_its_last_edit(tmp_path):
    note(tmp_path, "a.md", "# Plan\n\none two three\n")
    evs, _ = read(tmp_path)
    e = evs["a.md"]
    assert (e.kind, e.start_ts, e.title, e.category) == ("note", STAMP, "Plan", "(root)")
    assert e.value == 5.0          # "# Plan" counts as two words, plus three
    assert e.meta["headings"] == 1


def test_front_matter_is_not_counted_and_never_becomes_the_title(tmp_path):
    note(tmp_path, "a.md", "---\ntitle: Hidden\ntags: [x, y]\n---\n# Real\n\nalpha beta\n")
    evs, _ = read(tmp_path)
    assert evs["a.md"].title == "Real" and evs["a.md"].value == 4.0


def test_title_falls_back_to_the_file_name(tmp_path):
    note(tmp_path, "meeting-notes.md", "just words here\n")
    evs, _ = read(tmp_path)
    assert evs["meeting-notes.md"].title == "meeting-notes"


def test_the_first_heading_is_the_title_whatever_its_level(tmp_path):
    note(tmp_path, "a.md", "intro\n\n## Second level first\n\n# Then a top one\n")
    evs, _ = read(tmp_path)
    assert evs["a.md"].title == "Second level first" and evs["a.md"].meta["headings"] == 2


def test_folder_is_the_top_level_directory_and_ids_are_relative_paths(tmp_path):
    note(tmp_path, "journal/2026/03/01.md", "x\n")
    note(tmp_path, "projects/p.md", "y\n")
    evs, _ = read(tmp_path)
    assert set(evs) == {"journal/2026/03/01.md", "projects/p.md"}
    assert evs["journal/2026/03/01.md"].category == "journal"


def test_hidden_folders_and_files_and_other_extensions_are_ignored(tmp_path):
    note(tmp_path, ".obsidian/workspace.md", "hidden\n")
    note(tmp_path, ".trash/old.md", "hidden\n")
    note(tmp_path, ".hidden.md", "hidden\n")
    note(tmp_path, "pic.png", "not text\n")
    note(tmp_path, "todo.txt", "not markdown\n")
    note(tmp_path, "ok.markdown", "fine\n")
    evs, _ = read(tmp_path)
    assert set(evs) == {"ok.markdown"}


def test_wiki_links_are_counted(tmp_path):
    note(tmp_path, "a.md", "see [[Plan]] and [[Ideas|my ideas]] and [web](http://x.org)\n")
    evs, _ = read(tmp_path)
    assert evs["a.md"].meta["links"] == 2


def test_titles_can_be_left_out(tmp_path):
    note(tmp_path, "a.md", "# Diagnosis\n\nwords\n")
    evs, _ = read(tmp_path, keep_titles=False)
    assert evs["a.md"].title is None


def test_a_note_edited_later_has_a_later_time_but_the_same_id(tmp_path):
    p = note(tmp_path, "a.md", "one\n")
    first, _ = read(tmp_path)
    os.utime(p, (STAMP + 86400, STAMP + 86400))
    second, _ = read(tmp_path)
    assert first["a.md"].ext_id == second["a.md"].ext_id and second["a.md"].start_ts == STAMP + 86400


def test_local_offset(tmp_path):
    note(tmp_path, "a.md", "x\n", mtime=1782907200)   # July
    evs, _ = read(tmp_path, tz="Europe/Berlin")
    assert evs["a.md"].tz_offset_min == 120


def test_very_large_files_are_skipped_and_counted(tmp_path):
    p = tmp_path / "big.md"
    with open(p, "wb") as f:
        f.truncate(5 * 1024 * 1024 + 1)
    evs, c = read(tmp_path)
    assert evs == {} and c.skip_reasons["larger than 5 MB"] == 1


def test_a_folder_link_pointing_outside_is_not_followed(tmp_path):
    outside = tmp_path / "outside"
    note(outside, "secret.md", "private\n")
    inside = tmp_path / "inside"
    note(inside, "mine.md", "mine\n")
    os.symlink(outside, inside / "link")
    evs, _ = read(inside)
    assert set(evs) == {"mine.md"}


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_an_unreadable_file_is_skipped_not_fatal(tmp_path):
    note(tmp_path, "ok.md", "fine\n")
    locked = note(tmp_path, "locked.md", "nope\n")
    locked.chmod(0)
    try:
        evs, c = read(tmp_path)
    finally:
        locked.chmod(stat.S_IRUSR | stat.S_IWUSR)
    assert set(evs) == {"ok.md"} and c.skipped == 1


def test_bad_bytes_do_not_stop_the_read(tmp_path):
    p = tmp_path / "a.md"
    p.write_bytes(b"# Title\n\xff\xfe broken \x00 bytes\n")
    evs, _ = read(tmp_path)
    assert "a.md" in evs


def test_missing_folder(tmp_path):
    with pytest.raises(ConnectorError, match="no such folder"):
        read(tmp_path / "nope")
