"""
Network guard — lets a process talk to this machine only (the local Postgres).

Used by the test suite (tests/conftest.py) and by the offline evaluation scripts, so
neither can reach a real LLM, embedding, FX or tracing service by accident.

It sits below every client library:
  - name lookups (socket.getaddrinfo)           → hostnames such as api.groq.com
  - Python socket connects (sync, and asyncio's selector loop)
  - Windows' proactor event loop connects
A blocked attempt raises NetworkBlockedError AND is recorded in blocked_network_calls,
so the caller can fail the run even if the application swallowed the error.

Not covered: connections opened by C libraries without Python sockets — in this
project that is only libpq (psycopg), which the local-only database check covers.
"""

import ipaddress
import socket
import sys


class NetworkBlockedError(OSError):
    """Something tried to reach a host other than this machine."""


blocked_network_calls: list[str] = []   # every blocked attempt, in order
_installed = False


def _is_local(host) -> bool:  # noqa: ANN001
    """True for localhost and loopback addresses (IPv4 127.0.0.0/8 and IPv6 ::1)."""
    if host is None or host == "":
        return True   # "no host" means this machine (used when binding)
    if isinstance(host, bytes):
        host = host.decode()
    if host.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host.split("%")[0])   # drop an IPv6 zone id
    except ValueError:
        return False   # any other hostname is external
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def _block(what: str) -> None:
    blocked_network_calls.append(what)
    raise NetworkBlockedError(f"Blocked by the network guard: {what}")


def install_network_guard() -> None:
    """Block all non-local connections for the rest of this process. Safe to call twice."""
    global _installed
    if _installed:
        return
    _installed = True

    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def is_external(sock, address) -> bool:  # noqa: ANN001
        internet = sock.family in (socket.AF_INET, socket.AF_INET6)
        return internet and not _is_local(address[0])

    def getaddrinfo(host, *args, **kwargs):  # noqa: ANN001
        if not _is_local(host):
            name = host.decode() if isinstance(host, bytes) else host
            _block(f"name lookup of {name!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    def connect(self, address):  # noqa: ANN001
        if is_external(self, address):
            _block(f"connection to {address[0]}:{address[1]}")
        return real_connect(self, address)

    def connect_ex(self, address):  # noqa: ANN001
        if is_external(self, address):
            _block(f"connection to {address[0]}:{address[1]}")
        return real_connect_ex(self, address)

    socket.getaddrinfo = getaddrinfo
    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]

    # Windows' default (proactor) event loop connects through IOCP, not socket.connect
    if sys.platform == "win32":
        from asyncio.windows_events import IocpProactor

        real_iocp_connect = IocpProactor.connect

        def iocp_connect(self, conn, address):  # noqa: ANN001
            if is_external(conn, address):
                _block(f"connection to {address[0]}:{address[1]}")
            return real_iocp_connect(self, conn, address)

        IocpProactor.connect = iocp_connect  # type: ignore[method-assign]
