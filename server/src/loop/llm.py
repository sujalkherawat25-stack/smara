"""Thin OpenAI-compatible client. `model` for quick extraction, `agent_model` for
the tool loop, `escalate=True` switches extraction to the reasoning model.

Rate limits (429) and provider hiccups (5xx, timeouts) are retried with
exponential backoff, honouring Retry-After, so a burst of traffic slows a
reply down instead of failing it.
"""
import asyncio
import json
import logging
import random
import re
import time
from contextvars import ContextVar

import httpx

from ..db import clean_text

log = logging.getLogger(__name__)
RETRY_STATUS = {429, 500, 502, 503, 504}
# Whose allowance a model call counts against: (tenant id, agent session id or None). Set where work for an account starts
# (an owner or customer message, an agent run); calls made with nothing set are logged, not counted.
METER_FOR: ContextVar[tuple[str, str | None] | None] = ContextVar("smara_meter_for", default=None)


def sendable(body: dict) -> dict:
    """The same request with any half emoji replaced. Page text cut in the middle of one cannot be encoded, and the whole call failed."""
    text = json.dumps(body, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return json.loads(clean_text(text))
    return body


def usage_of(body: dict, model: str, effort: str = "") -> dict:
    """What a call used, in the shape llm_usage keeps. cached is the part of the prompt the provider served from its cache (0
    when it does not say); finish is why it stopped (stop, tool_calls, length)."""
    u = body.get("usage") or {}
    details = u.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    try:
        finish = str(body["choices"][0].get("finish_reason") or "")
    except (KeyError, IndexError, TypeError, AttributeError):
        finish = ""
    return {"model": model, "prompt": int(u.get("prompt_tokens") or 0), "completion": int(u.get("completion_tokens") or 0),
            "total": int(u.get("total_tokens") or 0), "cached": int(cached or u.get("prompt_cache_hit_tokens") or 0),
            "finish": finish, "effort": effort or ""}


_XML_PAIR = re.compile(r"\s*</arg_value>\s*<arg_key>(.*?)</arg_key>\s*<arg_value>", re.S)
_XML_ARGS = re.compile(r"<arg_key>(.*?)</arg_key>\s*<arg_value>(.*?)(?:</arg_value>|$)", re.S)


def repair_args(raw: str | None) -> str | None:
    """Some models (GLM) sometimes leak their native XML tool-call format into the JSON arguments, e.g.
    {"obligation_id": "abc</arg_value><arg_key>party_id</arg_key><arg_value>def"}. That made the tool reject a correct id
    ('unknown obligation_id'). Split such values back into separate keys; anything clean is returned unchanged."""
    if not raw or "arg_" not in raw:
        return raw
    try:
        args = json.loads(raw)
    except ValueError:
        pairs = _XML_ARGS.findall(raw)
        return json.dumps({k.strip(): v.strip() for k, v in pairs}, ensure_ascii=False) if pairs else raw
    if not isinstance(args, dict):
        return raw
    out: dict = {}
    for k, v in args.items():
        if isinstance(v, str) and ("<arg_key>" in v or "</arg_value>" in v):
            parts = _XML_PAIR.split(v)                    # [value, key2, value2, key3, value3, ...]
            out.setdefault(k, parts[0].replace("</arg_value>", "").strip())
            for k2, v2 in zip(parts[1::2], parts[2::2]):
                out.setdefault(k2.strip(), v2.replace("</arg_value>", "").strip())
        else:
            out[k] = v                                     # an explicit key always wins over a leaked one
    return json.dumps(out, ensure_ascii=False)


def repair_call(call: dict) -> dict:
    fn = call.get("function") or {}
    fixed = repair_args(fn.get("arguments"))
    if fixed == fn.get("arguments"):
        return call
    log.info("repaired leaked XML in the arguments of %s", fn.get("name"))
    return {**call, "function": {**fn, "arguments": fixed}}


class RateLimited(Exception):
    """The provider kept answering 429/5xx for longer than we are willing to wait."""


def _retry_after(resp: httpx.Response, default: float) -> float:
    ra = resp.headers.get("retry-after", "")
    return float(ra) if ra.replace(".", "", 1).isdigit() else default


class Bucket:
    """Token bucket: `burst` calls at once, then `rpm` per minute. Paces us under the provider's limit
    instead of spending the budget on rejected requests."""

    def __init__(self, rpm: float, burst: int = 4):
        self.rate, self.cap, self.tokens, self.at = rpm / 60.0, float(burst), float(burst), time.monotonic()
        self._lock = asyncio.Lock()

    def wait_needed(self) -> float:
        """Seconds until a call could go out right now (0 = immediately)."""
        if self.rate <= 0:
            return 0.0
        have = min(self.cap, self.tokens + (time.monotonic() - self.at) * self.rate)
        return 0.0 if have >= 1 else (1 - have) / self.rate

    async def take(self) -> None:
        if self.rate <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            self.tokens = min(self.cap, self.tokens + (now - self.at) * self.rate)
            self.at = now
            if self.tokens < 1:
                await asyncio.sleep((1 - self.tokens) / self.rate)
                self.tokens, self.at = 0.0, time.monotonic()
            else:
                self.tokens -= 1


COOLDOWN_DEFAULT_S = 3.0      # a 429 without Retry-After cools that key briefly, and only when another key can take over


class AdaptiveSlots:
    """How many model calls may be in flight at once. It starts at `ceiling` (LLM_MAX_CONCURRENCY). When the provider answers
    429 the allowance drops by 30% (never below `floor`; refusals within CUT_GAP_S of each other count as one signal, so a burst
    of refusals is one cut, not a collapse). Every success gives back a little, up to the ceiling. The service so finds the
    provider's real limit by itself and backs off while it is crowded, instead of hammering it (a refused call costs a wait,
    a retry and a share of the limit) or sitting at a fixed number that is wrong the day the plan or the neighbours change."""
    CUT, GAIN, CUT_GAP_S = 0.7, 0.1, 1.5

    def __init__(self, ceiling: int, floor: int = 2):
        self.ceiling = max(1, int(ceiling))
        self.floor = min(max(1, floor), self.ceiling)
        self.limit = float(self.ceiling)
        self.inflight = 0
        self.cuts = 0
        self._cut_at = float("-inf")
        self._cond = asyncio.Condition()

    async def acquire(self) -> None:
        async with self._cond:
            await self._cond.wait_for(lambda: self.inflight < int(self.limit))
            self.inflight += 1

    async def release(self, *, limited: bool = False, ok: bool = False) -> None:
        async with self._cond:
            self.inflight -= 1
            now = time.monotonic()
            if limited:
                if now - self._cut_at >= self.CUT_GAP_S:
                    self.limit, self._cut_at = max(float(self.floor), self.limit * self.CUT), now
                    self.cuts += 1
            elif ok:
                self.limit = min(float(self.ceiling), self.limit + self.GAIN)
            self._cond.notify_all()


class _Key:
    """One provider API key with its own HTTP client and pacing bucket. Logs call it key#N, never the key itself."""

    def __init__(self, n: int, http: httpx.AsyncClient, rpm: float, burst: int = 4):
        self.name = f"key#{n}"
        self.http = http
        self.bucket = Bucket(rpm, burst) if rpm else None
        self.cool_until = 0.0          # monotonic time before which this key is not used (after a 429)
        self.used_seq = 0              # picks go to the least recently used key when two are equally free


def effort_args(model: str, effort: str) -> dict:
    """How to ask a reasoning model to think less. Measured on the provider in use (same hard prompt): glm5.3 at its default spends
    6,600 tokens and 36 s, with a low effort 1,200 tokens and 8 s; on a larger task the default ran past 24,000 tokens of thinking three
    times in a row (17 minutes for one answer). deepseek takes `thinking: disabled` instead. "" leaves the default.
    "high" and "max" ask glm to think more: law, audit and accounting turns use "max" (see agent_loop.careful); on the same asset-or-
    liability question glm5.3 answered wrong at "low" (0 thinking tokens) and right at "max" (~1,000 tokens, 6 s). Other models keep
    their default for those. "medium" (a step after something went wrong, or the plan for a long request) is not a level glm takes:
    the provider answers 400 "'reasoning_effort' must be one of low, high, max" (checked 3 Dec 2026), so glm gets the next level up,
    "high"; other models treat it as "low", since their default can think for minutes."""
    m = (model or "").lower()
    if effort == "medium":
        effort = "high" if m.startswith("glm") else "low"
    if effort in ("high", "max"):
        return {"reasoning_effort": effort} if m.startswith("glm") else {}
    if effort != "low":
        return {}
    if m.startswith("glm"):
        return {"reasoning_effort": "low"}
    if m.startswith("deepseek"):
        return {"thinking": {"type": "disabled"}}
    return {}


class LLM:
    def __init__(self, base_url: str, api_key: str, model: str, reasoning_model: str = "",
                 client: httpx.AsyncClient | None = None, agent_model: str = "",
                 max_retries: int = 8, max_backoff_s: float = 20.0, max_concurrency: int = 4,
                 agent_rpm: float = 0, fallback_model: str = "", max_wait_s: float = 90.0,
                 fallback_after_s: float = 8.0, api_keys: list[str] | None = None, agent_burst: int = 4,
                 fallback_on_busy: bool = True, max_tokens: int = 8192, reasoning_effort: str = ""):
        self.enabled = bool(base_url)
        # The provider's own default output limit is 2048 tokens. A reasoning model (glm5.3) spends all of it thinking about a
        # spreadsheet task and returns an empty answer (finish_reason=length), so the limit is set here, not left to the default.
        self.max_tokens = max_tokens
        self.effort = (reasoning_effort or "").strip().lower()      # "low" asks the agent model to think less (see effort_args)
        self._model, self._reasoning = model, reasoning_model or model
        self.agent_model = agent_model or model     # the tool loop can run on a stronger model than extraction
        self.last_usage: dict = {}
        self.fallback_model, self.max_wait_s, self.fallback_after_s = fallback_model, max_wait_s, fallback_after_s
        # A spare model on the SAME key shares the key's request quota (measured on the provider in use: both models together
        # got no more calls per minute than one), so "the main model is busy, use the spare" only moves a call to a weaker
        # model without making room. Set fallback_on_busy False to keep the spare for real failures (errors, timeouts, 429 storms).
        self.fallback_on_busy = fallback_on_busy
        self.stats = {"calls": 0, "retries": 0, "fallbacks": 0, "rate_limited": 0}
        self.meter = None           # async (tenant_id, session_id, usage) -> None, set by the app: counts the JSON calls
        self.max_retries, self.max_backoff_s = max_retries, max_backoff_s
        # Bursts queue here instead of colliding with the provider's rate limit (shared with MemoryOS)
        self._slots = AdaptiveSlots(max_concurrency)
        # A pool of keys: each key has its own rate budget, so N keys serve roughly N times the calls per minute.
        keys = [k.strip() for k in (api_keys or []) if k and k.strip()] or [api_key or ""]
        self._seq = 0
        self._keys: list[_Key] = []
        for i, key in enumerate(keys, start=1):
            http = client or httpx.AsyncClient(
                base_url=base_url, headers={"Authorization": f"Bearer {key}"}, timeout=150)   # glm5.3 can think for 60+ s
            self._keys.append(_Key(i, http, agent_rpm, agent_burst))
        if len(self._keys) > 1:
            log.info("LLM key pool: %d keys", len(self._keys))

    def _pick(self, paced: bool) -> _Key:
        """The key that can take a call soonest: not cooling after a 429, least wait on its bucket, least recently used."""
        now = time.monotonic()

        def ready_in(k: _Key) -> float:
            return max(0.0, k.cool_until - now, k.bucket.wait_needed() if paced and k.bucket else 0.0)

        key = min(self._keys, key=lambda k: (ready_in(k), k.used_seq))
        self._seq += 1
        key.used_seq = self._seq
        return key

    def _best_wait(self) -> float:
        """Seconds until the least busy key can pace another agent call (0 = now). Cooldowns are not counted here."""
        waits = [k.bucket.wait_needed() for k in self._keys if k.bucket]
        return min(waits) if waits else 0.0

    async def _post(self, body: dict, max_wait: float | None = None, paced: bool = False) -> dict:
        deadline = time.monotonic() + (max_wait if max_wait is not None else self.max_wait_s)
        self.stats["calls"] += 1
        body = sendable(body)
        for attempt in range(self.max_retries + 1):
            key = self._pick(paced)
            if paced and key.bucket:
                await key.bucket.take()
            resp = None
            await self._slots.acquire()
            limited = ok = False
            try:
                resp = await key.http.post("/chat/completions", json=body)
                limited, ok = resp.status_code == 429, resp.status_code < 400
            except (httpx.TimeoutException, httpx.TransportError):
                if attempt == self.max_retries:
                    raise
            finally:
                await self._slots.release(limited=limited, ok=ok)
            if resp is not None and resp.status_code not in RETRY_STATUS:
                resp.raise_for_status()
                return resp.json()
            if resp is not None and resp.status_code == 429:
                self.stats["rate_limited"] += 1
                # Only a Retry-After the provider sent holds up a lone key; with several keys a short default cooldown moves
                # the traffic to the others. The slot allowance above is what slows a single key down.
                key.cool_until = time.monotonic() + _retry_after(resp, COOLDOWN_DEFAULT_S if len(self._keys) > 1 else 0.0)
                log.warning("LLM 429 on %s; cooling it for %.0fs", key.name, key.cool_until - time.monotonic())
            if attempt == self.max_retries or time.monotonic() > deadline:
                if resp is None:
                    raise RateLimited("provider timed out")
                if resp.status_code in (429, 503):
                    raise RateLimited(f"provider kept returning {resp.status_code}")
                resp.raise_for_status()
            self.stats["retries"] += 1
            if resp is not None and resp.status_code == 429 and any(
                    k is not key and k.cool_until <= time.monotonic() for k in self._keys):
                continue                                   # another key is free: retry on it straight away
            wait = min(self.max_backoff_s, 2 ** attempt + random.random())
            if resp is not None and (ra := resp.headers.get("retry-after", "")).replace(".", "", 1).isdigit():
                wait = min(self.max_backoff_s, float(ra))
            log.warning("LLM %s on %s, retrying in %.1fs (attempt %d)",
                        resp.status_code if resp is not None else "timeout", key.name, wait, attempt + 1)
            await asyncio.sleep(wait)
        raise RuntimeError("unreachable")

    async def json(self, system: str, user: str | list, *, escalate: bool = False, purpose: str = "") -> dict:
        """Chat completion constrained to a JSON object. `user` may be multimodal parts."""
        model = self._reasoning if escalate else self._model
        req = {
            "model": model,
            "temperature": 0,
            "max_tokens": 4096,                      # the provider's default (2048) cut a thinking model's JSON in half
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            **({} if escalate else effort_args(model, "low")),       # extraction is a short, structured job: no long thinking
        }
        body = await self._post(req)
        await self.count({**usage_of(body, model, "" if escalate else "low"), "caller": purpose or "json"})
        return json.loads(body["choices"][0]["message"]["content"])

    async def count(self, usage: dict) -> None:
        """Record a call that its caller does not record itself (the JSON calls: triage, claim checks, reading bills and
        messages) against the account in METER_FOR. Best effort: metering never fails the call."""
        who = METER_FOR.get()
        if self.meter is None or not usage.get("total"):
            return
        if who is None:
            log.info("model call not counted against any account: %s, %s tokens", usage.get("model"), usage.get("total"))
            return
        try:
            await self.meter(who[0], who[1], usage)
        except Exception:
            log.warning("could not count a model call", exc_info=True)

    async def look(self, system: str, parts: list) -> dict:
        """One reply in plain words from the quick model, which takes pictures. Used to read a picture for a model that cannot."""
        body = await self._post_roomy({"model": self._model, "temperature": 0, "max_tokens": 4096,
                                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": parts}],
                                       **effort_args(self._model, "low")})
        return self._reply(body, self._model, "low")

    async def picture(self, model: str, messages: list, max_tokens: int = 600) -> dict:
        """One plain reply from a named picture model of the same provider (Gemma 4: Smara for Windows finding a button on a
        screenshot). No tools, no thinking setting."""
        body = await self._post({"model": model, "temperature": 0, "max_tokens": max_tokens, "messages": messages})
        return self._reply(body, model)

    async def chat(self, messages: list[dict], tools: list[dict], allow_fallback: bool = True, effort: str | None = None) -> dict:
        """One agent step: returns the assistant message (content and/or tool_calls). `effort` overrides the configured reasoning
        effort for this step ("max" for law and accounting); thinking more needs more room, so max_tokens is raised with it."""
        level = (effort or self.effort or "").lower()
        room = max(self.max_tokens, 16000) if level in ("high", "max") else max(self.max_tokens, 12000) if level == "medium" \
            else self.max_tokens

        def make(model: str) -> dict:
            r = {"model": model, "temperature": 0, "messages": messages, "max_tokens": room, **effort_args(model, level)}
            if tools:
                r.update(tools=tools, tool_choice="auto")
            return r
        req = make(self.agent_model)
        fb = bool(self.fallback_model) and self.fallback_model != self.agent_model and allow_fallback
        if any(k.bucket for k in self._keys):
            if fb and self.fallback_on_busy and self._best_wait() > self.fallback_after_s / 2:
                self.stats["fallbacks"] += 1                    # the main model is busy: do not queue, use the spare one
                body = await self._post_roomy(make(self.fallback_model))
                return self._reply(body, self.fallback_model, level)
        try:
            # with a fallback model, do not queue behind a rate limit for long: switch after a few seconds
            body = await self._post_roomy(req, max_wait=self.fallback_after_s if fb else None, paced=True)
        except RateLimited:
            if not fb:
                raise
            log.warning("agent model %s is rate limited; answering this step with %s", self.agent_model, self.fallback_model)
            self.stats["fallbacks"] += 1
            body = await self._post_roomy(make(self.fallback_model))
            return self._reply(body, self.fallback_model, level)
        msg = self._reply(body, self.agent_model, level)
        if fb and not msg.get("tool_calls") and not (msg.get("content") or "").strip():
            # still nothing to show after the roomier retry: the model is lost in its own thinking. The owner must not wait minutes for
            # that, so this step goes to the spare model.
            log.warning("agent model %s gave an empty answer twice; answering this step with %s", self.agent_model, self.fallback_model)
            self.stats["fallbacks"] += 1
            body = await self._post_roomy(make(self.fallback_model))
            return self._reply(body, self.fallback_model, level)
        return msg

    async def _post_roomy(self, req: dict, **kw) -> dict:
        """_post, and when the model ran out of tokens while thinking (nothing to show), once more with three times the room.
        A provider that refuses the thinking setting (a level it does not take) gets the step again without it: how hard to think
        is a preference, and must never fail the owner's request."""
        try:
            body = await self._post(req, **kw)
        except httpx.HTTPStatusError as e:
            setting = [k for k in ("reasoning_effort", "thinking") if k in req]
            if e.response.status_code != 400 or not setting or not any(k in e.response.text for k in setting):
                raise
            log.warning("%s refused %s; asking again without it", req.get("model"), {k: req[k] for k in setting})
            req = {k: v for k, v in req.items() if k not in setting}
            body = await self._post(req, **kw)
        try:
            ch = body["choices"][0]
            cut = ch.get("finish_reason") == "length" and not ch["message"].get("tool_calls") and not (ch["message"].get("content") or "").strip()
        except (KeyError, IndexError, TypeError, AttributeError):
            cut = False
        if cut and req.get("max_tokens"):
            log.warning("%s used all %s tokens thinking; asking again with more room", req.get("model"), req["max_tokens"])
            self.stats["roomier"] = self.stats.get("roomier", 0) + 1
            body = await self._post({**req, "max_tokens": min(req["max_tokens"] * 3, 32000)}, **kw)
        return body

    def _reply(self, body: dict, model: str, effort: str = "") -> dict:
        self.last_usage = body.get("usage") or {}
        choice = body["choices"][0]
        msg = dict(choice["message"])
        if not msg.get("tool_calls") and not (msg.get("content") or "").strip():
            u = body.get("usage") or {}
            log.warning("empty reply from %s: finish=%s reasoning=%d chars completion_tokens=%s prompt_tokens=%s",
                        model, choice.get("finish_reason"), len(msg.get("reasoning_content") or ""),
                        u.get("completion_tokens"), u.get("prompt_tokens"))
        if msg.get("tool_calls"):
            msg["tool_calls"] = [repair_call(c) for c in msg["tool_calls"]]
        msg["_usage"] = usage_of(body, model, effort)
        return msg

    async def aclose(self) -> None:
        for k in self._keys:
            await k.http.aclose()
