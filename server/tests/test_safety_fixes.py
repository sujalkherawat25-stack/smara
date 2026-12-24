"""Safety fixes of Dec 2026: the sign-in limit counts each caller, the browser starts without the app's secrets, and deleting an
account also removes its sandbox jobs, open browsers and old browser profile. No database and no Chromium needed."""
import asyncio
import json
import os
import sys
from types import SimpleNamespace

import pytest

from src import run as server
from src.box import browser_session as bs
from src.box.sandbox import Sandbox
from src.bridge import login
from src.loop.llm import METER_FOR

ROUTES = ("Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
          "eth0\t000013AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
          "eth1\t000014AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
          "eth0\t00000000\t010013AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n")


# ---- sign-in limit

def test_the_proxy_on_the_host_is_the_gateway_of_either_network():
    assert sorted(server.gateways(ROUTES)) == ["172.19.0.1", "172.20.0.1"]
    assert server.gateways(ROUTES.splitlines()[0]) == []


def test_the_setting_wins_and_everyone_is_never_trusted_by_default(monkeypatch):
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "10.0.0.7")
    assert server.trusted_proxies() == "10.0.0.7"
    monkeypatch.delenv("FORWARDED_ALLOW_IPS")
    assert "*" not in server.trusted_proxies() and server.trusted_proxies().startswith("127.0.0.1")


@pytest.mark.parametrize("peer, header, seen", [
    ("172.19.0.1", "203.0.113.9", "203.0.113.9"),                       # through our proxy: the real caller
    ("172.19.0.1", "198.51.100.1, 203.0.113.9", "203.0.113.9"),         # a caller who sent a made-up address first: ignored
    ("172.19.0.5", "203.0.113.9", "172.19.0.5"),                        # another container claiming an address: not believed
])
async def test_who_the_app_thinks_is_calling(peer, header, seen):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    got = []

    async def app(scope, receive, send):
        got.append(scope["client"][0])
    scope = {"type": "http", "client": (peer, 1), "scheme": "http", "headers": [(b"x-forwarded-for", header.encode())]}
    await ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1,172.19.0.1")(scope, None, None)
    assert got == [seen]


def test_one_busy_caller_does_not_lock_out_the_others_and_old_ones_are_forgotten(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(login, "_starts", {})
    monkeypatch.setattr(login.time, "monotonic", lambda: clock[0])
    assert all(login.start_ok("203.0.113.1") for _ in range(20)) and not login.start_ok("203.0.113.1")
    assert login.start_ok("203.0.113.2")
    for i in range(6000):
        login.start_ok(f"caller-{i}")
    clock[0] += 601
    assert login.start_ok("203.0.113.1") and len(login._starts) < 10


# ---- the browser's surroundings

def test_the_browser_worker_is_not_given_the_apps_secrets(monkeypatch):
    for name in ("DATABASE_URL", "LLM_API_KEY", "WA_ACCESS_TOKEN", "TELEGRAM_BOT_TOKEN", "VAULT_MASTER_KEY_FILE", "SOME_NEW_SECRET"):
        monkeypatch.setenv(name, "do-not-pass-on")
    monkeypatch.setenv("BROWSER_CDP_URL", "ws://browser.example")
    given = {}

    class Proc:
        def __init__(self, args, **kw):
            given.update(kw)
            self.stdout = SimpleNamespace(readline=lambda: json.dumps({"ready": True}) + "\n")

        def kill(self):
            pass
    monkeypatch.setattr(bs.subprocess, "Popen", Proc)
    bs.BrowserSessions()._start("shop-a")
    assert "do-not-pass-on" not in given["env"].values()
    assert given["env"]["BROWSER_CDP_URL"] == "ws://browser.example" and any(k.upper() == "PATH" for k in given["env"])


def test_as_root_the_browser_becomes_its_own_user(monkeypatch):
    monkeypatch.setattr(bs, "worker_user", lambda: (61900, 61900, "/home/smarabrowser"))
    monkeypatch.setenv("BROWSER_PROFILE_ROOT", "/data/browser-profiles")
    how = bs.worker_settings()
    assert (how["user"], how["group"], how["extra_groups"]) == (61900, 61900, [])
    assert how["env"]["HOME"] == "/home/smarabrowser" and "BROWSER_PROFILE_ROOT" not in how["env"]


# ---- account deletion

async def _job(sb, **kw):
    out = await sb.run("open('out/a.txt', 'w').write('x')", {"bill.csv": b"1"}, timeout_s=30, **kw)
    assert out["outputs"] == ["a.txt"], out
    return out["job_id"]


async def test_deleting_an_account_removes_its_sandbox_jobs_and_nobody_elses(tmp_path):
    sb = Sandbox(str(tmp_path), "local")
    token = METER_FOR.set(("shop-a", None))
    mine = await _job(sb)                                  # the running chat says whose job it is
    METER_FOR.reset(token)
    named, other, unknown = await _job(sb, owner="shop-a"), await _job(sb, owner="shop-b"), await _job(sb)
    assert sb.erase("shop-a") == 2
    assert {p.name for p in tmp_path.iterdir() if p.is_dir()} == {other, unknown}
    assert mine not in (other, unknown) and named not in (other, unknown)


async def test_deleting_an_account_closes_its_browsers_without_saving_and_drops_its_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("BROWSER_PROFILE_ROOT", str(tmp_path))
    for who in ("shop-a", "shop-b"):
        (tmp_path / who).mkdir()
        (tmp_path / who / "Cookies").write_text("x")
    b, closed = bs.BrowserSessions(), []
    b._meta = {"chat1": ("shop-a", 0.0), "chat2": ("shop-b", 0.0)}

    async def close(sid, save=True):
        closed.append((sid, save))
    monkeypatch.setattr(b, "close", close)
    await b.erase("shop-a")
    assert closed == [("chat1", False)] and [p.name for p in tmp_path.iterdir()] == ["shop-b"]
    assert not bs.erase_profile("../" + tmp_path.name) and not bs.erase_profile("") and (tmp_path / "shop-b").exists()


@pytest.mark.skipif(os.name != "posix", reason="links")
async def test_the_sandbox_never_copies_what_a_link_points_to(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    (tmp_path / "jobs").mkdir()
    out = await Sandbox(str(tmp_path / "jobs"), "local").run(f"import os\nos.symlink({str(secret)!r}, 'out/a.txt')", {}, timeout_s=30)
    assert out["outputs"] == []
