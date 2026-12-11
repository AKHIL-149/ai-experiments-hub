"""The strongest check there is: run the whole tool under macOS's own sandbox with all network access denied.
Unlike the in-program guard this also covers other programs it starts (git) and code that is not Python."""
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SANDBOX = shutil.which("sandbox-exec")
PROFILE = "(version 1)(allow default)(deny network*)"
pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not SANDBOX, reason="needs macOS sandbox-exec")

CONNECT = "import socket,sys\ntry:\n    socket.create_connection(('127.0.0.1', 9), timeout=1)\nexcept Exception as e:\n    print(type(e).__name__)\n"


def sandboxed(*cmd, env=None, check=True):
    done = subprocess.run([SANDBOX, "-p", PROFILE, *cmd], cwd=ROOT, capture_output=True, text=True, env={**os.environ, **(env or {})})
    if check and done.returncode != 0:
        pytest.fail(f"{cmd} failed under the sandbox:\n{done.stdout}\n{done.stderr}")
    return done


@pytest.fixture(scope="module")
def sandbox_works():
    done = sandboxed(sys.executable, "-c", CONNECT, check=False)
    if done.returncode != 0:
        pytest.skip(f"sandbox-exec cannot be used here: {done.stderr.strip()[:120]}")
    return done.stdout.strip()


def test_control_the_sandbox_really_denies_the_network(sandbox_works):
    """Outside, a connection to a closed local port is refused; inside, the operating system forbids the attempt itself."""
    outside = subprocess.run([sys.executable, "-c", CONNECT], capture_output=True, text=True).stdout.strip()
    assert outside == "ConnectionRefusedError" and sandbox_works == "PermissionError"


def test_the_whole_tool_works_with_the_network_denied(sandbox_works, tmp_path):
    cli = [sys.executable, "-m", "src.cli", "--db", str(tmp_path / "a.db"), "--tz", "Europe/Berlin"]
    out = tmp_path / "persona"
    sandboxed(sys.executable, "-m", "src.cli", "synth", str(out), "--days", "84")     # 12 weeks: the least a forecast is checked on
    sandboxed(*cli, "import", "chrome", str(out / "chrome" / "History"))
    sandboxed(*cli, "import", "git", str(out / "repo"), "--author", "maya@example.org")
    sandboxed(*cli, "import", "ics", str(out / "calendar.ics"))
    sandboxed(*cli, "import", "notes", str(out / "notes"))
    sandboxed(*cli, "import", "mbox", str(out / "mail.mbox"), "--me", "maya@example.org")
    listing = sandboxed(*cli, "sources").stdout
    assert all(k in listing for k in ("chrome", "git", "ics", "notes", "mbox"))
    assert "events" in sandboxed(*cli, "privacy").stdout
    assert "focus" in sandboxed(*cli, "timeuse").stdout
    assert "rules:" in sandboxed(*cli, "classes").stdout
    assert "tests corrected together" in sandboxed(*cli, "insights", "--perms", "99").stdout
    assert "Understood as: Total commits" in sandboxed(*cli, "ask", "How many commits did I make last week?").stdout
    asked = sandboxed(*cli, "ask", "How many commits did I make last week?", "--parser", "model").stdout
    assert "the model could not be used" in asked and "Understood as: Total commits" in asked    # even localhost is denied here
    reported = sandboxed(*cli, "report", "--perms", "99", "--out", str(tmp_path / "r.html"), "--json", str(tmp_path / "r.json")).stdout
    assert "wrote" in reported and (tmp_path / "r.html").stat().st_size > 1_000_000
    assert "the first 4 weeks chose a method, the last 4 judged it" in sandboxed(*cli, "forecast").stdout
    assert "comparisons, written before looking at any data" in sandboxed(*cli, "suggest", "--perms", "99").stdout
    exported = sandboxed(*cli, "export", "--out", str(tmp_path / "e.zip")).stdout
    assert "wrote" in exported and zipfile.ZipFile(tmp_path / "e.zip").testzip() is None
    sandboxed(*cli, "forget", "1", "--yes")
    env = {"PA_TEST_PASS": "correct horse battery staple"}
    sandboxed(*cli, "--passphrase-env", "PA_TEST_PASS", "encrypt", env=env)
    assert "events" in sandboxed(*cli, "--passphrase-env", "PA_TEST_PASS", "sources", env=env).stdout


def test_setup_and_refresh_work_with_the_network_denied(sandbox_works, tmp_path):
    out = tmp_path / "persona"
    sandboxed(sys.executable, "-m", "src.cli", "synth", str(out), "--days", "63")
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PA_DATA_DIR": str(tmp_path / "data")}
    cli = [sys.executable, "-m", "src.cli", "--tz", "Europe/Berlin"]
    first = sandboxed(*cli, "setup", "--yes", "--me", "maya@example.org", "--git-root", str(out), "--downloads", str(out),
                      "--notes", str(out / "notes"), env=env).stdout
    assert "Saved 4 connected source(s)" in first and "read 4 source(s)" in first       # the repository, the calendar, the mailbox, the notes
    again = sandboxed(*cli, "refresh", env=env).stdout
    assert "0 new events, 0 changed" in again
    assert "git" in sandboxed(*cli, "sources", env=env).stdout
