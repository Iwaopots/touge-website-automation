#!/bin/sh
# Launch the live educoder DSH container (root only). Reads /etc/touge-collab-live/live.env
# (root 0600), validates it with check-live, then runs podman as dshsandbox with the values
# as container env. Never prints values. Usage: sudo /srv/educoder-live/launch-live.sh
set -eu
cd /tmp  # inner sudo switches to dshsandbox, which cannot chdir into the caller home dir
ENV_FILE=/etc/touge-collab-live/live.env
[ -f "$ENV_FILE" ] || { echo "live.env missing: $ENV_FILE"; exit 3; }
/opt/touge-collab-live/check-live --env-file "$ENV_FILE" || { echo "check-live failed"; exit 4; }
set -a
. "$ENV_FILE"
set +a
export DSH_EDUCODER_LIVE_TASKS=1 DSH_EDUCODER_READONLY_TASKS=0 DSH_EDUCODER_WORKSPACE_DIR=/workspace/EduCoder DSH_EDUCODER_BROWSER_INSPECTION=1
export DSH_EDUCODER_PROVIDER="${DSH_EDUCODER_TASK_PROVIDER:-deepseek-official}" DSH_EDUCODER_MODEL="${DSH_EDUCODER_TASK_MODEL:-deepseek-flash}"
systemctl start touge-relay-bridge.service || true
# Ensure the educoder-live podman network exists with DNS disabled.
# This host's podman 4.9.3 has no aardvark-dns: a dns_enabled network makes
# podman write the gateway (10.89.0.1) as nameserver and silently ignore
# --dns, which broke plugin platform access in the a25 round (DNS
# EAI_AGAIN). Same subnet/gateway as the bridge allowlist expects.
_podman="sudo -n -H -u dshsandbox env XDG_RUNTIME_DIR=/run/user/$(id -u dshsandbox) podman"
if ! $_podman network inspect educoder-live 2>/dev/null | grep -q '"dns_enabled": false'; then
  $_podman rm -f educoder-live 2>/dev/null || true
  $_podman network rm -f educoder-live 2>/dev/null || true
  $_podman network create --disable-dns --subnet 10.89.0.0/24 --gateway 10.89.0.1 educoder-live
fi
exec sudo -n -H -u dshsandbox --preserve-env=DEEPSEEK_API_KEY,DSH_EDUCODER_LIVE_ACCOUNTS,DSH_EDUCODER_LIVE_TASKS,DSH_EDUCODER_READONLY_TASKS,DSH_EDUCODER_WORKSPACE_DIR,DSH_EDUCODER_BROWSER_INSPECTION,DSH_EDUCODER_PROVIDER,DSH_EDUCODER_MODEL,EDUCODER_SIGNING_ACCESS_KEY,EDUCODER_SIGNING_SECRET_KEY,DSH_GO_MODEL_TOKEN env XDG_RUNTIME_DIR=/run/user/"$(id -u dshsandbox)" \
  podman run --rm --replace --name educoder-live --pull=never --network=educoder-live --dns 223.5.5.5 \
  --tmpfs /tmp:rw,nosuid,nodev,size=256m,mode=1777 \
  --volume /srv/educoder-preview/stage-runtime:/runtime:ro \
  --volume /srv/educoder-preview/src:/repo:ro \
  --volume /srv/educoder-live/start-live.sh:/start-live.sh:ro \
  --volume /srv/educoder-live/live-model.patch.yml:/live-model.patch.yml:ro \
  --volume /srv/educoder-live/state:/preview:rw \
  --volume /srv/educoder-live/workspace:/workspace:rw \
  --env DEEPSEEK_API_KEY --env DSH_EDUCODER_LIVE_ACCOUNTS --env DSH_EDUCODER_LIVE_TASKS \
  --env DSH_EDUCODER_READONLY_TASKS --env DSH_EDUCODER_WORKSPACE_DIR --env DSH_EDUCODER_BROWSER_INSPECTION \
  --env DSH_EDUCODER_PROVIDER --env DSH_EDUCODER_MODEL \
  --env EDUCODER_SIGNING_ACCESS_KEY --env EDUCODER_SIGNING_SECRET_KEY \
  --env DSH_GO_MODEL_TOKEN \
  docker.io/library/node:24-bookworm-slim /start-live.sh
