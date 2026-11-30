import pytest

from src.connectors.base import ConnectorError
from src.connectors.git import GitHistory
from tests.conftest import git


def commit(repo, path, text, subject, when, who="Alice <alice@example.org>", committer_date=None, binary=False):
    f = repo / path
    f.parent.mkdir(parents=True, exist_ok=True)
    if binary:
        f.write_bytes(bytes(range(256)) * 4)
    else:
        f.write_text(text)
    git(repo, "add", "-A")
    name, mail = who.split(" <")
    env = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": committer_date or when,
           "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": mail.rstrip(">")}
    git(repo, "commit", "-q", "-m", subject, env=env)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "myrepo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    return r


def read(repo, **kw):
    c = GitHistory(repo, **kw)
    return list(c.read()), c


def test_commit_fields(repo):
    sha = commit(repo, "a.txt", "1\n2\n3\n", "first", "2026-03-02T10:30:00+01:00")
    (ev,), _ = read(repo)
    assert ev.kind == "commit" and ev.ext_id == sha and ev.title == "first" and ev.category == "myrepo"
    assert ev.start_ts == 1772443800        # 2026-03-02 09:30:00 UTC
    assert ev.tz_offset_min == 60
    assert ev.value == 3.0 and ev.meta == {"added": 3, "deleted": 0, "files": 1, "merge": False}


def test_added_plus_deleted_lines_and_several_files(repo):
    commit(repo, "a.txt", "1\n2\n3\n4\n", "one", "2026-03-02T10:00:00+00:00")
    (repo / "b.txt").write_text("x\ny\n")
    sha = commit(repo, "a.txt", "1\n9\n9\n4\n", "two", "2026-03-02T11:00:00+00:00")   # a.txt: 2 changed lines = +2 -2; b.txt: +2
    evs, _ = read(repo)
    two = [e for e in evs if e.ext_id == sha][0]
    assert two.meta["added"] == 4 and two.meta["deleted"] == 2 and two.meta["files"] == 2 and two.value == 6.0


def test_binary_files_count_as_a_file_but_add_no_lines(repo):
    commit(repo, "img.bin", "", "bin", "2026-03-02T10:00:00+00:00", binary=True)
    (ev,), _ = read(repo)
    assert ev.meta["files"] == 1 and ev.value == 0.0


def test_time_is_the_author_time_not_the_committer_time(repo):
    commit(repo, "a.txt", "1\n", "x", "2026-03-02T10:00:00+00:00", committer_date="2026-04-01T10:00:00+00:00")
    (ev,), _ = read(repo)
    assert ev.start_ts == 1772445600          # 2026-03-02 10:00:00 UTC


def test_negative_and_half_hour_offsets(repo):
    commit(repo, "a.txt", "1\n", "x", "2026-03-02T10:00:00+05:30")
    commit(repo, "a.txt", "2\n", "y", "2026-03-03T10:00:00-08:00")
    evs, _ = read(repo)
    assert sorted(e.tz_offset_min for e in evs) == [-480, 330]


def test_author_filter(repo):
    commit(repo, "a.txt", "1\n", "mine", "2026-03-02T10:00:00+00:00", who="Alice <alice@example.org>")
    commit(repo, "a.txt", "2\n", "theirs", "2026-03-02T11:00:00+00:00", who="Bob <bob@example.org>")
    evs, _ = read(repo, author="alice@example.org")
    assert [e.title for e in evs] == ["mine"]
    assert len(read(repo)[0]) == 2


def test_subjects_can_be_left_out(repo):
    commit(repo, "a.txt", "1\n", "secret client name", "2026-03-02T10:00:00+00:00")
    (ev,), _ = read(repo, keep_subjects=False)
    assert ev.title is None


def test_merge_commits_are_flagged(repo):
    commit(repo, "a.txt", "1\n", "base", "2026-03-02T10:00:00+00:00")
    git(repo, "checkout", "-q", "-b", "side")
    commit(repo, "b.txt", "s\n", "side work", "2026-03-02T11:00:00+00:00")
    git(repo, "checkout", "-q", "main")
    commit(repo, "c.txt", "m\n", "main work", "2026-03-02T12:00:00+00:00")
    git(repo, "merge", "--no-ff", "-q", "-m", "merge side", "side", env={"GIT_AUTHOR_DATE": "2026-03-02T13:00:00+00:00", "GIT_COMMITTER_DATE": "2026-03-02T13:00:00+00:00"})
    evs, _ = read(repo)
    assert len(evs) == 4 and [e.title for e in evs if e.meta["merge"]] == ["merge side"]


def test_commits_on_every_branch_are_found_once(repo):
    commit(repo, "a.txt", "1\n", "base", "2026-03-02T10:00:00+00:00")
    git(repo, "checkout", "-q", "-b", "side")
    commit(repo, "b.txt", "s\n", "only on side", "2026-03-02T11:00:00+00:00")
    git(repo, "checkout", "-q", "main")
    assert sorted(e.title for e in read(repo)[0]) == ["base", "only on side"]


def test_subject_with_tab_and_unusual_characters(repo):
    commit(repo, "a.txt", "1\n", "fix: café \t tab | pipe", "2026-03-02T10:00:00+00:00")
    (ev,), _ = read(repo)
    assert ev.title == "fix: café \t tab | pipe"


def test_empty_repository_is_no_events_not_an_error(repo):
    assert read(repo)[0] == []


def test_not_a_repo_and_missing_folder(tmp_path):
    (tmp_path / "plain").mkdir()
    with pytest.raises(ConnectorError, match="git failed"):
        read(tmp_path / "plain")
    with pytest.raises(ConnectorError, match="no such folder"):
        read(tmp_path / "missing")


def test_author_filter_is_not_recorded_in_the_options():
    assert GitHistory(".", author="me@example.org").options() == {"author_filter": True, "keep_subjects": True}
