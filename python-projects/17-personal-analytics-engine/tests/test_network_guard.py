import socket
import tempfile
import threading
import urllib.request
from pathlib import Path

import pytest

from src.core.privacy import NetworkBlocked, _is_local, forbid_network


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "LOCALHOST", "::1", "127.5.5.5", b"127.0.0.1"])
def test_this_computer_counts_as_local(host):
    assert _is_local(host)


@pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "10.0.0.1", "192.168.1.5", "0.0.0.0", "", None, 5, "2001:4860:4860::8888", "localhost.evil.com"])
def test_everything_else_is_not(host):
    assert not _is_local(host)


def test_connecting_to_another_computer_is_blocked_and_recorded():
    with forbid_network() as attempts:
        s = socket.socket()
        with pytest.raises(NetworkBlocked):
            s.connect(("8.8.8.8", 53))
        with pytest.raises(NetworkBlocked):
            s.connect_ex(("1.1.1.1", 80))
        s.close()
    assert len(attempts) == 2 and "8.8.8.8" in attempts[0]


def test_name_lookups_are_blocked():
    with forbid_network() as attempts:
        for call in (lambda: socket.getaddrinfo("example.com", 80), lambda: socket.gethostbyname("example.com"),
                     lambda: socket.gethostbyname_ex("example.com"), lambda: socket.create_connection(("example.com", 80), timeout=1)):
            with pytest.raises(NetworkBlocked):
                call()
    assert len(attempts) == 4


def test_a_datagram_to_another_computer_is_blocked():
    with forbid_network():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        with pytest.raises(NetworkBlocked):
            s.sendto(b"hello", ("8.8.8.8", 53))
        with pytest.raises(NetworkBlocked):
            s.sendto(b"hello", 0, ("8.8.8.8", 53))
        s.close()


def test_http_libraries_are_stopped_too():
    with forbid_network():
        with pytest.raises(NetworkBlocked):
            urllib.request.urlopen("http://example.com/", timeout=1)


def test_this_computer_stays_reachable():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    with forbid_network() as attempts:
        client = socket.create_connection(("localhost", port), timeout=2)
        conn, _ = server.accept()
        client.sendall(b"hi")
        assert conn.recv(2) == b"hi"
        client.close(); conn.close()
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.sendto(b"x", ("127.0.0.1", port))
        udp.close()
    server.close()
    assert attempts == []


def test_unix_sockets_stay_reachable():
    folder = tempfile.mkdtemp(dir="/tmp")
    path = str(Path(folder) / "s.sock")
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    server.listen(1)
    with forbid_network() as attempts:
        client = socket.socket(socket.AF_UNIX)
        client.connect(path)
        client.close()
    server.close()
    assert attempts == []


import _socket

ORIGINALS = (socket.getaddrinfo, socket.gethostbyname, socket.gethostbyname_ex)


def assert_pristine():
    """Absolute, not relative to what an earlier test left behind: socket.socket has no methods of its own for these."""
    for name in ("connect", "connect_ex", "sendto"):
        assert name not in socket.socket.__dict__, f"{name} still overridden"
        assert getattr(socket.socket, name) is getattr(_socket.socket, name)
    assert (socket.getaddrinfo, socket.gethostbyname, socket.gethostbyname_ex) == ORIGINALS


def test_everything_is_put_back_afterwards_even_after_an_error():
    assert_pristine()
    with pytest.raises(ValueError):
        with forbid_network():
            raise ValueError("boom")
    assert_pristine()
    # and a real attempt now fails the ordinary way, not as NetworkBlocked
    s = socket.socket()
    s.settimeout(1)
    with pytest.raises(OSError) as e:
        s.connect(("127.0.0.1", 9))
    assert not isinstance(e.value, NetworkBlocked)
    s.close()


def test_nested_guards_only_lift_when_the_outer_one_ends():
    assert_pristine()
    with forbid_network():
        with forbid_network():
            pass
        with pytest.raises(NetworkBlocked):
            socket.getaddrinfo("example.com", 80)
    assert_pristine()                          # the outer guard has ended and put back the real functions, not a copy of the guard's


def test_each_block_sees_the_attempts_made_while_it_was_open():
    with forbid_network() as outer:
        with pytest.raises(NetworkBlocked):
            socket.getaddrinfo("first.example", 80)
        with forbid_network() as inner:
            with pytest.raises(NetworkBlocked):
                socket.getaddrinfo("second.example", 80)
        with pytest.raises(NetworkBlocked):
            socket.getaddrinfo("third.example", 80)
    assert [a.split("'")[1] for a in outer] == ["first.example", "second.example", "third.example"]
    assert [a.split("'")[1] for a in inner] == ["second.example"]


def test_the_guard_covers_other_threads():
    result = []

    def worker():
        try:
            socket.getaddrinfo("example.com", 80)
            result.append("reached")
        except NetworkBlocked:
            result.append("blocked")

    with forbid_network():
        t = threading.Thread(target=worker)
        t.start()
        t.join()
    assert result == ["blocked"]


def test_the_cli_runs_with_the_guard_on(tmp_path, monkeypatch, capsys):
    """The command line wraps every command in the guard: a connector that tried the network would fail."""
    from src import cli
    seen = {}
    real = cli._sources

    def spy(conn):
        try:
            socket.getaddrinfo("example.com", 80)
            seen["blocked"] = False
        except NetworkBlocked:
            seen["blocked"] = True
        return real(conn)

    monkeypatch.setattr(cli, "_sources", spy)
    assert cli.main(["--db", str(tmp_path / "a.db"), "sources"]) == 0
    assert seen == {"blocked": True}


def test_a_blocked_attempt_inside_a_command_is_a_clean_error(tmp_path, monkeypatch, capsys):
    from src import cli
    monkeypatch.setattr(cli, "_sources", lambda conn: socket.getaddrinfo("example.com", 80))
    assert cli.main(["--db", str(tmp_path / "a.db"), "sources"]) == 1
    assert "blocked: name lookup of 'example.com'" in capsys.readouterr().err
