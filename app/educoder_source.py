#!/usr/bin/env python3
"""Live Educoder source for the pilot (P2/P3, server-side).

Wraps the Python educoder-cli protocol (``educoder_cli`` package,
same directory) behind the source protocol the adapter expects:

* ``list_courses(account)`` / ``list_homeworks(course_id)`` /
  ``get_task(task_id)`` / ``get_score(task_id)`` (read-only);
* ``save_code(task_id, code)`` / ``start_evaluation(task_id)`` /
  ``read_score(task_id)`` (code tasks);
* ``choose_build(task_id, answers)`` (choice tasks; the answer list
  follows the blueforst plugin's ``choiceAnswers`` shape: one entry
  per question in order -- option letter for single/multiple,
  boolean or "true"/"false" for judge, string array for fill).

Login state and auto re-login (password > cookie > SMS, standing
rule):

* the login state lives in one directory per platform account
  (``<state>/educoder-cli-account-<account_id>/credentials.json``,
  0600, written by the CLI's own ``save_credentials``);
* a light call failing with 401 (``SessionExpiredError``) triggers
  exactly one re-login attempt: first the stored session is
  reloaded, then -- if a password is stored in the vault -- a
  password login (``login`` + password from the vault). The
  password-failure cap is 4: on the 4th consecutive wrong-password
  failure auto re-login stops for that account until a human clears
  it. SMS-only accounts (no password in the vault) cannot auto
  re-login; that is reported, never worked around by guessing.
* the score used for receipts is always a fresh re-read
  (``game.final_score``); the registered gradebook score is NOT
  readable from any API the CLI or the plugin implements, so
  ``registered_score`` is None (unknown) until a gradebook reader
  exists -- never 0, never guessed.

Task enumeration (the catalog scanner in ``educoder_catalog`` walks
``prev_game`` / ``next_game`` chains) needs per-task context: this
source caches ``game_id -> context`` (homework_common_id, course_id,
challenge_id, user_id, code path, environment id, sec_key/commit).
``get_task`` for a game id outside the cache raises -- the caller
must refresh the catalog first, never guess the context.

No secret is ever logged. ``educoder_adapter.sanitize_log`` is the
only log path for records that may hold one.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))

from educoder_cli.client import EduCoderClient  # noqa: E402
from educoder_cli.credentials import (  # noqa: E402
    StoredCredentials,
    load_credentials,
    save_credentials,
)
from educoder_cli.errors import EduCoderAPIError, SessionExpiredError  # noqa: E402

from educoder_vault import MAX_PASSWORD_FAILURES  # noqa: E402

# Challenge scores on this platform are out of 100 in every case
# observed so far; when the API reports no max score (0) the row
# falls back to 100 so the panel still shows a fraction. The
# execution decision never depends on this number: the explicit
# status below (from game.status) decides full / partial.
FALLBACK_MAX_SCORE = 100.0


def _task_row(detail, course_id, homework_id):
    """Map one TaskDetail to the adapter's plain-dict task row."""
    game = detail.game
    challenge = detail.challenge
    if game.status == 2:
        status = "full"
    elif game.status == 3:
        status = "partial" if game.final_score > 0 else "unstarted"
    else:
        status = "partial" if game.final_score > 0 else "unstarted"
    max_score = float(challenge.score) if challenge.score > 0 else None
    if max_score is None:
        max_score = float(game.final_score) if status == "full" else FALLBACK_MAX_SCORE
    return {
        "task_id": str(game.identifier or game.id),
        "homework_id": str(homework_id),
        "course_id": str(course_id),
        "title": challenge.subject or "",
        "old_score": float(game.final_score),
        "max_score": max_score,
        "status": status,
        "deadline": "",
        "content_score": float(game.final_score),
        "registered_score": None,
        "source": "educoder-cli",
    }


def _score_row(detail):
    game = detail.game
    if game.status == 2:
        status = "passed"
    elif game.status == 3:
        status = "failed"
    else:
        status = "pending"
    return {
        "task_id": str(game.identifier or game.id),
        "old_score": float(game.final_score),
        "max_score": float(detail.challenge.score)
        if detail.challenge.score > 0 else FALLBACK_MAX_SCORE,
        "content_score": float(game.final_score),
        "registered_score": None,
        "status": status,
    }


class LiveEducoderSource:
    """One platform account, one login-state directory, one client."""

    def __init__(self, account_id, login_state_dir, *, vault=None,
                 login=None, phone=None, client_factory=None):
        if not account_id or not str(login_state_dir):
            raise ValueError("account_id and login_state_dir are required")
        self.account_id = str(account_id)
        self.login_state_dir = Path(login_state_dir)
        self.vault = vault
        self.login = login
        self.phone = phone
        self._client_factory = client_factory or self._default_client_factory
        self._lock = threading.Lock()
        self._client = None
        # game_id -> context dict (homework_common_id, course_id,
        # challenge_id, user_id, code_path, environment_id, sec_key,
        # commit_id, raw task detail for kind detection).
        self._context = {}

    @staticmethod
    def _default_client_factory(credentials):
        import httpx
        http_client = httpx.Client(timeout=30, trust_env=False)
        return EduCoderClient(
            credentials.zzud, credentials.autologin, credentials.session,
            http_client=http_client)

    # -- login state -------------------------------------------------
    def _credentials_path(self):
        return self.login_state_dir / "credentials.json"

    def _load_client(self):
        stored = None
        try:
            stored = load_credentials(self._credentials_path())
        except ValueError:
            stored = None
        if stored is None:
            return self._relogin()
        return self._client_factory(stored)

    def _relogin(self):
        """Re-login with the vault password. Raises when impossible."""
        if self.vault is None:
            raise RuntimeError(
                "登录态已过期且未配置密码库，需人工登录或短信验证码")
        if self.vault.password_blocked(self.account_id):
            raise RuntimeError(
                f"密码连续失败已达 {MAX_PASSWORD_FAILURES} 次，已停手，需人工处理")
        stored = self.vault.get_password(self.account_id)
        if stored is None:
            raise RuntimeError(
                "登录态已过期且密码库中无此账号密码（短信-only 账号需人工发码）")
        login, password = stored
        client = self._client_factory(
            StoredCredentials(zzud=login, autologin="", session=""))
        try:
            result = client.login(login, password)
        except EduCoderAPIError as exc:
            message = str(exc)
            if "用户名或密码错误" in message or "错误" in message:
                count = self.vault.record_password_failure(self.account_id)
                raise RuntimeError(
                    f"密码登录失败（第 {count} 次），"
                    f"{MAX_PASSWORD_FAILURES} 次后停手") from exc
            raise
        self.vault.reset_password_failures(self.account_id)
        saved = save_credentials(
            StoredCredentials.from_login_result(result),
            self._credentials_path())
        # save_credentials already enforces 0700/0600.
        return self._client_factory(
            StoredCredentials.from_login_result(result))

    def _client_or_raise(self):
        with self._lock:
            if self._client is None:
                self._client = self._load_client()
            return self._client

    def ensure_login(self):
        """Light login check; re-logins once on 401, then raises."""
        client = self._client_or_raise()
        try:
            client.get_courses(page=1, limit=1)
            return True
        except SessionExpiredError:
            with self._lock:
                self._client = self._relogin()
                self._client.get_courses(page=1, limit=1)
            return True

    # -- read-only ---------------------------------------------------
    def list_courses(self, account):
        self.ensure_login()
        with self._lock:
            courses = self._client.get_courses()
        return [{
            "course_id": str(course.identifier),
            "identifier": str(course.identifier),
            "name": course.name,
            "school": course.school,
            "tasks_count": course.tasks_count,
        } for course in courses]

    def list_homeworks(self, course_id):
        self.ensure_login()
        with self._lock:
            course = self._client.select_course(course_id)
            homeworks = self._client.get_homeworks()
        rows = []
        for homework in homeworks:
            rows.append({
                "homework_id": str(homework.homework_id),
                "course_id": str(course.identifier),
                "name": homework.name,
                "challenge_count": homework.challenge_count,
                "finished_challenge_count": homework.finished_challenge_count,
                "end_time": homework.end_time,
                "status": "",
                "myshixun_identifier": homework.myshixun_identifier or "",
                "shixun_identifier": homework.shixun_identifier or "",
            })
        return rows

    def get_homework_pointer(self, homework_row):
        """The platform pointer (game id) for one homework, or ''.

        Read-only: GET /myshixuns/{id}.json, falling back to
        GET /shixuns/{sid}/shixun_exec.json (the local CLI's
        _resolve_game_identifier fallback). An unopened homework
        has no pointer; its tasks cannot be listed without
        opening it.
        """
        practice_id = (homework_row or {}).get("myshixun_identifier") or ""
        if practice_id:
            self.ensure_login()
            with self._lock:
                data = self._client.get_myshixun(practice_id)
            pointer = str(data.get("game_identifier") or "")
            if pointer:
                return pointer
        # Fallback: /myshixuns/{id}.json 404s for these records
        # (verified live for a25, 2026-12-06); resolve the pointer
        # via shixun_exec instead, like the local CLI does.
        shixun_id = (homework_row or {}).get("shixun_identifier") or ""
        homework_id = (homework_row or {}).get("homework_id") or ""
        if shixun_id and homework_id:
            self.ensure_login()
            with self._lock:
                data = self._client.get_shixun_exec(
                    shixun_id, int(homework_id))
            return str(data.get("game_identifier") or "")
        return ""

    def _detail(self, task_id, homework_common_id=None):
        with self._lock:
            return self._client.get_task_detail(
                game_identifier=str(task_id),
                homework_common_id=homework_common_id)

    def _raw_detail(self, task_id, homework_common_id=None):
        with self._lock:
            return self._client.get_task_detail_data(
                game_identifier=str(task_id),
                homework_common_id=homework_common_id)

    def get_choice_detail(self, task_id):
        """Raw /tasks/{gid}.json body for a choice task (probe route).

        Carries ``chooses`` and ``choose_test_cases`` -- the detail the
        probe harvest reads. Uses the cached context's homework id
        when available; the caller must have scanned first.
        """
        context = self._context.get(str(task_id)) or {}
        return self._raw_detail(
            task_id, context.get("homework_common_id"))

    def get_task_context(self, task_id):
        """Cached context for a game id, or None (refresh the catalog)."""
        return self._context.get(str(task_id))

    def cache_task_context(self, task_id, detail, raw, course_id, homework_id):
        kind = "code"
        chooses = (raw or {}).get("chooses")
        choose_cases = (raw or {}).get("choose_test_cases") or {}
        if chooses or choose_cases.get("test_sets") or choose_cases.get(
                "choose_test_cases"):
            kind = "choice"
        elif any(getattr(env, "tab_type", 1) == 3
                 for env in (detail.shixun_environments or [])):
            # Graphical (tab_type 3) with no choice signal: the VNC /
            # browser route owns it (P1). Never auto-submitted as code.
            kind = "manual"
        if kind == "manual":
            # Round-2 pilot: this one graphical task (mysh, 4288088)
            # goes through the live-DSH VNC lane instead of the
            # generic manual refusal. Scope is exactly this task id.
            from educoder_adapter import (  # noqa: E402
                VNC_LANE_KIND, VNC_LANE_PILOT_TASK_IDS)
            if str(task_id) in VNC_LANE_PILOT_TASK_IDS:
                kind = VNC_LANE_KIND
        env_id = 0
        if detail.shixun_environments:
            env_id = detail.shixun_environments[0].shixun_environment_id
        self._context[str(task_id)] = {
            "homework_common_id": int(homework_id),
            "course_id": str(course_id),
            "game_id": detail.game.id,
            "challenge_id": detail.challenge.id,
            "user_id": detail.user.user_id,
            "code_path": detail.challenge.clean_path,
            "environment_id": env_id,
            "sec_key": detail.sec_key,
            "commit_id": "",
            "kind": kind,
            "raw": raw,
        }

    def get_task(self, task_id):
        context = self.get_task_context(task_id)
        if context is None:
            raise ValueError("作业上下文未知，请先刷新目录")
        self.ensure_login()
        detail = self._detail(task_id, context["homework_common_id"])
        row = _task_row(detail, context["course_id"],
                        context["homework_common_id"])
        row["kind"] = context["kind"]
        return row

    def get_score(self, task_id):
        return self.read_score(task_id)

    # -- code submit -------------------------------------------------
    def save_code(self, task_id, code):
        context = self.get_task_context(task_id)
        if context is None:
            raise ValueError("作业上下文未知，请先刷新目录")
        self.ensure_login()
        with self._lock:
            response = self._client.save_code(
                code,
                code_path=context["code_path"],
                game_id=context["game_id"],
                challenge_id=context["challenge_id"],
                user_id=context["user_id"],
                homework_common_id=context["homework_common_id"],
            )
        content = response.get("content", {}) if isinstance(response, dict) else {}
        commit_id = content.get("commitID", "") if isinstance(content, dict) else ""
        sec_key = response.get("sec_key", "") if isinstance(response, dict) else ""
        if not commit_id:
            raise EduCoderAPIError("保存代码失败: 未获取到 commitID")
        context["commit_id"] = commit_id
        if sec_key:
            context["sec_key"] = sec_key
        return response

    def start_evaluation(self, task_id):
        context = self.get_task_context(task_id)
        if context is None:
            raise ValueError("作业上下文未知，请先刷新目录")
        if not context.get("commit_id") or not context.get("sec_key"):
            raise ValueError("请先保存代码")
        self.ensure_login()
        with self._lock:
            return self._client.game_build(
                context["sec_key"], context["commit_id"],
                shixun_environment_id=context["environment_id"],
                challenge_id=context["challenge_id"],
                user_id=context["user_id"],
                homework_common_id=context["homework_common_id"],
                game_identifier=str(task_id),
            )

    def read_score(self, task_id):
        context = self.get_task_context(task_id)
        if context is None:
            raise ValueError("作业上下文未知，请先刷新目录")
        self.ensure_login()
        detail = self._detail(task_id, context["homework_common_id"])
        return _score_row(detail)

    # -- choice submit -----------------------------------------------
    def choose_build(self, task_id, answers):
        context = self.get_task_context(task_id)
        if context is None:
            raise ValueError("作业上下文未知，请先刷新目录")
        if not isinstance(answers, (list, tuple)) or not answers:
            raise ValueError("answers must be a non-empty list")
        self.ensure_login()
        with self._lock:
            return self._client._post(
                f"/tasks/{task_id}/choose_build.json",
                {
                    "answer": list(answers),
                    "challenge_id": int(context["challenge_id"]),
                    "subject_id": "",
                    "homework_common_id": int(context["homework_common_id"]),
                })


class LiveEducoderSourceFactory:
    """Builds (and caches) one live source per platform account.

    ``resolve_account`` maps a platform account id to
    ``(login_state_dir, login, phone)``; on the server it reads the
    pilot's ``platform_accounts`` registry. The pilot passes the
    factory as its ``educoder_source``; ``submit_educoder_task``
    resolves the per-account source through ``for_account``.
    """

    def __init__(self, resolve_account, *, vault=None, client_factory=None):
        self._resolve_account = resolve_account
        self.vault = vault
        self._client_factory = client_factory
        self._sources = {}
        self._lock = threading.Lock()

    def for_account(self, account_id):
        with self._lock:
            source = self._sources.get(str(account_id))
            if source is not None:
                return source
            login_state_dir, login, phone = self._resolve_account(account_id)
            source = LiveEducoderSource(
                account_id, login_state_dir, vault=self.vault,
                login=login, phone=phone,
                client_factory=self._client_factory)
            self._sources[str(account_id)] = source
            return source
