#!/usr/bin/env bash
# Deploy a release tarball on the Oracle host (run from /home/ubuntu/smara).
#   bash deploy/release.sh /tmp/smara-src.tar.gz <version>
# Unpacks the release, backs up the DB, keeps .env, rebuilds app + sandbox, waits for health, runs the release check
# (src/release_check.py), then prunes old release images and build cache so the disk does not fill up (each app
# image is ~2 GB). The running image and the previous one are always kept for rollback. When the new version does not
# become healthy or fails the release check, the previous image is started again by itself (NO_ROLLBACK=1 turns that
# off; SKIP_RELEASE_CHECK=1 skips the check). Before a release that changes how Smara talks or works, run
# deploy/regression.sh (real conversations, live code against the candidate).
set -euo pipefail
# The tarball below replaces this file while it runs. bash then reads the new file from the old byte offset and can run
# the wrong lines (on 2026-11-11 that started the WhatsApp sidecar). So the script runs from a private copy in /tmp.
if [ -z "${RELEASE_COPY:-}" ]; then
  export RELEASE_ROOT="${RELEASE_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
  copy=$(mktemp)
  cp "$0" "$copy"
  export RELEASE_COPY=1
  exec bash "$copy" "$@"
fi
trap 'rm -f "$0"' EXIT
TARBALL=$1; VERSION=$2
cd "$RELEASE_ROOT"
# Unpack first, so the backup script that runs is the release's own (it names the renamed containers).
tar xzf "$TARBALL" && rm -f "$TARBALL"
sudo BACKUP_ROOT=/var/backups/smara bash deploy/backup.sh
# Vault master key: created once, kept outside the release tree's tracked files. Back it up offline: without it the
# shops' encrypted secrets cannot be read.
if [ ! -s secrets/vault_master_key ]; then
  (umask 077; mkdir -p secrets; python3 -c 'import os,base64; print(base64.b64encode(os.urandom(32)).decode())' > secrets/vault_master_key)
  echo "created a new vault master key in secrets/vault_master_key - back it up offline" >&2
fi
PREVIOUS=$(docker inspect -f '{{.Config.Image}}' smara_app 2>/dev/null | cut -d: -f2 || true)
export SMARA_VERSION=$VERSION
# The WhatsApp link sidecar is off unless COMPOSE_PROFILES=wa-link is set (see the compose file).
if [ "${COMPOSE_PROFILES:-}" = "wa-link" ]; then WA_SVC=smara_wa_link; else WA_SVC=; fi
docker compose --env-file .env -f deploy/docker-compose.prod.yml up -d --build smara_sandbox $WA_SVC smara_app
wait_healthy() {
  for i in $(seq 1 60); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' smara_app 2>/dev/null)" = healthy ] && return 0; sleep 3
  done
  return 1
}
# Back to the image that was running before. Its images are kept (see the prune below); .env still names it, because
# .env is only updated after the new version passed. Database migrations the new version applied stay: they only add.
roll_back() {
  if [ -z "${PREVIOUS:-}" ] || [ "$PREVIOUS" = "$VERSION" ] || [ "${NO_ROLLBACK:-}" = 1 ]; then
    echo "$1; NOT rolled back (previous: ${PREVIOUS:-none})" >&2; exit 1
  fi
  echo "$1; rolling back to $PREVIOUS" >&2
  SMARA_VERSION=$PREVIOUS docker compose --env-file .env -f deploy/docker-compose.prod.yml up -d --no-build smara_sandbox $WA_SVC smara_app
  if wait_healthy; then echo "ROLLED BACK: $PREVIOUS is running again and healthy" >&2
  else echo "ROLLBACK STARTED BUT $PREVIOUS IS NOT HEALTHY: look now" >&2; fi
  exit 1
}
wait_healthy || roll_back "app did not become healthy"
# The health page only says the app is up. The release check also builds real accounts' instructions (reads only), runs a
# sandbox job, opens the public pages and webhook, and asks the model with the full tool list (see src/release_check.py).
if [ "${SKIP_RELEASE_CHECK:-}" != 1 ]; then
  docker exec -w /app -e PYTHONPATH=/app smara_app python -m src.release_check || roll_back "the release check failed"
fi
# Record the running version in .env, so a plain `docker compose up` later (a restart, a password change) uses this
# image instead of building a "local" one or picking an older tag.
if grep -q '^SMARA_VERSION=' .env; then sed -i "s/^SMARA_VERSION=.*/SMARA_VERSION=$VERSION/" .env
else printf '\nSMARA_VERSION=%s\n' "$VERSION" >> .env; fi
# prune: keep this version and the previous one
for repo in smara-app smara-sandbox; do
  # grep -v exits 1 when nothing is left to delete; that is not a failure here (pipefail is on)
  { docker images --format '{{.Tag}}' "$repo" | grep -vxE "$VERSION|${PREVIOUS:-none}" || true; } | while read -r tag; do
    docker rmi "$repo:$tag" >/dev/null 2>&1 || true
  done
done
docker builder prune -f --keep-storage 2GB >/dev/null 2>&1 || true
docker ps --format '{{.Names}} {{.Image}} {{.Status}}' | grep smara
curl -s localhost:8090/healthz; echo
df -h / | tail -1
