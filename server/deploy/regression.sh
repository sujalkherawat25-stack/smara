#!/usr/bin/env bash
# Sealed-off regression run on the production host, before a release. Real model, throwaway everything else.
#   bash deploy/regression.sh up                      # a throwaway database and code sandbox (smara_reg_*)
#       SANDBOX_IMAGE=<image> bash deploy/regression.sh up   # when the candidate changes the sandbox image (build it first, under its own tag)
#   bash deploy/regression.sh prepare <tarball>       # unpack a release candidate (the same tarball release.sh takes)
#   bash deploy/regression.sh run live [only]         # the scenarios against the code that is live now
#   bash deploy/regression.sh run candidate [only]    # the same scenarios against the candidate
#   bash deploy/regression.sh compare                 # regressions = passed live, fail on the candidate (exit 1)
#   bash deploy/regression.sh down                    # removes every smara_reg_* thing; the reports stay in $WORK/out
# Both runs use the CANDIDATE's scenarios (evals/regression), so a new scenario is tried on the live code too.
# Creates only smara_reg_* containers, network and volume. Never starts, stops or changes a live container, volume,
# network or database. Model calls go through a pipe to `docker exec -i smara_app` (evals/regression/bridge.py), so the
# model key and channel tokens never enter the test container; that uses the live key's quota, one call at a time.
set -euo pipefail
WORK=${REGRESSION_DIR:-/tmp/smara_reg}
mkdir -p "$WORK/out" && chmod 777 "$WORK/out"
cd "$WORK"
TAG=$(docker inspect -f '{{.Config.Image}}' smara_app | cut -d: -f2)
case "${1:-}" in
up)
  docker network create --internal smara_reg_net >/dev/null
  docker volume create smara_reg_jobs >/dev/null
  PW=$(openssl rand -hex 16); (umask 077; printf '%s' "$PW" > db.pw)
  docker run -d --name smara_reg_pg --network smara_reg_net --tmpfs /var/lib/postgresql/data --memory 512m \
    -e POSTGRES_PASSWORD="$PW" postgres:16-alpine >/dev/null
  # the code sandbox: the live one's flags, no network, its own jobs volume
  docker run -d --name smara_reg_sb --network none --read-only --tmpfs /tmp:size=1g,mode=1777 --cap-drop ALL \
    --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add SETGID --cap-add SETUID --security-opt no-new-privileges:true \
    --pids-limit 512 --memory 2g -v smara_reg_jobs:/jobs "${SANDBOX_IMAGE:-smara-sandbox:$TAG}" python -u runner.py >/dev/null
  for i in $(seq 1 30); do docker exec smara_reg_pg pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
  echo "regression copy up (live image $TAG)" ;;
prepare)
  rm -rf candidate && mkdir candidate && tar xzf "${2:?the release tarball}" -C candidate
  [ -f candidate/evals/regression/run.py ] || { echo "the candidate has no evals/regression"; exit 1; }
  echo "candidate unpacked: $(find candidate -type f | wc -l) files" ;;
run)
  what=${2:?live or candidate}; only=${3:-}
  [ -d candidate/evals/regression ] || { echo "run 'prepare <tarball>' first: the scenarios come from the candidate"; exit 1; }
  suite=(-v "$WORK/candidate/evals:/app/evals:ro" -v "$WORK/candidate/docs:/app/docs:ro")
  if [ "$what" = live ]; then
    code=()
    LLMSRC=$(docker exec smara_app cat /app/src/loop/llm.py | base64 -w0)
  elif [ "$what" = candidate ]; then
    c="$WORK/candidate"
    code=(-v "$c/src:/app/src:ro" -v "$c/bridge:/app/bridge:ro" -v "$c/skills:/app/skills:ro" -v "$c/migrations:/app/migrations:ro"
          -v "$c/sandbox:/app/sandbox:ro" -v "$c/assets:/app/assets:ro")
    LLMSRC=$(base64 -w0 "$c/src/loop/llm.py")
  else
    echo "run live or run candidate"; exit 1
  fi
  BRIDGE=$(base64 -w0 candidate/evals/regression/bridge.py)
  rm -f to_model from_model && mkfifo to_model from_model
  # both sides open the to-model pipe first, so neither waits for the other forever
  docker exec -i smara_app python -u -c "import base64;LLMSRC=base64.b64decode('$LLMSRC');exec(base64.b64decode('$BRIDGE'))" \
    < to_model > from_model 2> "out/bridge-$what.err" &
  status=0
  timeout 10800 docker run --rm -i --name smara_reg_run --network smara_reg_net --memory 1500m --cpus 1 \
    "${suite[@]}" "${code[@]}" -v smara_reg_jobs:/jobs -v "$WORK/out:/out" -e PYTHONPATH=/app \
    -e REGRESSION_DB_URL="postgresql://postgres:$(cat db.pw)@smara_reg_pg:5432/postgres" \
    "smara-app:$TAG" python -u -m evals.regression.run --model pipe --sandbox container --jobs /jobs --out "/out/$what.json" \
    --only "$only" > to_model < from_model 2> "out/$what.log" || status=$?
  wait || true
  tail -n 40 "out/$what.log"
  exit $status ;;
compare)
  PYTHONPATH="$WORK/candidate" python3 -m evals.regression.compare out/live.json out/candidate.json ;;
down)
  docker rm -f smara_reg_run smara_reg_pg smara_reg_sb >/dev/null 2>&1 || true
  docker network rm smara_reg_net >/dev/null 2>&1 || true
  docker volume rm smara_reg_jobs >/dev/null 2>&1 || true
  rm -f db.pw to_model from_model
  left=$(docker ps -a --format '{{.Names}}' | grep -c '^smara_reg_' || true)
  echo "removed; smara_reg containers left: $left; reports kept in $WORK/out" ;;
*)
  sed -n '2,13p' "$0"; exit 1 ;;
esac
