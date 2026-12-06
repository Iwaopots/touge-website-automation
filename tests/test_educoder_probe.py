#!/usr/bin/env python3
"""Adapter-level probe-harvest tests (submit_choices_probe).

Fixture data only. No live network, no real account, no credential,
no server. Run from the repo root:

    python -B -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import educoder_adapter as adapter  # noqa: E402
from test_educoder_submit import passed_score  # noqa: E402
from test_probe_harvest import make_detail  # noqa: E402


def _row(task_id="c1", **overrides):
    row = {
        "task_id": task_id, "homework_id": "4280843",
        "course_id": "46CXUWNA", "title": "选择题",
        "old_score": 0, "max_score": 100, "status": "unstarted",
        "kind": "choice",
        "deadline": "2026-12-31T20:42:00+08:00",
    }
    row.update(overrides)
    return row


class ProbeSource:
    """Stand-in choice source for submit_choices_probe."""

    def __init__(self, detail, responses, scores=None, row=None):
        self.detail = detail
        self.responses = list(responses)
        self.scores = {k: list(v) for k, v in (scores or {}).items()}
        self.row = row if row is not None else _row()
        self.choose_calls = []
        self.read_calls = []

    def get_task(self, task_id):
        return dict(self.row)

    def get_choice_detail(self, task_id):
        return self.detail

    def choose_build(self, task_id, answers):
        self.choose_calls.append((task_id, list(answers)))
        if self.responses:
            return dict(self.responses.pop(0))
        return {"status": 0}

    def read_score(self, task_id):
        self.read_calls.append(task_id)
        queue = self.scores.get(task_id, [])
        if queue:
            return dict(queue.pop(0))
        return passed_score(task_id, self.row["max_score"])


def probe(source, task_id="c1", **kwargs):
    kwargs.setdefault("poll_interval", 0.01)
    kwargs.setdefault("poll_timeout", 5)
    kwargs.setdefault("sleep", lambda seconds: None)
    return adapter.submit_choices_probe(
        source, adapter._task_from_row(source.get_task(task_id)), **kwargs)


class ProbeRouteTests(unittest.TestCase):
    def test_published_answers_submitted_directly_once(self):
        detail = make_detail(published=True)
        source = ProbeSource(
            detail, [{"status": 0, "choose_correct_num": 4,
                      "challenge_chooses_count": 4}],
            scores={"c1": [passed_score("c1")]})
        receipt = probe(source)
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(source.choose_calls, [("c1", ["B", "A", "D", "C"])])
        self.assertEqual(receipt["attempts"], 1)

    def test_probe_harvests_key_then_submits_it(self):
        detail = make_detail(published=False)
        source = ProbeSource(
            detail,
            [{"test_sets": [{"position": 1, "standard_answer": "B"},
                            {"position": 2, "standard_answer": "A"},
                            {"position": 3, "standard_answer": "D"},
                            {"position": 4, "standard_answer": "C"}],
              "choose_correct_num": 1, "challenge_chooses_count": 4},
             {"status": 0, "choose_correct_num": 4,
              "challenge_chooses_count": 4}],
            scores={"c1": [passed_score("c1")]})
        receipt = probe(source)
        self.assertEqual(receipt["status"], "passed")
        self.assertEqual(source.choose_calls, [
            ("c1", ["A", "A", "A", "A"]),
            ("c1", ["B", "A", "D", "C"]),
        ])
        self.assertEqual(receipt["attempts"], 2)

    def test_probe_refused_when_budget_too_small(self):
        detail = make_detail(published=False)
        detail["submit_limit_num"] = 1
        source = ProbeSource(detail, [], scores={"c1": [passed_score("c1")]})
        receipt = probe(source)
        self.assertEqual(receipt["status"], "refused")
        self.assertIn("探针", receipt["error"])
        self.assertEqual(source.choose_calls, [])

    def test_probe_refused_when_key_incomplete(self):
        detail = make_detail(published=False)
        source = ProbeSource(detail, [{"status": 0}],
                             scores={"c1": [passed_score("c1")]})
        receipt = probe(source)
        self.assertEqual(receipt["status"], "refused")
        self.assertIn("incomplete-key", receipt["error"])
        self.assertEqual(len(source.choose_calls), 1)

    def test_manual_task_refused_without_any_write(self):
        detail = make_detail(published=True)
        source = ProbeSource(detail, [], scores={"c1": [passed_score("c1")]},
                             row=_row(kind="manual"))
        receipt = probe(source)
        self.assertEqual(receipt["status"], "refused")
        self.assertEqual(receipt["error"], adapter.MANUAL_REASON)
        self.assertEqual(source.choose_calls, [])

    def test_full_task_refused_without_any_write(self):
        detail = make_detail(published=True)
        source = ProbeSource(detail, [], scores={"c1": [passed_score("c1")]},
                             row=_row(old_score=100, status="full"))
        receipt = probe(source)
        self.assertEqual(receipt["status"], "refused")
        self.assertEqual(receipt["error"], "full")
        self.assertEqual(source.choose_calls, [])


if __name__ == "__main__":
    unittest.main()
