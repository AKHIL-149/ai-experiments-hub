import os
import sqlite3
import subprocess
from datetime import date
from pathlib import Path

import pytest

from src.core.db import connect
from src.synth.persona import CHROME_SCHEMA, generate

WEBKIT = 11644473600


@pytest.fixture
def db():
    conn = connect(":memory:")
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def synth(tmp_path_factory):
    """One synthetic person for the whole test run: (folder, truth)."""
    out = tmp_path_factory.mktemp("synth")
    truth = generate(out, seed=7, days=140, start=date(2026, 1, 5))
    return out, truth


def make_history(path: Path, rows) -> Path:
    """A Chrome History file in Chrome's real layout. rows: (url, title, unix_time, duration_seconds, transition)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(CHROME_SCHEMA)
    ids = {}
    for url, title, ts, dur, transition in rows:
        if url not in ids:
            ids[url] = conn.execute("INSERT INTO urls (url, title, visit_count, last_visit_time) VALUES (?,?,1,0)", (url, title)).lastrowid
        conn.execute("INSERT INTO visits (url, visit_time, transition, visit_duration) VALUES (?,?,?,?)",
                     (ids[url], (ts + WEBKIT) * 1_000_000, transition, dur * 1_000_000))
    conn.commit()
    conn.close()
    return path


def git(repo: Path, *args, env=None, input=None):
    full_env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", **(env or {})}
    done = subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, env=full_env, input=input)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()
