#!/usr/bin/env python3
"""P1 blueforst bridge: command shapes and task mapping only.

Pure standard library. This module builds CLI argv lists and maps
task records between the panel and the blueforst queue; it never runs
anything, never touches the network and never touches a credential.

Upstream: blueforst/dsh-toolkit-educoder, DSH plugin
``@forst/dsh-educoder`` 0.2.10, verified commit
``ea777ee40010c5453047c083d7672b8288f27171`` (MIT, see
``THIRD_PARTY_NOTICES.md`` and ``licenses/dsh-toolkit-MIT.txt``).
Plugin files live under ``plugins/educoder/``: ``index.js``,
``agent.js``, ``client.js`` (EduCoder protocol client), ``worker.js``,
``scheduler.js`` (queue scheduling), ``accounts.js``,
``cli-workspace.js``, ``cli/`` (self-healing CLI) and
``skills/educoder-cli/SKILL.md``.

The one rule this bridge fixes in P1:

* the panel task store and the blueforst queue are two faces of the
  same task set -- never two queues running side by side. The real
  ``queue.sqlite`` wiring is P2; here only the mapping and the status
  table are fixed.

Three blueforst behaviours are explicitly NOT borrowed (same as the
adapter): ``pending_review`` counting as complete, a default retry
limit of 12, and image tasks scored from text alone.
"""

from __future__ import annotations

__all__ = [
    "PLUGIN_VERSION",
    "PLUGIN_COMMIT",
    "PLUGIN_FILES",
    "QUEUE_FILES",
    "PANEL_QUEUE_RULE",
    "CLI_COMMANDS",
    "STATUS_MAP",
    "build_cli_command",
    "map_blueforst_status",
    "panel_task_to_queue_task",
]

PLUGIN_VERSION = "0.2.10"
PLUGIN_COMMIT = "ea777ee40010c5453047c083d7672b8288f27171"

PLUGIN_FILES = {
    "index": "plugins/educoder/index.js",
    "agent": "plugins/educoder/agent.js",
    "client": "plugins/educoder/client.js",
    "worker": "plugins/educoder/worker.js",
    "scheduler": "plugins/educoder/scheduler.js",
    "accounts": "plugins/educoder/accounts.js",
    "cli_workspace": "plugins/educoder/cli-workspace.js",
    "cli": "plugins/educoder/cli/",
    "skill": "plugins/educoder/skills/educoder-cli/SKILL.md",
}

QUEUE_FILES = ("accounts.sqlite", "queue.sqlite")

PANEL_QUEUE_RULE = (
    "面板任务库和 blueforst 队列是同一套任务的两面，不搞两套队列各跑各的；"
    "真正的 queue.sqlite 对接在 P2 做，这里先把映射和状态定死。"
)

CLI_COMMANDS = {
    "accounts": ["./cli/educoder.mjs", "accounts"],
    "courses": ["./cli/educoder.mjs", "courses", "--account", "{account}"],
    "homeworks": ["./cli/educoder.mjs", "homeworks", "--account", "{account}",
                  "--course", "{course_id}"],
    "inspect": ["./cli/educoder.mjs", "inspect", "--account", "{account}",
                "--task", "{task_id}"],
    "read-file": ["./cli/educoder.mjs", "read-file", "--account", "{account}",
                  "--task", "{task_id}", "--path", "{path}"],
    "save-file": ["./cli/educoder.mjs", "save-file", "--account", "{account}",
                  "--task", "{task_id}", "--path", "{path}", "--file", "{file}"],
    "evaluate": ["./cli/educoder.mjs", "evaluate", "--account", "{account}",
                 "--task", "{task_id}"],
    "submit-choices": ["./cli/educoder.mjs", "submit-choices",
                       "--account", "{account}", "--task", "{task_id}",
                       "--file", "{file}"],
    "terminal": ["./cli/educoder.mjs", "terminal", "--account", "{account}",
                 "--task", "{task_id}", "--command", "{command}"],
    "browser": ["./cli/educoder.mjs", "browser", "--account", "{account}",
                "--task", "{task_id}"],
    "images": ["./cli/educoder.mjs", "images", "--account", "{account}",
               "--task", "{task_id}"],
    "doctor": ["./cli/educoder.mjs", "doctor"],
    "cli-diff": ["./cli/educoder.mjs", "cli-diff"],
    "cli-restore": ["./cli/educoder.mjs", "cli-restore"],
}

# Blueforst queue status -> panel status. The two deliberate
# divergences are fixed here: pending_review is blocked (needs a
# re-check), never complete; full is skipped, never executed.
STATUS_MAP = {
    "queued": "queued",
    "running": "running",
    "passed": "passed",
    "failed": "failed",
    "cancelled": "cancelled",
    "pending_review": "blocked",
    "full": "skipped",
    "unknown": "unknown",
    # Panel-side statuses with no blueforst counterpart; queued as-is.
    "unstarted": "unstarted",
    "partial": "partial",
}


def build_cli_command(name, **kwargs):
    """Return the blueforst CLI argv for ``name``. Builds, never runs.

    Only ``submit-choices`` is a submit form; no other submit shape
    is built here. Code submits go through ``save-file`` + ``evaluate``
    in the blueforst model. Flag shapes follow the P0 adapter's
    verified ``accounts`` / ``courses`` / ``homeworks`` / ``inspect``
    forms; the remaining commands are verified against the real CLI
    when the queue.sqlite wiring lands in P2.
    """
    if name not in CLI_COMMANDS:
        raise ValueError(f"unknown blueforst command: {name}")
    argv = []
    for part in CLI_COMMANDS[name]:
        if part.startswith("{") and part.endswith("}"):
            key = part[1:-1]
            if key not in kwargs:
                raise ValueError(f"missing argument for blueforst command: {key}")
            argv.append(str(kwargs[key]))
        else:
            argv.append(part)
    return argv


def map_blueforst_status(status):
    """Map a blueforst queue status to the panel status."""
    if status not in STATUS_MAP:
        raise ValueError(f"unknown blueforst status: {status}")
    return STATUS_MAP[status]


def panel_task_to_queue_task(panel_job):
    """Map one panel task to a blueforst queue task dict.

    ``panel_job`` needs ``task_id``, ``homework_id``, ``course_id``
    and an account id under ``platform_account_id`` or ``account``.
    The queue status follows :data:`STATUS_MAP`: a full task maps to
    ``skipped`` (never executed), ``pending_review`` maps to
    ``blocked`` (needs a re-check), never to complete.
    """
    if not isinstance(panel_job, dict):
        raise ValueError("panel_job must be a dict")
    for key in ("task_id", "homework_id", "course_id"):
        if not panel_job.get(key):
            raise ValueError(f"panel_job is missing {key}")
    account = panel_job.get("platform_account_id") or panel_job.get("account")
    if not account:
        raise ValueError("panel_job is missing platform_account_id")
    status = str(panel_job.get("status") or "queued")
    if status == "full":
        queue_status = "skipped"
    elif status in ("pending_review", "late_registered_zero"):
        queue_status = "blocked"
    elif status not in STATUS_MAP:
        raise ValueError(f"unknown panel status: {status}")
    else:
        queue_status = STATUS_MAP[status]
    return {
        "account": account,
        "course": panel_job["course_id"],
        "homework": panel_job["homework_id"],
        "task": panel_job["task_id"],
        "title": panel_job.get("title", ""),
        "status": queue_status,
        "score": panel_job.get("old_score", 0),
        "max_score": panel_job.get("max_score", 0),
    }
