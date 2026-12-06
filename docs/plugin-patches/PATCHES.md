# Plugin patch set (overlay) — probe + VNC lane + VNC auth

Date: 2026-12-06. Overlay: `/srv/educoder-live/plugin-patched/`
(full copy of `@forst/dsh-educoder` 0.2.10, 30 files).
Pristine source (never patched in place):
`/srv/educoder-preview/stage-runtime/node_modules/@forst/dsh-educoder/`
(the fixture preview shares the same stage-runtime — do NOT patch it).
Pristine sha256: `docs/plugin-patches/pristine.sha256` (30 files).
Full diff: `docs/plugin-patches/plugin-probe-vnc.patch` (405 lines,
6 files). Tools diff (vnc_client.mjs only):
`docs/plugin-patches/vnc-tools-auth.patch` (74 lines).

## How the overlay is mounted

`launch-live.sh` mounts the overlay after the `/runtime` mount:
`--volume /srv/educoder-live/plugin-patched:/runtime/node_modules/@forst/dsh-educoder:ro`
(more specific mount wins). The patched dir must contain the COMPLETE
plugin (it shadows the whole package dir). Version stays 0.2.10.
`cli-workspace.js` resolves its `cli/` source relative to the plugin
location, so the workspace CLI auto-syncs the new commands on the
next task run.

## Files patched (plugin)

| File | Change |
|---|---|
| `cli/lib/transport.mjs` | `submitProbeChoices` (probe + harvest + final, budget check), `publishedChoiceKey`, `harvestChoiceKey`, `probeChoiceBudget`, `probeChoiceAnswers`, `postChoiceAnswers`; `choicePublishedKey` on normalizeTask; `getVncInfo` (noVNC link validation); `getVncPassword` + `redactVncLink` + `fetchVncStart` (VNC auth redesign); `graphicalEnvironment`; `probe_budget` error message |
| `cli/lib/commands.mjs` | `probe-choices`, `vnc-info`, `vnc-password` (raw password only, pipe-only); answers-key line in `formatEvaluationResult` |
| `agent.js` | Choice probe exception (one `probe-choices` call = probe + final); VNC section (tools + stdin password pipe + password discipline + real server facts [19,2], RFB 3.8) |
| `worker.js` | `vncLane` branch (kind 'vnc'); passes `choicePublishedKey`, `probeAvailable` to runAgent |
| `service.js` | allocate validates/carries `lane` ('vnc') and `probe` (boolean) |
| `scheduler.js` | `normalizeTarget` keeps `lane`/`probe`; re-allocate fix: terminal existing tasks (passed/cancelled) no longer block a fresh allocate |

## Files patched (tools, outside the plugin)

| File | Change |
|---|---|
| `/srv/educoder-live/workspace/EduCoder/tools/vnc_client.mjs` (+ reference copy in `docs/`) | RFB version parsed as major/minor ints; fail-fast when VNC-Auth is required but no password is available; password via stdin when the config has none; `open()` derives the ws URL from `link_url` when `cfg.ws` is missing (`wsFromLink`). Known divergence: the live copy's `loadConfig` reads the password from the link_url param; the docs reference reads `cfg.password`. Both converge on stdin. |

## Fixture tests

- `docs/plugin-patches/test_plugin_probe_vnc.mjs`: 10/10 PASS (host node).
- `docs/plugin-patches/test_vnc_handshake.mjs`: 4/4 PASS in-container
  (3 + 1 stdin; fake WebSocket, real byte sequence: version 003.008,
  security list [19,2], challenge, SecurityResult 0, ServerInit
  1024x768). Run in-container with
  `VNC_CLIENT_PATH=/workspace/EduCoder/tools/vnc_client.mjs`;
  stdin must be redirected (`< /dev/null` for tests 1–3,
  `printf 'testpw123' | ... --stdin-password` for test 4).

## Rollback

1. Remove the overlay mount line from `launch-live.sh`
   (the `--volume /srv/educoder-live/plugin-patched:...` line).
2. Restart the live container (`sudo nohup /srv/educoder-live/launch-live.sh`).
3. The pristine plugin loads from stage-runtime; VNC lane + probe
   revert to stock 0.2.10 behavior (manual graphical tasks,
   single submit-choices). The pilot-side `kind` column and queue
   flags stay but are inert without the plugin flags.
4. To revert only the tools client: copy
   `tools/vnc_client.mjs.before-vnc-auth-20261206` back over
   `tools/vnc_client.mjs` (no restart needed; the agent loads it
   fresh on each invocation).

## Backups

- Plugin files: `*.before-vnc-auth-20261206` next to each patched
  file in the overlay (transport.mjs, commands.mjs, agent.js).
- Tools client: `vnc_client.mjs.before-vnc-auth-20261206` in the
  tools dir and in `docs/`.
- `launch-live.sh.before-plugin-overlay-20261206`,
  `launch-live.sh.before-bridge`, `start-live.sh.before-bridge`,
  `start-live.sh.before-native-check-20261206`,
  `launch-live.sh.before-dns-ensure-20261206`.
