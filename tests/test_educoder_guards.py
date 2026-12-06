#!/usr/bin/env python3
"""Guard tests: pin existing behaviour the borrow round relies on.

- A read-only scan makes zero write calls (never saves code, never
  evaluates, never chooses).
- One submit triggers exactly one evaluation.
- ensure_login retries exactly once on a 401 (SessionExpiredError)
  and then raises; a single 401 recovers.

Fixture data only. No live network, no real account, no credential,
no server.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import educoder_cli_stub  # noqa: E402  (installs fake educoder_cli modules)

import educoder_adapter as adapter  # noqa: E402
import educoder_catalog  # noqa: E402
from educoder_cli.credentials import (  # noqa: E402
    StoredCredentials,
    save_credentials,
)
from educoder_cli.errors import SessionExpiredError  # noqa: E402
from educoder_source import LiveEducoderSource  # noqa: E402
from test_educoder_source import FakeClient, _make_source  # noqa: E402
from test_educoder_submit import (  # noqa: E402
    TASKS,
    ScriptedSource,
    passed_score,
    running_score,
)


class ScanOnlySource:
    """Fake scan source: reads only; any write call is a test failure."""

    def __init__(self):
        self.saved = []
        self.built = []
        self.posted = []
        self.context = {}

    def list_courses(self, account):
        return [{"course_id": "46CXUWNA", "name": "OS",
                 "identifier": "46CXUWNA"}]

    def list_homeworks(self, course_id):
        return [{"homework_id": 11, "name": "作业一",
                 "myshixun_identifier": "ms1",
                 "end_time": "2026-12-06T10:00:00+08:00"}]

    def get_homework_pointer(self, homework_row):
        return "g2"

    def _raw_detail(self, task_id, homework_id=None):
        chain = {"g1": (None, "g2"), "g2": ("g1", "g3"),
                 "g3": ("g2", None)}
        prev, nxt = chain[task_id]
        return {"prev_game": prev, "next_game": nxt}

    def _detail(self, task_id, homework_id=None):
        class Detail:
            shixun_environments = []
        return Detail()

    def cache_task_context(self, task_id, detail, raw, course_id,
                           homework_id):
        self.context[task_id] = {"course_id": course_id,
                                 "homework_id": homework_id}

    def get_task(self, task_id):
        return {"task_id": task_id, "homework_id": "11",
                "course_id": "46CXUWNA", "title": task_id,
                "old_score": 0, "max_score": 100, "status": "unstarted",
                "deadline": ""}

    def save_code(self, *args, **kwargs):
        self.saved.append(args)
        raise AssertionError("a read-only scan must not save code")

    def start_evaluation(self, *args, **kwargs):
        self.built.append(args)
        raise AssertionError("a read-only scan must not evaluate")

    def choose_build(self, *args, **kwargs):
        self.posted.append(args)
        raise AssertionError("a read-only scan must not choose")


class VaultStub:
    """Stand-in password vault: one fixed password, never blocked."""

    def __init__(self):
        self.failures = 0

    def get_password(self, account_id):
        return ("tester", "right-pw")

    def password_blocked(self, account_id):
        return False

    def record_password_failure(self, account_id):
        self.failures += 1
        return self.failures

    def reset_password_failures(self, account_id):
        self.failures = 0


class ScanGuardsTests(unittest.TestCase):
    def test_scan_makes_zero_write_calls(self):
        source = ScanOnlySource()
        catalog, report = educoder_catalog.scan_catalog(source, "a-test")
        self.assertEqual(report["tasks"], 3)
        self.assertEqual(
            [row["task_id"] for row in catalog[0]["homeworks"][0]["tasks"]],
            ["g1", "g2", "g3"])
        self.assertEqual(source.saved, [])
        self.assertEqual(source.built, [])
        self.assertEqual(source.posted, [])

    def test_submit_single_task_triggers_exactly_one_evaluation(self):
        # One code blob, one save, one evaluation -- even when the
        # first poll is still running. Multi-file single-evaluation
        # belongs to the plugin layer, not the adapter.
        source = ScriptedSource(scores={
            "t1": [running_score("t1"), passed_score("t1")]})
        task = adapter._task_from_row(
            next(row for row in TASKS if row["task_id"] == "t1"))
        receipt = adapter.submit_single_task(
            source, task, "print('fixture')\n",
            poll_interval=0.01, poll_timeout=5,
            sleep=lambda seconds: None)
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(len(source.save_calls), 1)
        self.assertEqual(len(source.start_calls), 1)


class EnsureLoginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_single_401_recovers_after_exactly_one_relogin(self):
        source, holder = _make_source(
            self.dir, expire_once=True, vault=VaultStub())
        courses = source.list_courses("a-test")
        self.assertEqual(courses[0]["identifier"], "wfqemgfo")
        # Initial client + login client + post-login client: one
        # re-login, no more.
        self.assertEqual(len(holder["clients"]), 3)
        source.list_courses("a-test")
        self.assertEqual(len(holder["clients"]), 3)

    def test_second_401_raises_after_one_retry(self):
        state_dir = self.dir / "login-state"
        state_dir.mkdir(parents=True)
        save_credentials(
            StoredCredentials(zzud="zz", autologin="auto", session="sess"),
            state_dir / "credentials.json")
        calls = []

        def factory(credentials):
            client = FakeClient(credentials)

            def expired(*args, **kwargs):
                raise SessionExpiredError("expired", status_code=401)

            client.get_courses = expired
            calls.append(client)
            return client

        source = LiveEducoderSource(
            "a-test", state_dir, vault=VaultStub(), login="tester",
            client_factory=factory)
        with self.assertRaises(SessionExpiredError):
            source.list_courses("a-test")
        # Initial client + login client + post-login client: exactly
        # one re-login attempt, then the second 401 propagates.
        self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
