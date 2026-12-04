"""Which kind of activity an event is, and the rules file that changes it."""
import json

import pytest

from src.model.classes import DEFAULT_DOMAINS, ClassRulesError, Classes, normalise_host


@pytest.mark.parametrize("host,cls", [
    ("github.com", "work"), ("www.github.com", "work"), ("GIST.GitHub.com", "work"), ("github.com.", "work"),
    ("m.youtube.com", "leisure"), ("mail.google.com", "comms"), ("docs.google.com", "work"),
    ("google.com", "other"), ("notgithub.com", "other"), ("github.com.evil.example", "other"), ("", "other"), (None, "other"),
])
def test_domains(host, cls):
    assert Classes().of_domain(host) == cls


def test_the_most_specific_entry_wins():
    c = Classes({"leisure": ["python.org"]})
    assert c.of_domain("docs.python.org") == "work"         # the default names this exact host
    assert c.of_domain("python.org") == "leisure" and c.of_domain("wiki.python.org") == "leisure"


def test_the_users_entry_beats_a_default_on_the_same_name():
    assert Classes({"leisure": ["github.com"]}).of_domain("github.com") == "leisure"
    assert Classes({"other": ["youtube.com"]}).of_domain("youtube.com") == "other"


def test_event_kinds():
    c = Classes()
    assert c.of_event("commit", "repo") == "work"
    assert c.of_event("email_sent", "x.org") == "comms"
    assert c.of_event("meeting", "Work") == "meeting"
    assert c.of_event("note", "Journal") == "other" and c.of_event("note", "projects") == "work" and c.of_event("note", None) == "work"
    assert Classes(personal_folders=("private",)).of_event("note", "journal") == "work"
    with pytest.raises(ValueError):
        c.of_event("email_received", "x.org")


def test_the_defaults_name_each_domain_once():
    seen = [d for domains in DEFAULT_DOMAINS.values() for d in domains]
    assert len(seen) == len(set(seen)) and all(d == normalise_host(d) for d in seen)


def test_a_rules_file(tmp_path):
    f = tmp_path / "classes.json"
    f.write_text(json.dumps({"work": ["WWW.Intranet.Example.com"], "leisure": ["news.example.net"], "personal_note_folders": ["life"]}))
    c = Classes.from_file(f)
    assert c.of_domain("intranet.example.com") == "work" and c.of_domain("news.example.net") == "leisure"
    assert c.of_event("note", "life") == "other" and c.of_event("note", "journal") == "work"


@pytest.mark.parametrize("data,message", [
    ([], "JSON object"), ({"fun": ["a.com"]}, "unknown key"), ({"work": "a.com"}, "list of domain"),
    ({"work": [3]}, "list of domain"), ({"work": ["https://a.com/x?q=1"]}, "plain domain"), ({"work": ["localhost"]}, "plain domain"),
    ({"work": ["a..com"]}, "plain domain"), ({"work": ["a.com"], "leisure": ["a.com"]}, "both"),
    ({"personal_note_folders": "journal"}, "folder names"), ({"personal_note_folders": [""]}, "folder names"),
])
def test_bad_rules_are_refused(data, message):
    with pytest.raises(ClassRulesError, match=message):
        Classes.from_dict(data)


def test_bad_rules_files_are_refused(tmp_path):
    with pytest.raises(ClassRulesError, match="cannot read"):
        Classes.from_file(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ClassRulesError, match="not valid JSON"):
        Classes.from_file(bad)
    huge = tmp_path / "huge.json"
    huge.write_text(" " * 1_000_001)
    with pytest.raises(ClassRulesError, match="larger"):
        Classes.from_file(huge)
