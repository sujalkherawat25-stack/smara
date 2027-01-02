"""Cross-process provider admission. Stores hashes and leases, never secrets.

Admission limits concurrency and request bursts, not billing. Uncertain calls
remain charged to the request window. A lost process lease expires; live streams
renew it. No rejected request is sent and no provider operation is auto-retried; only
a connection that could not be made at all (nothing sent), or a provider that answered "busy" (429/503: the request
was turned away, not worked on), is tried again for a while.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
from pathlib import Path
import sqlite3
import threading
import time
import uuid
import select
import socket

import httpx

_request_peer = ContextVar("smara_provider_request_peer", default=None)


@contextmanager
def peer_context(connection):
    token = _request_peer.set(connection)
    try: yield
    finally: _request_peer.reset(token)


class Cancellation:
    def __init__(self, stopped, peer=None):
        self.stopped, self.peer = stopped, peer
    def is_set(self):
        if self.stopped.is_set(): return True
        if self.peer is None: return False
        try:
            readable, _, _ = select.select([self.peer], [], [], 0)
            return bool(readable and self.peer.recv(1, socket.MSG_PEEK) == b"")
        except OSError:
            return True
    def set(self): self.stopped.set()
    def wait(self, seconds):
        self.stopped.wait(seconds)
        return self.is_set()


class AdmissionError(RuntimeError):
    pass


# 2 Jan 2027, rehearsing a demo: seven employees started at once on one PC. Two calls went out; the other five waited 30 s
# for a turn, were refused, the engine's quick retries met the same answer, and three whole jobs ended as "failed". One model
# call takes 30-90 s, so a wait of 30 s could only ever fit a short queue. The engine waits for this relay's answer without a
# time limit, and a job that is stopped while it waits drops its call (Cancellation), so a call now waits its turn, in the
# order calls arrived, for as long as a real queue takes.
ADMISSION_WAIT_S = 900
WAITER_GONE_S = 10        # a waiting call that stopped checking in this long ago is from a process that ended


class ProviderAdmission:
    def __init__(self, path, identity, *, concurrent=2, per_minute=60, wait_seconds=ADMISSION_WAIT_S,
                 lease_seconds=600, clock=time.time):
        if concurrent < 1 or per_minute < 1 or wait_seconds < 0 or lease_seconds < 1:
            raise ValueError("Invalid provider admission limits")
        self.path, self.identity = Path(path), identity
        self.concurrent, self.per_minute = concurrent, per_minute
        self.wait_seconds, self.lease_seconds, self.clock = wait_seconds, lease_seconds, clock

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS provider_leases
                (id TEXT PRIMARY KEY, provider TEXT NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS provider_requests
                (provider TEXT NOT NULL, created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS provider_requests_idx ON provider_requests(provider,created);
            CREATE TABLE IF NOT EXISTS provider_waiting
                (id TEXT PRIMARY KEY, provider TEXT NOT NULL, since REAL NOT NULL, seen REAL NOT NULL);
        """)
        try:
            with db:
                yield db
        finally:
            db.close()

    def acquire(self, cancelled=None):
        """A lease, once a slot is free and every call that came earlier has had its turn (first come, first served, across
        processes). Waits up to wait_seconds; a call that gives up or is cancelled leaves the queue at once."""
        deadline = time.monotonic() + self.wait_seconds
        identity = uuid.uuid4().hex
        since = self.clock()
        while True:
            if cancelled is not None and cancelled.is_set():
                self._leave(identity)
                raise AdmissionError("Provider request cancelled before admission")
            now = self.clock()
            give_up = time.monotonic() >= deadline
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM provider_leases WHERE expires<=?", (now,))
                db.execute("DELETE FROM provider_requests WHERE created<=?", (now - 60,))
                db.execute("DELETE FROM provider_waiting WHERE seen<=?", (now - WAITER_GONE_S,))
                db.execute("INSERT OR REPLACE INTO provider_waiting VALUES(?,?,?,?)", (identity, self.identity, since, now))
                active = db.execute("SELECT COUNT(*) FROM provider_leases WHERE provider=?", (self.identity,)).fetchone()[0]
                recent = db.execute("SELECT COUNT(*) FROM provider_requests WHERE provider=?", (self.identity,)).fetchone()[0]
                ahead = db.execute("SELECT COUNT(*) FROM provider_waiting WHERE provider=? AND (since<? OR (since=? AND id<?))",
                                   (self.identity, since, since, identity)).fetchone()[0]
                if active + ahead < self.concurrent and recent < self.per_minute:
                    db.execute("DELETE FROM provider_waiting WHERE id=?", (identity,))
                    db.execute("INSERT INTO provider_leases VALUES(?,?,?)", (identity, self.identity, now + self.lease_seconds))
                    db.execute("INSERT INTO provider_requests VALUES(?,?)", (self.identity, now))
                    return identity
                if give_up:
                    db.execute("DELETE FROM provider_waiting WHERE id=?", (identity,))
            if give_up:
                raise AdmissionError("Shared provider capacity reached; request was not sent. Retry later, without replaying completed actions.")
            if cancelled is not None:
                cancelled.wait(.2)
            else:
                time.sleep(.2)

    def _leave(self, identity):
        try:
            with self.connect() as db:
                db.execute("DELETE FROM provider_waiting WHERE id=?", (identity,))
        except (OSError, sqlite3.Error):
            pass                  # its row stops checking in and is cleared after WAITER_GONE_S

    def release(self, identity):
        with self.connect() as db:
            db.execute("DELETE FROM provider_leases WHERE id=? AND provider=?", (identity, self.identity))

    @contextmanager
    def slot(self, cancelled=None, on_lost=None):
        identity = self.acquire(cancelled)
        stop = threading.Event()
        def renew():
            while not stop.wait(min(10, self.lease_seconds / 3)):
                try:
                    with self.connect() as db:
                        db.execute("UPDATE provider_leases SET expires=? WHERE id=? AND provider=?",
                                   (self.clock() + self.lease_seconds, identity, self.identity))
                except (OSError, sqlite3.Error):
                    # Fail closed: a renewal failure cancels the owning adapter.
                    if cancelled is not None:
                        cancelled.set()
                    if on_lost is not None:
                        on_lost()
                    return
        worker = threading.Thread(target=renew, daemon=True, name="smara-provider-lease")
        worker.start()
        try:
            yield
        finally:
            stop.set(); worker.join(timeout=5)
            self.release(identity)


# A laptop's Wi-Fi drops and comes back: on 18 Dec 2026 it was away for 81 seconds and a message sent in that gap failed after 25.
OFFLINE_WAIT_S = 120
# 1 Jan 2027: a Sarvam key with a low rate limit answered 429 after a few steps of every employee run; the 429 went straight
# back to the engine, which gave up, so a whole job ended as failed. A busy answer means the provider did no work on the
# request, so waiting (as long as it asks, within this cap) and sending it again repeats nothing.
BUSY_STATUSES = frozenset({429, 503})
BUSY_WAIT_S = 180


def busy_delay(retry_after, previous):
    """Seconds to wait after a busy answer: the provider's Retry-After (seconds) when it gives one, else doubling from 2 s."""
    try:
        asked = float(str(retry_after).strip())
    except (TypeError, ValueError):
        asked = 0.0
    return max(1.0, min(asked if asked > 0 else (previous * 2 if previous else 2.0), 60.0))


class OfflineError(RuntimeError):
    """The provider could not be reached at all for OFFLINE_WAIT_S; nothing was sent."""


def keepalive_options():
    """Notice within about a minute that a connection died (Wi-Fi dropped mid-answer). Without it a reply that can never come
    was waited for until the five-minute read limit."""
    options = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
    for name, value in (("TCP_KEEPIDLE", 30), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
        if hasattr(socket, name):
            options.append((socket.IPPROTO_TCP, getattr(socket, name), value))
    return options


class AdmissionClient:
    def __init__(self, client, admission):
        self.client, self.admission = client, admission
        self.cancelled = threading.Event()

    @contextmanager
    def stream(self, *args, **kwargs):
        cancelled = Cancellation(self.cancelled, _request_peer.get())
        with self.admission.slot(cancelled, self.close):
            if cancelled.is_set():
                raise AdmissionError("Provider adapter stopped before request was sent")
            deadline, delay = time.monotonic() + OFFLINE_WAIT_S, 1
            busy_deadline, busy = time.monotonic() + BUSY_WAIT_S, 0.0
            while True:
                connected = False
                wait = delay
                try:
                    with self.client.stream(*args, **kwargs) as response:
                        connected = True
                        if response.status_code in BUSY_STATUSES:
                            busy = busy_delay(response.headers.get("retry-after"), busy)
                        if response.status_code not in BUSY_STATUSES or time.monotonic() + busy > busy_deadline:
                            yield response
                            return
                        wait = busy
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    # No connection was made, so nothing was sent or billed: waiting and trying again repeats nothing.
                    if connected: raise
                    if time.monotonic() + delay > deadline:
                        raise OfflineError("No internet connection, so the model could not be reached") from None
                    delay = min(delay * 2, 8)
                cancelled.wait(wait)
                if cancelled.is_set():
                    raise AdmissionError("Provider adapter stopped before request was sent")

    def close(self):
        self.cancelled.set()
        self.client.close()


def provider_admission(endpoint):
    from .native_profiles import state_path
    # Same account/host shares capacity across models, profiles and processes.
    from urllib.parse import urlsplit
    identity = hashlib.sha256((urlsplit(endpoint.base_url).netloc.lower() + "\0" + endpoint.api_key).encode()).hexdigest()
    return ProviderAdmission(state_path().parent / "native-provider-admission.sqlite", identity)
