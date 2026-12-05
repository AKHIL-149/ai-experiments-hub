"""Nothing in src/ may import anything that talks to the network, or start other programs, except where this list says so."""
import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
NETWORK_MODULES = {"socket", "ssl", "http", "urllib3", "requests", "httpx", "aiohttp", "smtplib", "ftplib", "telnetlib", "poplib",
                   "imaplib", "nntplib", "xmlrpc", "websockets", "websocket", "paramiko", "webbrowser", "asyncio.streams",
                   "uvicorn"}
NETWORK_SUBMODULES = {"urllib.request"}
ALLOWED_NETWORK = {"src/core/privacy.py": {"socket"},            # the guard has to import it to patch it
                   "src/ask/llm.py": {"httpx"},                   # the local model; refuses any address but this computer's
                   "src/web/serve.py": {"uvicorn"}}               # the web app's server; refuses any address but a loopback one
ALLOWED_SUBPROCESS = {"src/connectors/git.py", "src/synth/persona.py"}   # `git log`; `git init` / `git fast-import` for the made-up repository


def imports_of(source: str) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{a.name}" for a in node.names)
    return found


def violations(source: str, rel: str) -> list[str]:
    bad = []
    for name in imports_of(source):
        top = name.split(".")[0]
        if (top in NETWORK_MODULES or name in NETWORK_SUBMODULES or name in NETWORK_MODULES) and top not in ALLOWED_NETWORK.get(rel, set()):
            bad.append(f"{rel}: imports {name} (network)")
        if top == "subprocess" and rel not in ALLOWED_SUBPROCESS:
            bad.append(f"{rel}: imports subprocess")
    return bad


def test_no_source_file_imports_a_network_library():
    problems = []
    for path in sorted(SRC.rglob("*.py")):
        problems += violations(path.read_text(), path.relative_to(SRC.parent).as_posix())
    assert problems == []


def test_the_audit_would_catch_a_violation():
    assert violations("import requests\n", "src/x.py")
    assert violations("from urllib.request import urlopen\n", "src/x.py")
    assert violations("import urllib.request\n", "src/x.py")
    assert violations("from http import client\n", "src/x.py")
    assert violations("import subprocess\n", "src/x.py")
    assert violations("import socket\n", "src/x.py")
    assert violations("import socket\n", "src/core/privacy.py") == []
    assert violations("from urllib.parse import urlsplit\n", "src/x.py") == []     # parsing an address is not using one
