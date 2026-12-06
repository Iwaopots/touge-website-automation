#!/bin/sh
# Live DSH instance for EduCoder (real accounts). Mirrors /srv/educoder-preview/start-fixture.sh
# minus the fixture API server and fixture-model patch. Secrets come from container env
# (injected by launch-live.sh from /etc/touge-collab-live/live.env); this file holds none.
set -eu
umask 077
cd /workspace
export PATH=/runtime/node_modules/.bin:$PATH
export HOME=/preview DSH_HOME=/preview/.dsh DSH_TELEMETRY_DISABLED=1 DSH_DESKTOP_ENABLED=0 DSH_BROWSER_USE_ENABLED=0
export DSH_EDUCODER_DEDICATED=1
: "${DEEPSEEK_API_KEY:?missing DEEPSEEK_API_KEY}"
: "${DSH_EDUCODER_LIVE_ACCOUNTS:?missing DSH_EDUCODER_LIVE_ACCOUNTS}"
profile="$DSH_HOME/profiles/web"
if [ ! -f "$profile/package.json" ]; then dsh web --dump-default-config >/dev/null; fi
if [ ! -e "$profile/node_modules" ]; then ln -s /runtime/node_modules "$profile/node_modules"; fi
node - "$profile/package.json" <<'JS'
const fs = require('node:fs');
const f = process.argv[2];
const p = JSON.parse(fs.readFileSync(f,'utf8'));
if (!Array.isArray(p.dsh?.profile?.bundles)) process.exit(3);
const n='@forst/dsh-educoder';
p.dependencies={...p.dependencies,[n]:'0.2.10'};
if (!p.dsh.profile.bundles.includes(n)) p.dsh.profile.bundles.push(n);
fs.writeFileSync(f,JSON.stringify(p,null,2)+'\n');
JS
dsh web --patch /repo/deploy/educoder/workspace.patch.yml --patch /repo/deploy/educoder/credential-boundary.patch.yml --patch /live-model.patch.yml --dump-config | grep -E '^[- ]+id: .*educoder' | grep -q 'educoder-credential-boundary'
# Fail fast if the effective model baseURL is not the native relay path.
# /v1 only accepts educoder_* tools, but the DSH agent sends native tools
# (bash/read/...), which the relay rejects with 400. (a25 round.)
dsh web --patch /repo/deploy/educoder/workspace.patch.yml --patch /repo/deploy/educoder/credential-boundary.patch.yml --patch /live-model.patch.yml --dump-config | grep -q '10.1.0.11:13090/native/v1' || { echo 'model baseURL is not /native/v1; refusing to start'; exit 5; }
node -e 'const net=require("node:net");process.umask(0o077);net.createServer(c=>{const up=net.connect(3080,"127.0.0.1");c.on("error",()=>up.destroy());up.on("error",()=>c.destroy());c.on("close",()=>up.destroy());up.on("close",()=>c.destroy());c.pipe(up).pipe(c);}).listen("/preview/stable-panel.sock");' &
dsh web --patch /repo/deploy/educoder/workspace.patch.yml --patch /repo/deploy/educoder/credential-boundary.patch.yml --patch /live-model.patch.yml --port 3080 --no-open
