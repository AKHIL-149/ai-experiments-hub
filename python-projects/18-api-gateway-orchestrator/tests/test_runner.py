import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.world import SERVICES

ROOT = Path(__file__).resolve().parent.parent
PORTS = [p for _b, p in SERVICES.values()]


def listening(port):
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def busy():
    return [p for p in PORTS if listening(p)]


@pytest.mark.skipif(busy() != [], reason="the pretend-world ports are already in use")
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_all_six_services_start_and_stop_on_one_signal(sig):
    proc = subprocess.Popen([sys.executable, "-W", "ignore", "-m", "src.world"], cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 15
        while time.time() < deadline and len(busy()) < len(PORTS):
            time.sleep(0.2)
        assert busy() == PORTS
        proc.send_signal(sig)
        assert proc.wait(timeout=10) == 0          # shut down by itself, not killed by the signal
        assert busy() == []
    finally:
        if proc.poll() is None:
            proc.kill()


def test_only_loopback_is_used():
    from src.world.__main__ import HOST
    assert HOST == "127.0.0.1"
