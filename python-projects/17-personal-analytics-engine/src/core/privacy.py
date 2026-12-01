"""The privacy tools: a guard that stops any connection to another computer, forgetting data for real, and a plain report of what is stored.

The network guard is a second line of defence inside the program. The first is that nothing in `src/` has any reason to
talk to the network, which a test checks by reading the code. The guard stops what slips past: while it is on, connecting,
sending a datagram or looking up a name for anything but this computer raises `NetworkBlocked`. Connections to this computer
(127.0.0.1, ::1, localhost, Unix sockets) are allowed, because a local model server (Ollama) lives there.

What it does not cover: code that is not Python (a program started with `subprocess` is its own process; `git log`, the only one
used, never connects anywhere), and a determined program that undoes the patch. The operating-system test in the test suite
runs the whole tool with all network denied by macOS itself, which covers the first of those.
"""
import ipaddress
import socket
import sqlite3
import threading
from contextlib import contextmanager

LOCAL_NAMES = {"localhost", "localhost.localdomain"}


class NetworkBlocked(RuntimeError):
    """Something tried to reach another computer while the guard was on."""


def _is_local(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    if host.lower() in LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


class _Guard:
    def __init__(self):
        self.depth = 0
        self.recorders: list[list[str]] = []     # one list per active block, each sees only the attempts made while it was open
        self._saved: dict = {}
        self._lock = threading.Lock()

    def _block(self, what: str):
        for rec in self.recorders:
            rec.append(what)
        raise NetworkBlocked(f"blocked: {what} (this program is not allowed to reach other computers)")

    def _check_address(self, sock, address, what):
        if getattr(sock, "family", None) == getattr(socket, "AF_UNIX", object()):
            return
        host = address[0] if isinstance(address, (tuple, list)) and address else address
        if not _is_local(host):
            self._block(f"{what} to {host!r}")

    def enter(self):
        with self._lock:
            self.depth += 1
            if self.depth > 1:
                return
            guard = self
            real = {
                "connect": socket.socket.connect, "connect_ex": socket.socket.connect_ex, "sendto": socket.socket.sendto,
                "getaddrinfo": socket.getaddrinfo, "gethostbyname": socket.gethostbyname, "gethostbyname_ex": socket.gethostbyname_ex,
            }
            own = {n: n in socket.socket.__dict__ for n in ("connect", "connect_ex", "sendto")}
            self._saved = {"real": real, "own": own}

            def connect(sock, address):
                guard._check_address(sock, address, "connect")
                return real["connect"](sock, address)

            def connect_ex(sock, address):
                guard._check_address(sock, address, "connect")
                return real["connect_ex"](sock, address)

            def sendto(sock, data, *rest):
                guard._check_address(sock, rest[-1] if rest else None, "send")
                return real["sendto"](sock, data, *rest)

            def getaddrinfo(host, *a, **k):
                if host not in (None, "") and not _is_local(host):
                    guard._block(f"name lookup of {host!r}")
                return real["getaddrinfo"](host, *a, **k)

            def gethostbyname(host):
                if not _is_local(host):
                    guard._block(f"name lookup of {host!r}")
                return real["gethostbyname"](host)

            def gethostbyname_ex(host):
                if not _is_local(host):
                    guard._block(f"name lookup of {host!r}")
                return real["gethostbyname_ex"](host)

            socket.socket.connect, socket.socket.connect_ex, socket.socket.sendto = connect, connect_ex, sendto
            socket.getaddrinfo, socket.gethostbyname, socket.gethostbyname_ex = getaddrinfo, gethostbyname, gethostbyname_ex

    def exit(self):
        with self._lock:
            self.depth -= 1
            if self.depth > 0:
                return
            real, own = self._saved["real"], self._saved["own"]
            for name in ("connect", "connect_ex", "sendto"):
                if own[name]:
                    setattr(socket.socket, name, real[name])
                else:
                    delattr(socket.socket, name)       # it was inherited: remove our override, not replace it
            socket.getaddrinfo, socket.gethostbyname, socket.gethostbyname_ex = real["getaddrinfo"], real["gethostbyname"], real["gethostbyname_ex"]


_GUARD = _Guard()


@contextmanager
def forbid_network():
    """Inside this block, anything but this computer is unreachable. Yields the list of blocked attempts."""
    attempts: list[str] = []
    _GUARD.recorders.append(attempts)
    _GUARD.enter()
    try:
        yield attempts
    finally:
        _GUARD.exit()
        _GUARD.recorders[:] = [r for r in _GUARD.recorders if r is not attempts]    # by identity: two empty lists are equal


# ---------------------------------------------------------------- forgetting

def _scrub(conn: sqlite3.Connection) -> None:
    """Make deletions final: finish the write-ahead log, then rewrite the file without the freed pages."""
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("VACUUM")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def forget_source(conn: sqlite3.Connection, source_id: int) -> int:
    """Remove one imported source and everything read from it. Returns how many events went. Unknown id: 0, nothing changes."""
    row = conn.execute("SELECT COUNT(*) FROM events WHERE source_id = ?", (source_id,)).fetchone()
    if conn.execute("SELECT 1 FROM sources WHERE id = ?", (source_id,)).fetchone() is None:
        return 0
    conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))      # events go with it (ON DELETE CASCADE)
    _scrub(conn)
    return row[0]


def forget_all(conn: sqlite3.Connection) -> tuple[int, int]:
    """Remove everything. Returns (sources, events) removed."""
    n_sources = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    n_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    conn.execute("DELETE FROM sources")
    _scrub(conn)
    return n_sources, n_events


# ---------------------------------------------------------------- what is stored

def storage_report(conn: sqlite3.Connection) -> list[dict]:
    """For each source: how much, what period, and which optional private-ish fields are actually present."""
    out = []
    rows = conn.execute(
        "SELECT s.id, s.kind, s.label, s.options, s.last_imported_at, COUNT(e.id) n, MIN(e.start_ts) first_ts, MAX(e.start_ts) last_ts, "
        "COALESCE(SUM(e.title IS NOT NULL), 0) titles, COUNT(DISTINCT e.category) categories "
        "FROM sources s LEFT JOIN events e ON e.source_id = s.id GROUP BY s.id ORDER BY s.id").fetchall()
    for r in rows:
        keys = [k[0] for k in conn.execute(
            "SELECT DISTINCT j.key FROM events e, json_each(e.meta) j WHERE e.source_id = ? ORDER BY j.key", (r["id"],))]
        out.append({"id": r["id"], "kind": r["kind"], "label": r["label"], "events": r["n"], "first_ts": r["first_ts"], "last_ts": r["last_ts"],
                    "titles_stored": r["titles"], "distinct_categories": r["categories"], "meta_keys": keys, "options": r["options"],
                    "last_imported_at": r["last_imported_at"]})
    return out
