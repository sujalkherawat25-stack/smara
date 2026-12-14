"""The cloud browser's only way out: a tiny proxy that connects to public addresses only.

Chromium sends every request through it, including redirect hops, a page's own links, frames and scripts, which a
Playwright route filter never sees for redirects. The proxy looks the name up itself and connects to the address it
checked, so a name that points into a private network (localtest.me, 169.254.169.254.nip.io) or one that switches its
answer between check and use is refused. Nothing is logged except the refused host name.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
from urllib.parse import urlsplit

from src.box.guard import _ip_blocked, host_blocked

log = logging.getLogger(__name__)
HEAD_LIMIT = 64 * 1024
CONNECT_TIMEOUT = 15


def allowed(host: str, ips: list[str]) -> bool:
    """A host may be reached only when its name and every address it has are public."""
    return bool(ips) and not host_blocked(host) and not any(_ip_blocked(ip) for ip in ips)


async def _addresses(host: str, port: int) -> list[str]:
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=1)    # SOCK_STREAM
    except OSError:
        return []
    return list(dict.fromkeys(i[4][0] for i in infos))


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while data := await src.read(65536):
            dst.write(data)
            await dst.drain()
    except (ConnectionError, asyncio.IncompleteReadError, OSError):
        pass
    finally:
        try:
            dst.close()
        except Exception:
            pass


async def _refuse(writer: asyncio.StreamWriter, code: str = "403 Forbidden") -> None:
    try:
        writer.write(f"HTTP/1.1 {code}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
        await writer.drain()
    finally:
        writer.close()


async def _client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError):
        writer.close()
        return
    lines = head.decode("latin-1").split("\r\n")
    try:
        method, target, version = lines[0].split(" ", 2)
    except ValueError:
        await _refuse(writer, "400 Bad Request")
        return
    if method == "CONNECT":
        host, _, port = target.rpartition(":")
        rest = b""
    else:                                        # plain http: absolute address in the request line
        u = urlsplit(target)
        if u.scheme != "http" or not u.hostname:
            await _refuse(writer, "400 Bad Request")
            return
        host, port = u.hostname, str(u.port or 80)
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        kept = [h for h in lines[1:] if h and not h.lower().startswith(("proxy-connection:", "connection:", "keep-alive:"))]
        rest = ("\r\n".join([f"{method} {path} {version}", *kept, "Connection: close"]) + "\r\n\r\n").encode("latin-1")
    host = host.strip("[]").lower()
    try:
        port_n = int(port)
    except ValueError:
        await _refuse(writer, "400 Bad Request")
        return
    ips = await _addresses(host, port_n)
    if not allowed(host, ips):
        log.info("cloud browser kept away from %s", host[:80])
        await _refuse(writer)
        return
    try:
        up_r, up_w = await asyncio.wait_for(asyncio.open_connection(ips[0], port_n), CONNECT_TIMEOUT)
    except (OSError, asyncio.TimeoutError):
        await _refuse(writer, "502 Bad Gateway")
        return
    if method == "CONNECT":
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()
    else:
        up_w.write(rest)
        await up_w.drain()
    await asyncio.gather(_pipe(reader, up_w), _pipe(up_r, writer))


class EgressProxy:
    """Listens on 127.0.0.1 on a free port, for one browser."""

    def __init__(self) -> None:
        self.server: asyncio.base_events.Server | None = None
        self.port = 0

    async def __aenter__(self) -> "EgressProxy":
        self.server = await asyncio.start_server(_client, "127.0.0.1", 0, limit=HEAD_LIMIT)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc) -> None:
        if self.server is not None:
            self.server.close()

    @property
    def chromium(self) -> dict:
        # Playwright also sends loopback through the proxy (it adds <-loopback> to the bypass list itself).
        return {"server": f"http://127.0.0.1:{self.port}"}
