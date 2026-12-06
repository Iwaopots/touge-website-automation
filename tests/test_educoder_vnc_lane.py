"""VNC-lane pilot tests (round 2, 2026-12-06).

Fixture only: no live network, no real account, no credential.
The pilot task is mysh 8zfvymo9qrbe (homework 4288088); every other
manual task keeps the old refusal. Direct pilot submit must refuse
the VNC-lane task with zero writes; only the queue (DSH path) may
execute it.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import educoder_adapter as adapter

MYSH = "8zfvymo9qrbe"


def _row(task_id, kind, status="unstarted", old_score=0):
    return {"task_id": task_id, "homework_id": "4288088",
            "course_id": "46CXUWNA", "title": "mysh",
            "old_score": old_score, "max_score": 100, "status": status,
            "deadline": "2026-12-31T23:59:00", "kind": kind}


def _catalog():
    return [{"course_id": "46CXUWNA", "homeworks": [{
        "homework_id": "4288088", "end_time": "2026-12-31T23:59:00",
        "tasks": [_row(MYSH, "vnc"), _row("other-manual", "manual")]}]}]


class RecordingSource:
    """Stand-in submit source. Counts every write; never passes."""

    def __init__(self, row):
        self.row = dict(row)
        self.save_calls = []
        self.start_calls = []
        self.choose_calls = []

    def get_task(self, task_id):
        return dict(self.row)

    def save_code(self, task_id, code):
        self.save_calls.append((task_id, code))
        return {"commit_id": "c", "sec_key": "s"}

    def start_evaluation(self, task_id):
        self.start_calls.append(task_id)
        return {"status": 1}

    def choose_build(self, task_id, answers):
        self.choose_calls.append((task_id, list(answers)))
        return {"status": -1}

    def get_choice_detail(self, task_id):
        return {"test_sets": []}

    def read_score(self, task_id):
        return {"task_id": task_id, "old_score": 0, "max_score": 100,
                "content_score": None, "registered_score": None,
                "status": "running"}


class VncLaneFlagTests(unittest.TestCase):
    def test_vnc_task_is_executable_but_not_manual(self):
        task = adapter._task_from_row(_row(MYSH, "vnc"))
        self.assertTrue(task.is_vnc_lane)
        self.assertFalse(task.is_manual)
        self.assertTrue(task.is_executable)

    def test_other_manual_task_still_not_executable(self):
        task = adapter._task_from_row(_row("other-manual", "manual"))
        self.assertFalse(task.is_vnc_lane)
        self.assertTrue(task.is_manual)
        self.assertFalse(task.is_executable)

    def test_selection_includes_vnc_excludes_manual(self):
        result = adapter.calculate_selection(
            _catalog(), {MYSH, "other-manual"})
        self.assertEqual(result["executable_ids"], [MYSH])
        self.assertEqual(result["blocked_ids"], ["other-manual"])
        self.assertEqual(result["quota_estimate"], 1)


class VncLaneDirectSubmitRefusedTests(unittest.TestCase):
    def test_submit_flow_refuses_vnc_without_any_write(self):
        src = RecordingSource(_row(MYSH, "vnc"))

        def start():
            raise AssertionError("start must not run for a refused task")

        receipt = adapter._submit_flow(
            src, adapter._task_from_row(_row(MYSH, "vnc")), start,
            max_attempts=2, poll_interval=0, poll_timeout=0,
            sleep=lambda s: None)
        self.assertEqual(receipt["status"], "refused")
        self.assertEqual(receipt["attempts"], 0)
        self.assertEqual(src.save_calls, [])
        self.assertEqual(src.start_calls, [])

    def test_probe_route_refuses_vnc_without_any_write(self):
        src = RecordingSource(_row(MYSH, "vnc"))
        receipt = adapter.submit_choices_probe(
            src, adapter._task_from_row(_row(MYSH, "vnc")),
            poll_interval=0, poll_timeout=0, sleep=lambda s: None)
        self.assertEqual(receipt["status"], "refused")
        self.assertEqual(receipt["attempts"], 0)
        self.assertEqual(src.choose_calls, [])


if __name__ == "__main__":
    unittest.main()
