"""P1 single-level Educoder submit tests.

Fixture data only. No live network, no real account, no credential,
no server. Run from the repo root:

    python -B -m unittest discover -s tests -v
"""

import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import educoder_adapter as adapter
import pilot


TASKS = [
    {"task_id": "t1", "homework_id": "4280843", "course_id": "46CXUWNA",
     "title": "实验一 ch1", "old_score": 0, "max_score": 100,
     "status": "unstarted", "deadline": "2026-12-31T20:42:00+08:00"},
    {"task_id": "t2", "homework_id": "4280843", "course_id": "46CXUWNA",
     "title": "实验一 ch2", "old_score": 100, "max_score": 100,
     "status": "full", "deadline": "2026-12-31T20:42:00+08:00"},
    {"task_id": "t3", "homework_id": "4280843", "course_id": "46CXUWNA",
     "title": "实验一 ch3", "old_score": 50, "max_score": 100,
     "status": "partial", "deadline": "2026-12-30T20:42:00+08:00"},
    {"task_id": "t4", "homework_id": "4280843", "course_id": "46CXUWNA",
     "title": "待评审客观题", "old_score": 100, "max_score": 100,
     "status": "pending_review", "deadline": "2026-12-31T20:42:00+08:00"},
    {"task_id": "t5", "homework_id": "4280843", "course_id": "46CXUWNA",
     "title": "迟交首交", "old_score": 100, "max_score": 100,
     "content_score": 100, "registered_score": 0,
     "deadline": "2026-12-31T20:42:00+08:00"},
]


def catalog():
    return [{
        "course_id": "46CXUWNA", "name": "操作系统实验2026秋季班",
        "homeworks": [{
            "homework_id": "4280843", "name": "实验一",
            "end_time": "2026-12-31T20:42:00+08:00",
            "tasks": [dict(task) for task in TASKS],
        }],
    }]


def passed_score(task_id, score=100):
    return {"task_id": task_id, "old_score": score, "max_score": 100,
            "content_score": score, "registered_score": score,
            "status": "passed"}


def running_score(task_id, score=0):
    return {"task_id": task_id, "old_score": score, "max_score": 100,
            "content_score": None, "registered_score": None,
            "status": "running"}


class ScriptedSource:
    """Stand-in submit source. Scripted read_score replies, counted writes."""

    def __init__(self, scores=None, fail_save_times=0, fail_start_times=0,
                 choose_status=-1, choice_detail=None, choose_response=None):
        self.tasks = {task["task_id"]: dict(task) for task in TASKS}
        self.scores = {key: [dict(row) for row in rows]
                       for key, rows in (scores or {}).items()}
        self.fail_save_times = fail_save_times
        self.fail_start_times = fail_start_times
        self.choose_status = choose_status
        self.choice_detail = choice_detail
        self.choose_response = choose_response
        self.save_calls = []
        self.start_calls = []
        self.choose_calls = []
        self.read_calls = []

    def get_task(self, task_id):
        return dict(self.tasks[task_id])

    def save_code(self, task_id, code):
        self.save_calls.append((task_id, code))
        if len(self.save_calls) <= self.fail_save_times:
            raise RuntimeError("transient save failure")
        return {"commit_id": "commit-fixture", "sec_key": "sec-fixture"}

    def start_evaluation(self, task_id):
        self.start_calls.append(task_id)
        if len(self.start_calls) <= self.fail_start_times:
            raise RuntimeError("transient start failure")
        return {"status": 1}

    def choose_build(self, task_id, answers):
        self.choose_calls.append((task_id, list(answers)))
        if self.choose_response is not None:
            return dict(self.choose_response)
        return {"status": self.choose_status}

    def get_choice_detail(self, task_id):
        return self.choice_detail

    def read_score(self, task_id):
        self.read_calls.append(task_id)
        queue = self.scores.get(task_id, [])
        if queue:
            return dict(queue.pop(0))
        task = self.tasks[task_id]
        return passed_score(task_id, task["max_score"])


def submit(task_id, source, code="print('fixture')\n", **kwargs):
    task = adapter._task_from_row(
        next(row for row in TASKS if row["task_id"] == task_id))
    kwargs.setdefault("poll_interval", 0.01)
    kwargs.setdefault("poll_timeout", 5)
    kwargs.setdefault("sleep", lambda seconds: None)
    return adapter.submit_single_task(source, task, code, **kwargs)


class SubmitFlowTests(unittest.TestCase):
    def test_full_task_refused_without_any_write(self):
        source = ScriptedSource()
        receipt = submit("t2", source)
        self.assertEqual(receipt["status"], "refused")
        self.assertEqual(receipt["error"], "full")
        self.assertEqual(receipt["attempts"], 0)
        self.assertEqual(receipt["old_score"], 100)
        self.assertEqual(source.save_calls, [])
        self.assertEqual(source.start_calls, [])

    def test_blocked_tasks_refused_without_any_write(self):
        for task_id, reason in (("t4", "pending_review"),
                                ("t5", "late_registered_zero")):
            with self.subTest(task_id=task_id):
                source = ScriptedSource()
                receipt = submit(task_id, source)
                self.assertEqual(receipt["status"], "refused")
                self.assertEqual(receipt["error"], reason)
                self.assertEqual(receipt["attempts"], 0)
                self.assertEqual(source.save_calls, [])

    def test_success_receipt_records_reread_scores(self):
        source = ScriptedSource(scores={
            "t1": [running_score("t1"), passed_score("t1")]})
        receipt = submit("t1", source)
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual((receipt["old_score"], receipt["new_score"]), (0, 100))
        self.assertEqual((receipt["content_score"], receipt["registered_score"]),
                         (100, 100))
        self.assertEqual(receipt["attempts"], 1)
        self.assertEqual(len(source.save_calls), 1)
        self.assertEqual(source.save_calls[0][1], "print('fixture')\n")

    def test_timeout_reread_once_no_resubmit(self):
        source = ScriptedSource(scores={
            "t1": [running_score("t1") for _ in range(200)]})
        receipt = submit("t1", source, poll_interval=0.01, poll_timeout=0.05,
                         sleep=time.sleep)
        self.assertEqual(receipt["status"], "unknown")
        self.assertIn("not resubmitted", receipt["error"])
        self.assertEqual(receipt["attempts"], 1)
        # One save only: a timeout is never silently resubmitted.
        self.assertEqual(len(source.save_calls), 1)
        self.assertEqual(len(source.start_calls), 1)

    def test_transient_failure_retried_once_then_passes(self):
        source = ScriptedSource(fail_save_times=1)
        receipt = submit("t1", source)
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(receipt["attempts"], 2)
        self.assertEqual(len(source.save_calls), 2)

    def test_persistent_failure_stops_after_two_attempts(self):
        source = ScriptedSource(fail_save_times=99)
        receipt = submit("t1", source)
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["attempts"], 2)
        # Two attempts total, never the blueforst default of 12.
        self.assertEqual(len(source.save_calls), 2)
        self.assertIn("transient save failure", receipt["error"])

    def test_choose_build_minus_one_decided_by_reread(self):
        source = ScriptedSource(scores={
            "t1": [passed_score("t1")]}, choose_status=-1)
        task = adapter._task_from_row(
            next(row for row in TASKS if row["task_id"] == "t1"))
        receipt = adapter.submit_choices(
            source, task, ["A", "B"], poll_interval=0.01, poll_timeout=5,
            sleep=lambda seconds: None)
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(len(source.choose_calls), 1)
        self.assertEqual(source.choose_calls[0][1], ["A", "B"])

    def test_submit_command_shape_available_in_p1(self):
        self.assertEqual(
            adapter.build_educoder_command(
                "submit", course_id="46CXUWNA", homework_id="4280843",
                file="/tmp/fixture.py"),
            ["educoder", "submit", "--course", "46CXUWNA",
             "--homework", "4280843", "--file", "/tmp/fixture.py", "--json"])

    def test_empty_or_oversized_code_rejected(self):
        source = ScriptedSource()
        with self.assertRaises(ValueError):
            submit("t1", source, code="   ")
        with self.assertRaises(ValueError):
            submit("t1", source, code="x" * (adapter.MAX_CODE_BYTES + 1))
        self.assertEqual(source.save_calls, [])

    def test_no_source_never_touches_a_real_account(self):
        task = adapter._task_from_row(TASKS[0])
        with self.assertRaises(RuntimeError):
            adapter.submit_single_task(None, task, "print(1)\n")


class PilotSubmitTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = self.root / 'jobs.sqlite'
        for alias in ('trial', 'smoke'):
            (self.root / ('invite-' + alias)).write_text('fixture-' + alias)
        self.app = pilot.Pilot(self.database, self.root, 0, '')
        self.app.register_platform_account(
            'trial', 'a99', 'pfa123317f0eb',
            '/srv/state/educoder-cli-account-a99',
            student_id='26203030121', user_id=4021164)
        self.app.set_educoder_catalog('trial', catalog())

    def test_preview_uses_server_catalog(self):
        result = self.app.educoder_preview('trial', ['t1', 't2', 't3'])
        self.assertEqual(result['executable_count'], 2)
        self.assertEqual(result['skipped_full_count'], 1)
        self.assertEqual(result['quota_estimate'], 2)
        with self.assertRaises(ValueError):
            self.app.educoder_preview('trial', 't1')

    def test_submit_persists_receipt(self):
        self.app.educoder_source = ScriptedSource(scores={
            "t1": [running_score("t1"), passed_score("t1")]})
        receipt = self.app.submit_educoder_task(
            'trial', 'a99', 't1', "print('fixture')\n")
        self.assertEqual(receipt['status'], 'passed')
        self.assertIn('id', receipt)
        stored = self.app.educoder_receipts('trial')
        self.assertEqual(len(stored), 1)
        self.assertEqual((stored[0]['task_id'], stored[0]['new_score'],
                          stored[0]['status']), ('t1', 100, 'passed'))
        self.assertEqual(stored[0]['platform_account_id'], 'a99')

    def test_submit_wrong_owner_account_forbidden(self):
        source = ScriptedSource()
        with self.assertRaises(PermissionError):
            self.app.submit_educoder_task(
                'smoke', 'a99', 't1', "print('fixture')\n", source=source)
        self.assertEqual(source.save_calls, [])

    def test_submit_without_source_unavailable(self):
        with self.assertRaises(RuntimeError):
            self.app.submit_educoder_task(
                'trial', 'a99', 't1', "print('fixture')\n")

    def test_refused_receipt_stored(self):
        source = ScriptedSource()
        receipt = self.app.submit_educoder_task(
            'trial', 'a99', 't2', "print('fixture')\n", source=source)
        self.assertEqual(receipt['status'], 'refused')
        self.assertEqual(receipt['error'], 'full')
        stored = self.app.educoder_receipts('trial')
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]['status'], 'refused')
        self.assertEqual(source.save_calls, [])

    def test_submit_unknown_task_rejected(self):
        source = ScriptedSource()
        with self.assertRaises(ValueError):
            self.app.submit_educoder_task(
                'trial', 'a99', 'no-such-task', "print('fixture')\n",
                source=source)
        self.assertEqual(source.save_calls, [])


if __name__ == '__main__':
    unittest.main()
