"""Server entrypoint: `python -m src.run`. Needed on Windows, where uvicorn's
default Proactor loop is incompatible with psycopg async."""
import asyncio
import os
import selectors
import socket
import struct
import sys
from pathlib import Path

import uvicorn


def load_dotenv(path: Path) -> None:
    """Minimal KEY=VALUE loader; real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def gateways(routes: str) -> list[str]:
    """The host's own address on each Docker network this container is in, from the text of Linux's /proc/net/route (addresses
    there are little-endian hex): the default gateway, and the first address of every network joined directly. The app is in two
    networks, and only one of them holds the default gateway."""
    found = []
    for line in routes.splitlines()[1:]:
        cells = line.split()
        if len(cells) < 8:
            continue
        network, via, flags = int(cells[1], 16), int(cells[2], 16), int(cells[3], 16)
        if network == 0 and flags & 2:
            host = socket.inet_ntoa(struct.pack("<L", via))
        elif network and not flags & 2:
            host = socket.inet_ntoa(struct.pack(">L", socket.ntohl(network) + 1)) if sys.byteorder == "little" else None
        else:
            continue
        if host and host not in found:
            found.append(host)
    return found


def trusted_proxies() -> str:
    """Whose X-Forwarded-For header is believed (FORWARDED_ALLOW_IPS wins when set).

    In production the web proxy (Caddy) runs on the host, so its requests reach this container from a Docker network's own
    gateway. Believing only this machine, uvicorn's default, made every caller look like that gateway, and the limit of 20
    sign-ins in ten minutes was shared by everybody. Never "*": then anyone could claim any address. Other containers have
    their own addresses and are not believed."""
    if (chosen := os.environ.get("FORWARDED_ALLOW_IPS", "").strip()):
        return chosen
    trusted = ["127.0.0.1"]
    try:
        if Path("/.dockerenv").exists():
            trusted += gateways(Path("/proc/net/route").read_text())
    except (OSError, ValueError):
        pass
    return ",".join(trusted)


def main() -> None:
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    config = uvicorn.Config("src.main:app", host="0.0.0.0", port=8080, proxy_headers=True, forwarded_allow_ips=trusted_proxies())
    asyncio.run(
        uvicorn.Server(config).serve(),
        loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
    )


if __name__ == "__main__":
    main()
