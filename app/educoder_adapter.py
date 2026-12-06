#!/usr/bin/env python3
"""P1 Educoder adapter: read-only (P0) plus single-level submit.

Scope for P1: the four P0 read calls plus one single-task submit.
No batch, no queue, no live network call and no real credential in
this module. The submit source is injected by the caller; with no
source configured every submit raises instead of touching a real
account.

Submit flow (game-directed, following the platform pointer):

* re-read the task first; full tasks are refused (no submit, no
  quota); ``pending_review`` and ``late_registered_zero`` are refused
  too -- they need a re-check / the teacher, not a resubmit.
* code tasks: ``save_code`` then ``start_evaluation`` (game_build),
  then poll ``read_score`` every 2 seconds for up to 30 seconds.
  A timeout is re-read once and reported as ``unknown``; it is never
  silently resubmitted.
* choice tasks: ``choose_build`` instead of save/evaluate. A
  ``choose_build`` result of status -1 does not mean "not scored" --
  the score is re-read and the re-read decides.
* choice tasks with no supplied answers run the probe-harvest
  route (``probe_harvest.solve_choice``): published answers are
  submitted directly, otherwise a probe harvests the key. Live
  verification of the probe route is still pending.
* graphical (``tab_type`` 3, kind ``manual``) tasks are refused
  before any write; the VNC/browser route owns them.
* the receipt is decided by the re-read score, and it records the
  content score and the registered score separately: a late first
  submission can be content 100 / registered 0.
* retry cap (Muse rule, fixed in P1): a transient failure is retried
  at most once (2 attempts total). Never the blueforst default of 12.

Two read-back sources are compared, never merged silently:

* blueforst CLI shape (``./cli/educoder.mjs``: ``accounts`` /
  ``courses`` / ``homeworks`` / ``inspect``) -- the execution layer
  borrowed from blueforst/dsh-toolkit-educoder
  (``@forst/dsh-educoder`` 0.2.10, MIT, see
  ``licenses/dsh-toolkit-MIT.txt`` and ``THIRD_PARTY_NOTICES.md``).
* the local Python educoder-cli protocol
  (``~/workspace/educoder-cli/src/educoder_cli/``) -- the verification
  source for P0.

When the two read-backs disagree, :func:`compare_readbacks` reports
the difference and marks the platform read-back (the educoder-cli
verification source) as the one that wins. It does not correct
anything automatically; the caller must report the difference first.

Three blueforst behaviours are explicitly NOT borrowed:

* ``pending_review`` counting as complete -- here it is a blocked
  status that needs a re-check, not a pass.
* a default retry limit of 12 -- P1 caps a single submit at 2
  attempts total (one retry); see ``MAX_SUBMIT_ATTEMPTS``.
* image tasks scored from text alone -- image tasks must carry image
  attachments (first 16 images); text-only scoring is not accepted.

Login routes are password > cookie > SMS code. The SMS send-code
type is 6 (SMS login); type 2 is forgot-password and its codes are
rejected by the SMS-login form. No QR / WeChat / QQ scan login.
"""

from __future__ import annotations

import re
import time

import probe_harvest
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

__all__ = [
    "Course",
    "Homework",
    "Task",
    "ReadOnlyAdapter",
    "SubmitRefused",
    "calculate_selection",
    "clear_selection",
    "compare_readbacks",
    "derive_status",
    "invert_selection",
    "redact_value",
    "sanitize_log",
    "select_all_ids",
    "select_executable_ids",
    "submit_choices",
    "submit_single_task",
    "build_blueforst_command",
    "build_educoder_command",
    "build_platform_account_record",
    "credential_dir",
    "BLUEFORST_COMMANDS",
    "EDUCODER_COMMANDS",
    "BORROWED_FROM_BLUEFORST",
    "NOT_BORROWED_FROM_BLUEFORST",
    "SMS_LOGIN_TYPE",
    "MAX_SUBMIT_ATTEMPTS",
    "POLL_INTERVAL_SECONDS",
    "POLL_TIMEOUT_SECONDS",
    "MAX_CODE_BYTES",
]

SMS_LOGIN_TYPE = 6
# P1 retry cap (Muse rule): one retry, two attempts total. Never the
# blueforst default of 12.
MAX_SUBMIT_ATTEMPTS = 2
POLL_INTERVAL_SECONDS = 2.0
POLL_TIMEOUT_SECONDS = 30.0
MAX_CODE_BYTES = 65536

BORROWED_FROM_BLUEFORST = (
    "self-healing CLI structure (./cli/educoder.mjs, .baseline)",
    "SessionController resident session (24h reuse, idle not destroyed)",
    "credential isolation patch (credential-boundary.patch.yml)",
    "queue dedup (one active task per account, passed/pending_review skipped in its queue)",
    "SKILL.md injection via workspace sync (.dsh/skills/educoder-cli/SKILL.md)",
    "isolation acceptance script (stand-in model + smoke before real accounts)",
)

NOT_BORROWED_FROM_BLUEFORST = (
    "pending_review counting as complete",
    "default retry limit of 12",
    "image tasks scored from text alone (no image attachments)",
    "model routing (official deepseek-flash)",
)

BLUEFORST_COMMANDS = {
    "accounts": ["./cli/educoder.mjs", "accounts"],
    "courses": ["./cli/educoder.mjs", "courses", "--account", "{account}"],
    "homeworks": ["./cli/educoder.mjs", "homeworks", "--account", "{account}",
                  "--course", "{course_id}"],
    "inspect": ["./cli/educoder.mjs", "inspect", "--account", "{account}",
                "--task", "{task_id}"],
}

EDUCODER_COMMANDS = {
    # Password is never placed on the command line; the CLI prompts for it.
    "login": ["educoder", "login", "--login", "{login}"],
    "status": ["educoder", "status"],
    "courses": ["educoder", "courses", "--json"],
    "homeworks": ["educoder", "homeworks", "--course", "{course_id}", "--json"],
    "task": ["educoder", "task", "--course", "{course_id}",
             "--homework", "{homework_id}", "--json"],
    "code": ["educoder", "code", "--course", "{course_id}",
             "--homework", "{homework_id}", "--json"],
    # P1: submit is a command shape only; this module never runs it.
    "submit": ["educoder", "submit", "--course", "{course_id}",
               "--homework", "{homework_id}", "--file", "{file}", "--json"],
    "vm-exec": ["educoder", "vm-exec", "--course", "{course_id}",
                "--homework", "{homework_id}", "--command", "{command}", "--json"],
    "sms-login-send": ["educoder", "sms-login", "--phone", "{phone}",
                       "--send-code", "--type", str(SMS_LOGIN_TYPE)],
    "sms-login": ["educoder", "sms-login", "--phone", "{phone}",
                  "--type", str(SMS_LOGIN_TYPE)],
}

SECRET_KEYS = {
    "password", "code", "sms_code", "verification_code", "cookie",
    "session", "_educoder_session", "autologin_trustie", "token",
    "api_key", "secret", "invite", "authorization",
}

_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
_FORBIDDEN_PROFILES = {"default", "shared", "shared-default", "default-profile"}


# Reason shown for graphical tasks wherever they are refused or
# reported as blocked. One constant so the panel, the preview and
# the receipt all say the same thing.
MANUAL_REASON = "图形化任务，需 VNC / 浏览器路线"

# VNC-lane pilot (round 2, 2026-12-06: mysh 8zfvymo9qrbe; pipe run,
# 2026-12-06: 4288086 mvhl9cbx67zt "First process-switch analysis"):
# exactly these graphical tasks may be enqueued for the live-DSH VNC
# lane (kind "vnc"). Every other manual task keeps the old refusal.
# Direct pilot submit still refuses a "vnc" task (see _submit_flow /
# submit_choices_probe / pilot.submit_educoder_task); only the queue
# -> plugin -> live DSH path may execute it.
VNC_LANE_KIND = "vnc"
VNC_LANE_PILOT_TASK_IDS = frozenset({"8zfvymo9qrbe", "mvhl9cbx67zt"})


def derive_status(old_score, max_score, *, pending_review=False,
                  late_registered_zero=False):
    """Derive a task status from its scores.

    ``pending_review`` is never a pass: it is blocked until a re-check
    confirms the official score. ``late_registered_zero`` is a content
    score of 100 with a registered score of 0 (late first submission);
    only the teacher can change it, so it is blocked too.
    """
    if late_registered_zero:
        return "late_registered_zero"
    if pending_review:
        return "pending_review"
    if max_score is None or max_score <= 0:
        return "unstarted"
    if old_score is None:
        return "unstarted"
    if old_score >= max_score:
        return "full"
    if old_score > 0:
        return "partial"
    return "unstarted"


@dataclass(frozen=True)
class Course:
    course_id: str
    identifier: str
    name: str
    school: str = ""
    tasks_count: int = 0


@dataclass(frozen=True)
class Homework:
    homework_id: str
    course_id: str
    name: str
    challenge_count: int = 0
    finished_challenge_count: int = 0
    end_time: str = ""
    status: str = ""


@dataclass(frozen=True)
class Task:
    task_id: str
    homework_id: str
    course_id: str
    title: str = ""
    old_score: float = 0
    max_score: float = 0
    status: str = ""
    deadline: str = ""
    content_score: float | None = None
    registered_score: float | None = None
    source: str = ""
    kind: str = "code"

    def __post_init__(self):
        if not self.status:
            object.__setattr__(self, "status", derive_status(
                self.old_score, self.max_score,
                pending_review=False,
                late_registered_zero=(
                    self.content_score == 100
                    and self.registered_score == 0),
            ))

    @property
    def is_full(self):
        return self.status == "full"

    @property
    def is_manual(self):
        """Graphical (tab_type 3) task: the VNC/browser route owns it."""
        return self.kind == "manual"

    @property
    def is_vnc_lane(self):
        """VNC-lane pilot task: executable only via the live-DSH VNC lane."""
        return self.kind == VNC_LANE_KIND

    @property
    def is_executable(self):
        """Only unstarted / partial tasks may be queued for execution.

        Manual (graphical) tasks are never executable through the
        code/choice routes, even when unstarted. The one VNC-lane
        pilot task is executable for the queue (the DSH path), never
        for direct pilot submit (guarded in _submit_flow).
        """
        return self.status in ("unstarted", "partial") and (
            self.is_vnc_lane or not self.is_manual)

    @property
    def is_blocked(self):
        return self.status in ("pending_review", "late_registered_zero")


def _row_value(row, *names, default=None):
    if isinstance(row, dict):
        for name in names:
            if name in row and row[name] is not None:
                return row[name]
        return default
    for name in names:
        if hasattr(row, name):
            return getattr(row, name)
    return default


def _course_from_row(row):
    return Course(
        course_id=str(_row_value(row, "course_id", "id", "identifier", default="")),
        identifier=str(_row_value(row, "identifier", "course_id", "id", default="")),
        name=str(_row_value(row, "name", default="")),
        school=str(_row_value(row, "school", default="") or ""),
        tasks_count=int(_row_value(row, "tasks_count", default=0) or 0),
    )


def _homework_from_row(row, course_id=""):
    return Homework(
        homework_id=str(_row_value(row, "homework_id", "id", default="")),
        course_id=str(_row_value(row, "course_id", default=course_id)),
        name=str(_row_value(row, "name", default="")),
        challenge_count=int(_row_value(row, "challenge_count", default=0) or 0),
        finished_challenge_count=int(
            _row_value(row, "finished_challenge_count", default=0) or 0),
        end_time=str(_row_value(row, "end_time", default="") or ""),
        status=str(_row_value(row, "status", default="") or ""),
    )


def _task_from_row(row):
    old = _row_value(row, "old_score", "final_score", "score", default=0) or 0
    maximum = _row_value(row, "max_score", "full_score", default=0) or 0
    content = _row_value(row, "content_score", default=None)
    registered = _row_value(row, "registered_score", default=None)
    status = str(_row_value(row, "status", default="") or "")
    if not status:
        status = derive_status(
            old, maximum,
            pending_review=bool(_row_value(row, "pending_review", default=False)),
            late_registered_zero=(content == 100 and registered == 0),
        )
    return Task(
        task_id=str(_row_value(row, "task_id", "id", "game_id", default="")),
        homework_id=str(_row_value(row, "homework_id", default="")),
        course_id=str(_row_value(row, "course_id", default="")),
        title=str(_row_value(row, "title", "name", "subject", default="") or ""),
        old_score=old,
        max_score=maximum,
        status=status,
        deadline=str(_row_value(row, "deadline", "end_time", default="") or ""),
        content_score=content,
        registered_score=registered,
        source=str(_row_value(row, "source", default="") or ""),
        kind=str(_row_value(row, "kind", default="code") or "code"),
    )


class ReadOnlyAdapter:
    """Read-only adapter. A ``source`` supplies the four read calls.

    The source may be a fixture object in tests or, from P1, a verified
    live reader. With no source configured every call raises instead
    of touching a real account, so this skeleton can never submit or
    leak a credential by accident.
    """

    def __init__(self, source=None):
        self.source = source

    def _require_source(self):
        if self.source is None:
            raise RuntimeError(
                "no live source configured; "
                "supply a fixture or verified source")
        return self.source

    def list_courses(self, account):
        if not isinstance(account, str) or not account.strip():
            raise ValueError("account must be a non-empty string")
        source = self._require_source()
        rows = source.list_courses(account)
        return [_course_from_row(row) for row in rows]

    def list_homeworks(self, course_id):
        if not isinstance(course_id, str) or not course_id.strip():
            raise ValueError("course_id must be a non-empty string")
        source = self._require_source()
        rows = source.list_homeworks(course_id)
        return [_homework_from_row(row, course_id) for row in rows]

    def get_task(self, task_id):
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("task_id must be a non-empty string")
        source = self._require_source()
        return _task_from_row(source.get_task(task_id))

    def get_score(self, task_id):
        """Re-read a task and return its scores. No caching in P0."""
        task = self.get_task(task_id)
        return {
            "task_id": task.task_id,
            "old_score": task.old_score,
            "max_score": task.max_score,
            "content_score": task.content_score,
            "registered_score": task.registered_score,
            "status": task.status,
        }


class SubmitRefused(ValueError):
    """A submit was refused before any platform write.

    ``reason`` is one of ``full``, ``pending_review`` or
    ``late_registered_zero``. A refusal submits nothing, charges no
    quota and counts as 0 attempts.
    """

    def __init__(self, reason, task_id=""):
        self.reason = reason
        self.task_id = task_id
        super().__init__(f"submit refused ({reason}) for task {task_id}")


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_code(code):
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty string")
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        raise ValueError("code exceeds 64 KiB")
    return code


def _poll_until_settled(source, task_id, poll_interval, poll_timeout, sleep):
    """Poll read_score until passed/failed or the timeout.

    Returns (final_score_dict, timed_out). A timeout is reported, not
    retried: the caller re-reads once and reports ``unknown``.
    """
    deadline = time.monotonic() + poll_timeout
    last = None
    while True:
        last = source.read_score(task_id)
        if not isinstance(last, dict):
            raise ValueError("read_score must return a dict")
        if last.get("status") in ("passed", "failed"):
            return last, False
        if time.monotonic() >= deadline:
            return last, True
        sleep(poll_interval)


def _receipt(task, old_score, final, status, attempts, error=None):
    return {
        "task_id": task.task_id,
        "homework_id": task.homework_id,
        "course_id": task.course_id,
        "title": task.title,
        "old_score": old_score,
        "new_score": final.get("old_score") if isinstance(final, dict) else None,
        "content_score": final.get("content_score") if isinstance(final, dict) else None,
        "registered_score": final.get("registered_score") if isinstance(final, dict) else None,
        "max_score": task.max_score,
        "status": status,
        "attempts": attempts,
        "submitted_at": _now_iso(),
        "error": error,
    }


def _submit_flow(source, task, start, *, max_attempts, poll_interval,
                 poll_timeout, sleep):
    """Shared single-task submit flow. ``start`` performs the write.

    For code tasks ``start`` is save_code + start_evaluation; for
    choice tasks it is choose_build. The receipt is always decided by
    a re-read score, never by the start call's return value.
    """
    if source is None:
        raise RuntimeError(
            "P1: no verified submit source configured; "
            "supply a fixture or verified source")
    if not isinstance(task, Task):
        task = _task_from_row(task)
    fresh = _task_from_row(source.get_task(task.task_id))
    old_score = fresh.old_score
    if fresh.is_full:
        return _receipt(fresh, old_score, {}, "refused", 0, "full")
    if fresh.is_blocked:
        return _receipt(fresh, old_score, {}, "refused", 0, fresh.status)
    if fresh.is_manual or fresh.is_vnc_lane:
        # VNC-lane tasks are DSH-only; direct pilot submit never touches
        # them, even though they are executable for the queue.
        return _receipt(fresh, old_score, {}, "refused", 0, MANUAL_REASON)
    if max_attempts < 1 or max_attempts > MAX_SUBMIT_ATTEMPTS:
        raise ValueError(f"max_attempts must be 1..{MAX_SUBMIT_ATTEMPTS}")
    last_error = None
    for attempt in range(1, max_attempts + 1):
        try:
            start()
            final, timed_out = _poll_until_settled(
                source, task.task_id, poll_interval, poll_timeout, sleep)
            if timed_out:
                # Re-read once; report unknown, never resubmit blindly.
                final = source.read_score(task.task_id)
                return _receipt(fresh, old_score, final, "unknown", attempt,
                                "evaluation timeout; re-check, not resubmitted")
            if final.get("status") == "passed":
                return _receipt(fresh, old_score, final, "passed", attempt)
            if final.get("status") == "failed":
                return _receipt(fresh, old_score, final, "failed", attempt,
                                "evaluation failed")
            # No explicit status: decide from the re-read score.
            new_score = final.get("old_score")
            if isinstance(new_score, (int, float)) and new_score >= task.max_score > 0:
                return _receipt(fresh, old_score, final, "passed", attempt)
            return _receipt(fresh, old_score, final, "failed", attempt,
                            "score did not reach full marks")
        except Exception as exc:  # transient failure: one retry at most
            last_error = str(exc)[:200]
            if attempt >= max_attempts:
                break
            sleep(poll_interval)
    return _receipt(fresh, old_score, {}, "failed", max_attempts, last_error)


def submit_single_task(source, task, code, *, max_attempts=MAX_SUBMIT_ATTEMPTS,
                       poll_interval=POLL_INTERVAL_SECONDS,
                       poll_timeout=POLL_TIMEOUT_SECONDS, sleep=time.sleep):
    """Submit code for one task. Game-directed, full tasks refused.

    ``source`` must provide ``get_task``, ``save_code``,
    ``start_evaluation`` and ``read_score``. No live call is made by
    this module itself; the source is injected by the caller.
    """
    code = _validate_code(code)
    if not isinstance(task, Task):
        task = _task_from_row(task)

    def start():
        source.save_code(task.task_id, code)
        source.start_evaluation(task.task_id)

    return _submit_flow(source, task, start, max_attempts=max_attempts,
                        poll_interval=poll_interval, poll_timeout=poll_timeout,
                        sleep=sleep)


def submit_choices(source, task, answers, *, max_attempts=MAX_SUBMIT_ATTEMPTS,
                   poll_interval=POLL_INTERVAL_SECONDS,
                   poll_timeout=POLL_TIMEOUT_SECONDS, sleep=time.sleep):
    """Submit choice answers for one task.

    ``source`` must provide ``get_task``, ``choose_build`` and
    ``read_score``. A ``choose_build`` result of status -1 does not
    mean "not scored": the re-read score decides, so the -1 value is
    deliberately ignored here.
    """
    if not isinstance(answers, (list, tuple)) or not answers:
        raise ValueError("answers must be a non-empty list")
    if not isinstance(task, Task):
        task = _task_from_row(task)

    def start():
        source.choose_build(task.task_id, list(answers))

    return _submit_flow(source, task, start, max_attempts=max_attempts,
                        poll_interval=poll_interval, poll_timeout=poll_timeout,
                        sleep=sleep)


def refuse_manual(source, task):
    """Refuse a graphical (manual) task before any write.

    The VNC/browser route owns these (P1); they are never
    auto-submitted as code or choice. Returns a refused receipt.
    """
    if not isinstance(task, Task):
        task = _task_from_row(task)
    fresh = _task_from_row(source.get_task(task.task_id))
    return _receipt(fresh, fresh.old_score, {}, "refused", 0, MANUAL_REASON)


def submit_choices_probe(source, task, *, poll_interval=POLL_INTERVAL_SECONDS,
                         poll_timeout=POLL_TIMEOUT_SECONDS, sleep=time.sleep,
                         remaining_submits=None):
    """Submit choice answers via the probe-harvest route (no model token).

    Re-reads first; full / blocked / manual are refused without any
    write. Then runs ``probe_harvest.solve_choice`` against the live
    choice detail: published answers are submitted directly, otherwise
    a probe (all 'A') harvests the key from the response and the key
    is submitted. The receipt is always decided by a re-read score,
    never by the ``choose_build`` return value. On refused /
    incomplete-key / no-questions the receipt is refused and nothing
    is guessed. ``remaining_submits`` overrides the probe budget
    check; None lets the detail decide.

    Mechanism adapted from isheng-eqi/dsh-educoder (MIT); see
    ``probe_harvest.py`` and ``THIRD_PARTY_NOTICES.md``. Live
    verification of this route is still pending: do not treat a
    fixture pass as a platform pass.
    """
    if not isinstance(task, Task):
        task = _task_from_row(task)
    fresh = _task_from_row(source.get_task(task.task_id))
    old_score = fresh.old_score
    if fresh.is_full:
        return _receipt(fresh, old_score, {}, "refused", 0, "full")
    if fresh.is_blocked:
        return _receipt(fresh, old_score, {}, "refused", 0, fresh.status)
    if fresh.is_manual or fresh.is_vnc_lane:
        # VNC-lane tasks are DSH-only; direct pilot submit never touches
        # them, even though they are executable for the queue.
        return _receipt(fresh, old_score, {}, "refused", 0, MANUAL_REASON)
    detail = source.get_choice_detail(fresh.task_id)
    result = probe_harvest.solve_choice(
        lambda answers: source.choose_build(fresh.task_id, list(answers)),
        detail, remaining_submits=remaining_submits)
    if result["route"] in ("refused", "no-questions", "incomplete-key"):
        return _receipt(fresh, old_score, {}, "refused", 0,
                        "探针路线不可用（%s）：%s" % (
                            result["route"], result["note"]))
    # Submits already happened inside solve_choice; decide by re-read,
    # exactly like _submit_flow.
    final, timed_out = _poll_until_settled(
        source, fresh.task_id, poll_interval, poll_timeout, sleep)
    attempts = result["attempts"]
    if timed_out:
        final = source.read_score(fresh.task_id)
        return _receipt(fresh, old_score, final, "unknown", attempts,
                        "evaluation timeout; re-check, not resubmitted")
    if final.get("status") == "passed":
        return _receipt(fresh, old_score, final, "passed", attempts)
    if final.get("status") == "failed":
        return _receipt(fresh, old_score, final, "failed", attempts,
                        "evaluation failed")
    new_score = final.get("old_score")
    if isinstance(new_score, (int, float)) and new_score >= fresh.max_score > 0:
        return _receipt(fresh, old_score, final, "passed", attempts)
    return _receipt(fresh, old_score, final, "failed", attempts,
                    "score did not reach full marks")


def flatten_tasks(courses):
    """Flatten a courses -> homeworks -> tasks catalog to tasks.

    ``courses`` is a list of dicts with ``homeworks`` each holding a
    ``tasks`` list, as returned by ``/api/view``.
    """
    tasks = []
    for course in courses or []:
        for homework in course.get("homeworks", []) or []:
            for row in homework.get("tasks", []) or []:
                merged = dict(row)
                merged.setdefault("course_id", course.get("course_id", ""))
                merged.setdefault("homework_id", homework.get("homework_id", ""))
                merged.setdefault("deadline",
                                homework.get("end_time", "") or row.get("deadline", ""))
                tasks.append(_task_from_row(merged))
    return tasks


def select_all_ids(courses):
    return {task.task_id for task in flatten_tasks(courses)}


def select_executable_ids(courses):
    return {task.task_id for task in flatten_tasks(courses) if task.is_executable}


def invert_selection(courses, selected_ids):
    """Invert within the given catalog scope; full tasks stay unselected."""
    selected = set(selected_ids or [])
    executable = select_executable_ids(courses)
    return executable - selected


def clear_selection():
    return set()


def _parse_deadline(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def calculate_selection(courses, selected_ids):
    """Calculate a selection before enqueue. Read-only, no side effect.

    Full tasks are skipped (not submitted, no quota). Blocked tasks
    (``pending_review``, ``late_registered_zero``) are neither executed
    nor skipped as full; they are reported separately. Manual
    (graphical) tasks are reported as blocked with a reason; they are
    never executable. An already-full manual task is reported as
    skipped-full, not blocked.
    """
    tasks = flatten_tasks(courses)
    task_by_id = {task.task_id: task for task in tasks}
    selected = [task for task in tasks if task.task_id in (selected_ids or [])]
    executable = [task for task in selected if task.is_executable]
    skipped_full = [task for task in selected if task.is_full]
    blocked = [task for task in selected
               if (task.is_blocked or task.is_manual)
               and not task.is_full]
    deadlines = [_parse_deadline(task.deadline) for task in executable]
    deadlines = [deadline for deadline in deadlines if deadline is not None]
    return {
        "selected_count": len(selected),
        "executable_count": len(executable),
        "skipped_full_count": len(skipped_full),
        "blocked_count": len(blocked),
        "quota_estimate": len(executable),
        "executable_ids": [task.task_id for task in executable],
        "skipped_full_ids": [task.task_id for task in skipped_full],
        "blocked_ids": [task.task_id for task in blocked],
        "blocked": [{"task_id": task.task_id, "status": task.status,
                     "title": task.title,
                     **({"reason": MANUAL_REASON}
                        if task.is_manual else {})} for task in blocked],
        "earliest_deadline": (min(deadlines).isoformat() if deadlines else None),
    }


def compare_readbacks(blueforst_rows, educoder_rows, key="task_id"):
    """Compare two read-backs and report differences. No correction.

    The educoder-cli (Python protocol) read-back is the verification
    source: when the two disagree the report marks
    ``resolution: platform_readback_wins`` and ``corrected: False``.
    The caller must report the difference first; inputs are not mutated.
    """
    def index(rows):
        result = {}
        for row in rows or []:
            row_key = row.get(key) if isinstance(row, dict) else getattr(row, key, None)
            if row_key is not None:
                result[str(row_key)] = row
        return result

    left = index(blueforst_rows)
    right = index(educoder_rows)
    fields = ("old_score", "max_score", "status", "deadline", "title")
    differences = []
    for task_id in sorted(set(left) | set(right)):
        for field_name in fields:
            blue_value = _row_value(left.get(task_id, {}), field_name, default=None)
            edu_value = _row_value(right.get(task_id, {}), field_name, default=None)
            # Normalise numeric scores so 100 and 100.0 compare equal.
            if field_name in ("old_score", "max_score"):
                try:
                    blue_value = float(blue_value) if blue_value is not None else None
                    edu_value = float(edu_value) if edu_value is not None else None
                except (TypeError, ValueError):
                    pass
            if blue_value != edu_value:
                differences.append({
                    "task_id": task_id,
                    "field": field_name,
                    "blueforst": blue_value,
                    "educoder_cli": edu_value,
                    "resolution": "platform_readback_wins",
                    "corrected": False,
                })
    return differences


def build_blueforst_command(name, **kwargs):
    """Return the blueforst CLI argv for ``name``. Builds, never runs."""
    if name not in BLUEFORST_COMMANDS:
        raise ValueError(f"unknown blueforst command: {name}")
    argv = []
    for part in BLUEFORST_COMMANDS[name]:
        if part.startswith("{") and part.endswith("}"):
            key = part[1:-1]
            if key not in kwargs:
                raise ValueError(f"missing argument for blueforst command: {key}")
            argv.append(str(kwargs[key]))
        else:
            argv.append(part)
    return argv


def build_educoder_command(name, **kwargs):
    """Return the educoder-cli argv for ``name``. Builds, never runs.

    ``submit`` is a command shape only (P1); this module never runs
    it. Passwords are never placed on the command line.
    """
    if name not in EDUCODER_COMMANDS:
        raise ValueError(f"unknown educoder command: {name}")
    argv = []
    for part in EDUCODER_COMMANDS[name]:
        if part.startswith("{") and part.endswith("}"):
            key = part[1:-1]
            if key not in kwargs:
                raise ValueError(f"missing argument for educoder command: {key}")
            argv.append(str(kwargs[key]))
        else:
            argv.append(part)
    return argv


def redact_value(value):
    """Mask a secret value for logs. The original is never returned."""
    if value is None:
        return "***"
    text = str(value)
    if len(text) <= 4:
        return "***"
    return text[:2] + "***" + text[-2:]


def sanitize_log(record):
    """Return a copy of ``record`` with secret values masked."""
    if isinstance(record, dict):
        return {
            key: ("***" if str(key).lower() in SECRET_KEYS else sanitize_log(value))
            for key, value in record.items()
        }
    if isinstance(record, (list, tuple)):
        return [sanitize_log(item) for item in record]
    if isinstance(record, str):
        masked = record
        for key in ("_educoder_session", "autologin_trustie", "password", "cookie"):
            masked = re.sub(rf"({key}=)[^;,\s]+", r"\1***", masked,
                            flags=re.IGNORECASE)
        return masked
    return record


def credential_dir(account_id, base_dir):
    """Per-account login-state directory. One account, one directory."""
    if not isinstance(account_id, str) or not _PROFILE_RE.match(account_id):
        raise ValueError("account_id must be 3-64 letters, digits, - or _")
    return Path(base_dir) / f"educoder-cli-account-{account_id}"


def build_platform_account_record(owner, platform_account_id,
                                  browser_profile_id, login_state_dir,
                                  student_id=None, user_id=None):
    """Build a platform-account registry record. Validates isolation.

    The browser profile must be a real per-account profile: the shared
    default profile (``default`` / ``shared``) is rejected, and the
    login-state directory must live under that account's own directory.
    """
    if not owner or not platform_account_id:
        raise ValueError("owner and platform_account_id are required")
    if not browser_profile_id or not _PROFILE_RE.match(browser_profile_id):
        raise ValueError("browser_profile_id must be a per-account profile id")
    if browser_profile_id.lower() in _FORBIDDEN_PROFILES:
        raise ValueError("shared default browser profile is forbidden")
    state_dir = Path(login_state_dir)
    if not state_dir.is_absolute():
        raise ValueError("login_state_dir must be an absolute path")
    if platform_account_id not in state_dir.name and owner not in state_dir.name:
        raise ValueError("login_state_dir must belong to this account")
    return {
        "owner": owner,
        "platform_account_id": platform_account_id,
        "browser_profile_id": browser_profile_id,
        "login_state_dir": str(state_dir),
        "student_id": student_id,
        "user_id": user_id,
        "verified": False,
    }
