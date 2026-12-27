"""Runs INSIDE the live app container, started by deploy/regression.sh: answers the regression run's model calls.

    docker exec -i smara_app python -u -c "import base64;LLMSRC=base64.b64decode('...');exec(base64.b64decode('...'))"

LLMSRC is the src/loop/llm.py of the code under test, so the effort and token settings that reach the provider are that
code's own. Reads one JSON request per line on stdin and writes '@@' + JSON per answer on stdout. It opens no database,
sends no message and changes nothing; the model key stays in this container. One call at a time and a low rate, so real
users keep the quota.
"""
import asyncio
import json
import sys
import time
import types

from src.config import load_settings

mod = types.ModuleType("branch_llm")
mod.__package__ = "src.loop"   # llm.py imports its neighbours relatively (from ..db import ...)
sys.modules["branch_llm"] = mod
exec(compile(LLMSRC.decode("utf-8"), "branch_llm.py", "exec"), mod.__dict__)  # noqa: F821  (LLMSRC is set by the caller)


async def main():
    s = load_settings()
    llm = mod.LLM(s.llm_base_url, s.llm_api_key, s.llm_model, s.llm_reasoning_model, agent_model=s.llm_agent_model,
                  max_concurrency=1, agent_rpm=12, fallback_model=s.llm_fallback_model, agent_burst=3,
                  fallback_on_busy=False, api_keys=s.llm_keys(), reasoning_effort=s.llm_reasoning_effort)
    loop = asyncio.get_running_loop()
    print("@@" + json.dumps({"ready": True, "agent_model": s.llm_agent_model}), flush=True)
    while True:
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        req = json.loads(line)
        started = time.monotonic()
        try:
            if req["fn"] == "chat":
                extra = {"effort": req["effort"]} if req.get("effort") else {}
                out = {"ok": await llm.chat(req["messages"], req["tools"], allow_fallback=req["allow_fallback"], **extra)}
            else:
                extra = {"purpose": req["purpose"]} if req.get("purpose") else {}
                out = {"ok": await llm.json(req["system"], req["user"], escalate=req["escalate"], **extra)}
        except Exception as e:
            out = {"err": f"{type(e).__name__}: {str(e)[:500]}"}
        out["secs"] = round(time.monotonic() - started, 2)
        print("@@" + json.dumps(out), flush=True)
    await llm.aclose()


asyncio.run(main())
