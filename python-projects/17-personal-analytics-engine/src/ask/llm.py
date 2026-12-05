"""The local model: Ollama on this computer, asked for JSON in a fixed shape. Only a loopback address is accepted, so a
question (and, with --explain, the computed answer) can never be sent to another machine by a mistyped setting; the network
guard is a second lock on the same door."""
import ipaddress
import json
import os
from urllib.parse import urlsplit

import httpx

DEFAULT_URL = "http://localhost:11434"
DEFAULT_MODEL = "llama3.1:8b"


class LLMError(RuntimeError):
    """The model could not be reached or did not answer usefully (message is safe to show)."""


def _is_local(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if host in ("localhost", "localhost.localdomain"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Ollama:
    def __init__(self, url: str | None = None, model: str | None = None, timeout: float = 120.0):
        self.url = (url or os.environ.get("PA_OLLAMA_URL") or DEFAULT_URL).rstrip("/")
        self.model = model or os.environ.get("PA_MODEL") or DEFAULT_MODEL
        self.timeout = timeout
        if not _is_local(self.url):
            raise LLMError(f"the model must run on this computer; {self.url} is not a local address")

    def json(self, system: str, messages: list[dict] | str, schema: dict, max_tokens: int = 400) -> dict:
        """messages: the conversation after the system message (a plain string is one user message)."""
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        body = {"model": self.model, "stream": False, "format": schema, "think": False,
                "messages": [{"role": "system", "content": system}, *messages],
                "options": {"temperature": 0, "seed": 0, "num_predict": max_tokens, "num_ctx": 8192}}
        try:
            r = httpx.post(f"{self.url}/api/chat", json=body, timeout=self.timeout)
        except httpx.ConnectError as e:
            raise LLMError(f"cannot reach Ollama at {self.url} (is it running? `ollama serve`)") from e
        except httpx.TimeoutException as e:
            raise LLMError(f"the model took longer than {self.timeout:.0f}s") from e
        except httpx.HTTPError as e:
            raise LLMError(f"the request to Ollama failed ({type(e).__name__})") from e
        if r.status_code == 404:
            raise LLMError(f"Ollama does not have {self.model}: run `ollama pull {self.model}`")
        if r.status_code != 200:
            raise LLMError(f"Ollama answered HTTP {r.status_code}")
        try:
            text = r.json()["message"]["content"]
            value = json.loads(text)
        except (KeyError, ValueError) as e:
            raise LLMError("the model did not answer with JSON") from e
        if not isinstance(value, dict):
            raise LLMError("the model's JSON is not an object")
        return value
