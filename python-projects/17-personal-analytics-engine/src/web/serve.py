"""Run the web app on this computer only. The one place in src/ that opens a listening socket (through uvicorn)."""
import ipaddress

import uvicorn

from src.web.app import create_app

DEFAULT_PORT = 8017


class ServeError(ValueError):
    pass


def check_host(host: str) -> str:
    """Only a loopback address: the app holds your activity and has no sign-in, so it must not be reachable from elsewhere."""
    if host == "localhost":
        return "127.0.0.1"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError as e:
        raise ServeError(f"--host must be a loopback address such as 127.0.0.1, not {host!r}") from e
    if not ip.is_loopback:
        raise ServeError(f"--host must be a loopback address such as 127.0.0.1: {host} would let other computers read your data")
    return host


def serve(snap, host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> None:
    host = check_host(host)
    uvicorn.run(create_app(snap), host=host, port=port, log_level="warning", access_log=False, server_header=False,
                date_header=False, proxy_headers=False)
