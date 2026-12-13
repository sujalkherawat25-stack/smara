"""The cloud browser's egress proxy reaches public addresses only, whatever name or redirect leads there."""
import asyncio

import httpx

from src.box import egress_proxy


async def _site():
    async def answer(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\nConnection: close\r\n\r\ninside")
        await writer.drain()
        writer.close()
    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


async def test_private_addresses_and_names_are_refused():
    site, port = await _site()
    async with egress_proxy.EgressProxy() as proxy, \
            httpx.AsyncClient(proxy=f"http://127.0.0.1:{proxy.port}", trust_env=False) as web:
        for url in (f"http://127.0.0.1:{port}/", f"http://localhost:{port}/", "http://169.254.169.254/opc/v2/instance/",
                    "http://[::1]/", "http://10.0.0.5/"):
            assert (await web.get(url)).status_code in (400, 403), url                  # refused, never reached
    site.close()


async def test_a_name_that_resolves_inside_is_refused(monkeypatch):
    async def inside(host, port):
        return ["127.0.0.1"]
    monkeypatch.setattr(egress_proxy, "_addresses", inside)
    async with egress_proxy.EgressProxy() as proxy, \
            httpx.AsyncClient(proxy=f"http://127.0.0.1:{proxy.port}", trust_env=False) as web:
        assert (await web.get("http://localtest.example/")).status_code == 403


async def test_an_allowed_host_is_reached_and_answers(monkeypatch):
    site, port = await _site()
    monkeypatch.setattr(egress_proxy, "allowed", lambda host, ips: True)
    async with egress_proxy.EgressProxy() as proxy, \
            httpx.AsyncClient(proxy=f"http://127.0.0.1:{proxy.port}", trust_env=False) as web:
        r = await web.get(f"http://127.0.0.1:{port}/page?x=1")
        assert r.status_code == 200 and r.text == "inside"
    site.close()


def test_allowed_needs_every_address_public():
    assert egress_proxy.allowed("shop.example", ["93.184.216.34"])
    assert not egress_proxy.allowed("shop.example", ["93.184.216.34", "10.1.2.3"])
    assert not egress_proxy.allowed("shop.example", [])
    assert not egress_proxy.allowed("localhost", ["93.184.216.34"])
