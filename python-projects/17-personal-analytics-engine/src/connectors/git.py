"""Git history of one repository: one event per commit (when, how many lines, which repository).

Time is the author time, which a rebase does not change. Commit subjects are kept by default (they are your
own work, not other people's data) and can be switched off.
"""
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Iterator

from src.connectors.base import Connector, ConnectorError, Event

SEP = "\x1f"
MARK = "@@COMMIT@@"


class GitHistory(Connector):
    kind = "git"

    def __init__(self, repo, *, author: str | None = None, keep_subjects: bool = True):
        self.repo = Path(repo).expanduser()
        super().__init__(str(self.repo.resolve()))
        self.author = author
        self.keep_subjects = keep_subjects

    def options(self) -> dict:
        return {"author_filter": bool(self.author), "keep_subjects": self.keep_subjects}   # the address itself is not stored

    def _run_log(self) -> str:
        if not self.repo.is_dir():
            raise ConnectorError(f"no such folder: {self.repo}")
        cmd = ["git", "-C", str(self.repo), "-c", "core.quotepath=off", "log", "--all", "--no-color",
               f"--format={MARK}{SEP}%H{SEP}%aI{SEP}%P{SEP}%s", "--numstat"]
        if self.author:
            cmd.append(f"--author={self.author}")
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=300)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ConnectorError(f"could not run git ({e})") from e
        if done.returncode != 0:
            raise ConnectorError(f"git failed: {done.stderr.strip() or 'not a git repository'}")
        return done.stdout

    def read(self) -> Iterator[Event]:
        repo_name = self.repo.resolve().name
        current = None   # [sha, iso, parents, subject, added, deleted, files]
        for line in self._run_log().splitlines():
            if line.startswith(MARK + SEP):
                if current:
                    yield self._event(current, repo_name)
                fields = line.split(SEP, 4)
                if len(fields) < 5:
                    self.skip("unreadable commit header")
                    current = None
                    continue
                current = [fields[1], fields[2], fields[3], fields[4], 0, 0, 0]
            elif current and line.strip():
                parts = line.split("\t")
                if len(parts) >= 3:
                    current[6] += 1
                    if parts[0].isdigit():     # binary files show "-": no line count to add
                        current[4] += int(parts[0])
                    if parts[1].isdigit():
                        current[5] += int(parts[1])
        if current:
            yield self._event(current, repo_name)

    def _event(self, c, repo_name: str) -> Event:
        sha, iso, parents, subject, added, deleted, files = c
        dt = datetime.fromisoformat(iso)
        off = dt.utcoffset()
        return Event(
            kind="commit", ext_id=sha, start_ts=int(dt.timestamp()),
            tz_offset_min=int(off.total_seconds() // 60) if off else 0,
            title=subject if self.keep_subjects else None, category=repo_name, value=float(added + deleted),
            meta={"added": added, "deleted": deleted, "files": files, "merge": len(parents.split()) > 1},
        )


def git_user_email() -> str | None:
    """The address git itself commits under on this computer (`git config user.email`), or None. Read only; nothing is sent."""
    try:
        done = subprocess.run(["git", "config", "--get", "user.email"], capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = done.stdout.strip()
    return value if done.returncode == 0 and value else None
