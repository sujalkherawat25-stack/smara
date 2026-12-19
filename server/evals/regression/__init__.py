"""Regression safety net: real conversations, real model, throwaway everything else.

  scenarios.py  what people really ask (made-up data) and what must keep working
  checks.py     the checks, on what happened (database, files, messages), not on what the model claims
  fakes.py      the channel, web, memory and model pipe stand-ins
  run.py        runs the scenarios; compare.py tells a regression (passed before, fails now) from an old failure
  bridge.py     answers model calls from inside the live app container, so the key never leaves it

Before a release that touches the prompt, the agent loop, tools or the model settings, on the server:
  bash deploy/regression.sh up
  bash deploy/regression.sh run live          # the code that is live now
  bash deploy/regression.sh run <code dir>    # the release candidate (an unpacked release tarball)
  bash deploy/regression.sh compare
  bash deploy/regression.sh down
"""
