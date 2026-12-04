"""Which kind of activity an event is: work, comms, leisure, meeting or other.

The kind is decided from what the connectors kept: a visit by its domain, a note by its top-level folder, and so on. Nothing
here reads a title. The default domain lists are short and plain on purpose; they are a starting point, and `classes.json`
(see `Classes.from_file`) adds to or changes them. A domain that matches nothing is `other`, never guessed.

Matching is by domain suffix and the most specific entry wins: `docs.python.org` beats `python.org`, so a list entry for
`python.org` does not change what the default says about `docs.python.org`; list that exact name to change it.
"""
import json
import re
from pathlib import Path

CLASSES = ("work", "comms", "leisure", "other", "meeting")
RULE_CLASSES = ("work", "comms", "leisure", "other")      # what a rules file may assign a domain to
MAX_RULES_BYTES = 1_000_000

DEFAULT_DOMAINS: dict[str, tuple[str, ...]] = {
    "work": ("github.com", "gitlab.com", "bitbucket.org", "stackoverflow.com", "stackexchange.com", "docs.python.org",
             "developer.mozilla.org", "readthedocs.io", "pypi.org", "npmjs.com", "arxiv.org", "docs.github.com",
             "docs.google.com", "notion.so", "figma.com", "jira.com", "atlassian.net", "linear.app"),
    "comms": ("mail.google.com", "outlook.live.com", "outlook.office.com", "outlook.office365.com", "slack.com",
              "teams.microsoft.com", "zoom.us", "meet.google.com", "discord.com", "calendar.google.com"),
    "leisure": ("youtube.com", "reddit.com", "netflix.com", "twitch.tv", "twitter.com", "x.com", "facebook.com",
                "instagram.com", "tiktok.com", "primevideo.com", "spotify.com", "9gag.com"),
}
DEFAULT_PERSONAL_FOLDERS = ("journal", "diary", "personal")   # notes in these top-level folders are not work

_DOMAIN = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")


class ClassRulesError(ValueError):
    """The rules file is not usable."""


def normalise_host(host: str | None) -> str:
    host = (host or "").strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


class Classes:
    def __init__(self, user: dict[str, list[str]] | None = None, personal_folders: tuple[str, ...] | None = None):
        self._rules: dict[str, str] = {}
        for cls, domains in DEFAULT_DOMAINS.items():
            for d in domains:
                self._rules[d] = cls
        for cls, domains in (user or {}).items():
            for d in domains:
                self._rules[d] = cls            # the user's word beats a default on the same name
        self.personal_folders = frozenset(f.lower() for f in (personal_folders if personal_folders is not None else DEFAULT_PERSONAL_FOLDERS))
        self._cache: dict[str, str] = {}

    @classmethod
    def from_file(cls, path) -> "Classes":
        p = Path(path).expanduser()
        try:
            if p.stat().st_size > MAX_RULES_BYTES:
                raise ClassRulesError(f"{p} is larger than {MAX_RULES_BYTES} bytes")
            data = json.loads(p.read_text(encoding="utf-8"))
        except OSError as e:
            raise ClassRulesError(f"cannot read {p}: {e.strerror or e}") from e
        except ValueError as e:
            raise ClassRulesError(f"{p} is not valid JSON ({e})") from e
        return cls.from_dict(data, source=str(p))

    @classmethod
    def from_dict(cls, data, source: str = "rules") -> "Classes":
        if not isinstance(data, dict):
            raise ClassRulesError(f"{source}: expected a JSON object like {{\"work\": [\"example.com\"]}}")
        allowed = set(RULE_CLASSES) | {"personal_note_folders"}
        unknown = set(data) - allowed
        if unknown:
            raise ClassRulesError(f"{source}: unknown key(s) {sorted(unknown)}; allowed: {sorted(allowed)}")
        user: dict[str, list[str]] = {}
        seen: dict[str, str] = {}
        for name in RULE_CLASSES:
            entries = data.get(name, [])
            if not isinstance(entries, list) or not all(isinstance(x, str) for x in entries):
                raise ClassRulesError(f"{source}: '{name}' must be a list of domain names")
            clean = []
            for raw in entries:
                domain = normalise_host(raw)
                if not _DOMAIN.match(domain) or ".." in domain or "." not in domain:
                    raise ClassRulesError(f"{source}: {raw!r} is not a plain domain name (write example.com, not a full address)")
                if domain in seen and seen[domain] != name:
                    raise ClassRulesError(f"{source}: {domain} is listed under both '{seen[domain]}' and '{name}'")
                seen[domain] = name
                clean.append(domain)
            user[name] = clean
        folders = data.get("personal_note_folders")
        if folders is not None:
            if not isinstance(folders, list) or not all(isinstance(x, str) and x for x in folders):
                raise ClassRulesError(f"{source}: 'personal_note_folders' must be a list of folder names")
            folders = tuple(folders)
        return cls(user, folders)

    def of_domain(self, host: str | None) -> str:
        host = normalise_host(host)
        if not host:
            return "other"
        hit = self._cache.get(host)
        if hit is not None:
            return hit
        labels = host.split(".")
        result = "other"
        for i in range(len(labels)):                 # longest suffix first, so the most specific entry wins
            found = self._rules.get(".".join(labels[i:]))
            if found:
                result = found
                break
        self._cache[host] = result
        return result

    def of_event(self, kind: str, category: str | None) -> str:
        if kind == "meeting":
            return "meeting"
        if kind == "commit":
            return "work"
        if kind == "email_sent":
            return "comms"
        if kind == "note":
            return "other" if (category or "").lower() in self.personal_folders else "work"
        if kind == "visit":
            return self.of_domain(category)
        raise ValueError(f"no activity class for event kind {kind!r}")
