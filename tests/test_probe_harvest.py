"""Tests for probe_harvest.py -- fixture data only, no network, no accounts.

Fixture shapes mirror the mocks in isheng-eqi/dsh-educoder
``tests/solve-loop.test.mjs`` (probe returns ``test_sets`` with ``position``
+ ``standard_answer``; responses carry ``choose_correct_num`` and
``challenge_chooses_count``).
"""

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from probe_harvest import (
    PROBE_ANSWER,
    harvest_key,
    probe_allowed,
    published_answers,
    solve_choice,
)

KEY = ["B", "A", "D", "C"]


def make_detail(key=None, published=False):
    """A /tasks/{gid}.json-shaped choice detail with ``total`` questions."""
    values = KEY if published else [None] * len(KEY)
    if key is not None:
        values = key
    return {
        "challenge": {"id": 187694, "subject": "选择题"},
        "subject_id": 99,
        "chooses": [{} for _ in KEY],
        "choose_test_cases": {
            "test_sets": [
                {"position": i + 1, "standard_answer": v}
                for i, v in enumerate(values)
            ]
        },
    }


def make_platform(key=None, shuffle_probe=False):
    """A fake choose_build endpoint.

    Scores the submitted answers against ``key``; every probe response also
    carries the full key in ``test_sets`` (optionally shuffled by position).
    Returns (submit, calls).
    """
    key = list(key if key is not None else KEY)
    calls = []

    def submit(answers):
        calls.append(list(answers))
        correct = sum(1 for a, k in zip(answers, key) if a == k)
        sets = [
            {"position": i + 1, "standard_answer": k}
            for i, k in enumerate(key)
        ]
        if shuffle_probe and answers and all(a == PROBE_ANSWER for a in answers):
            sets = list(reversed(sets))
        return {
            "choose_correct_num": correct,
            "challenge_chooses_count": len(key),
            "test_sets": sets,
        }

    return submit, calls


class PublishedAnswersTests(unittest.TestCase):
    def test_full_key_returned_in_position_order(self):
        detail = make_detail(published=True)
        detail["choose_test_cases"]["test_sets"] = list(
            reversed(detail["choose_test_cases"]["test_sets"])
        )
        self.assertEqual(published_answers(detail), KEY)

    def test_null_entry_means_not_published(self):
        self.assertIsNone(published_answers(make_detail()))

    def test_empty_string_entry_means_not_published(self):
        detail = make_detail(published=True)
        detail["choose_test_cases"]["test_sets"][0]["standard_answer"] = ""
        self.assertIsNone(published_answers(detail))

    def test_non_dict_detail(self):
        self.assertIsNone(published_answers(None))
        self.assertIsNone(published_answers("x"))


class HarvestKeyTests(unittest.TestCase):
    def test_sorted_by_position(self):
        response = {
            "test_sets": [
                {"position": 3, "standard_answer": "D"},
                {"position": 1, "standard_answer": "B"},
                {"position": 4, "standard_answer": "C"},
                {"position": 2, "standard_answer": "A"},
            ]
        }
        self.assertEqual(harvest_key(response, 4), KEY)

    def test_short_key_is_none(self):
        response = {"test_sets": [{"position": 1, "standard_answer": "B"}]}
        self.assertIsNone(harvest_key(response, 4))

    def test_null_entry_is_none(self):
        response = {
            "test_sets": [
                {"position": 1, "standard_answer": "B"},
                {"position": 2, "standard_answer": None},
            ]
        }
        self.assertIsNone(harvest_key(response, 2))

    def test_non_dict_response_is_none(self):
        self.assertIsNone(harvest_key(None, 4))
        self.assertIsNone(harvest_key({}, 4))


class ProbeAllowedTests(unittest.TestCase):
    def test_unlimited_by_default(self):
        allowed, _ = probe_allowed({"submit_limit": False})
        self.assertTrue(allowed)

    def test_no_info_allows(self):
        allowed, _ = probe_allowed({})
        self.assertTrue(allowed)

    def test_remaining_covers_plan(self):
        allowed, _ = probe_allowed({}, planned_submits=2, remaining_submits=2)
        self.assertTrue(allowed)

    def test_remaining_short_refuses(self):
        allowed, reason = probe_allowed({}, planned_submits=2, remaining_submits=1)
        self.assertFalse(allowed)
        self.assertIn("remaining=1 < planned=2", reason)


class SolveChoiceTests(unittest.TestCase):
    def test_published_key_submits_once(self):
        submit, calls = make_platform()
        result = solve_choice(submit, make_detail(published=True))
        self.assertTrue(result["passed"])
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["route"], "published")
        self.assertEqual(result["model_tokens"], 0)
        self.assertEqual(calls, [KEY])

    def test_probe_harvest_happy_path(self):
        submit, calls = make_platform(shuffle_probe=True)
        result = solve_choice(submit, make_detail())
        self.assertTrue(result["passed"])
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["route"], "probe")
        self.assertEqual(result["model_tokens"], 0)
        self.assertTrue(all(a == PROBE_ANSWER for a in calls[0]))
        self.assertEqual(calls[1], KEY)
        self.assertIn("探针收割答案键", result["note"])

    def test_incomplete_key_fails_the_round(self):
        def submit(answers):
            if all(a == PROBE_ANSWER for a in answers):
                return {
                    "choose_correct_num": 1,
                    "challenge_chooses_count": 4,
                    "test_sets": [
                        {"position": 1, "standard_answer": "B"},
                        {"position": 2, "standard_answer": None},
                    ],
                }
            return {
                "choose_correct_num": 0,
                "challenge_chooses_count": 4,
                "test_sets": [],
            }

        result = solve_choice(submit, make_detail())
        self.assertFalse(result["passed"])
        self.assertEqual(result["route"], "incomplete-key")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["fallback"], "existing-choice-route")

    def test_final_miss_retries_then_passes(self):
        submit, calls = make_platform()
        state = {"finals": 0}
        real_submit = submit

        def flaky(answers):
            if all(a == PROBE_ANSWER for a in answers):
                return real_submit(answers)
            state["finals"] += 1
            response = real_submit(answers)
            if state["finals"] == 1:
                response = dict(response, choose_correct_num=len(KEY) - 1)
            return response

        result = solve_choice(flaky, make_detail())
        self.assertTrue(result["passed"])
        self.assertEqual(result["attempts"], 4)
        self.assertEqual(len(calls), 4)

    def test_rounds_exhausted(self):
        def always_partial(answers):
            response = {
                "choose_correct_num": 0,
                "challenge_chooses_count": len(KEY),
                "test_sets": [
                    {"position": i + 1, "standard_answer": k}
                    for i, k in enumerate(KEY)
                ],
            }
            return response

        def scoring(answers):
            response = always_partial(answers)
            if not all(a == PROBE_ANSWER for a in answers):
                response = dict(response, choose_correct_num=len(KEY) - 1)
            return response

        result = solve_choice(scoring, make_detail(), max_rounds=2)
        self.assertFalse(result["passed"])
        self.assertEqual(result["attempts"], 4)
        self.assertEqual(result["note"], "选择题未能全对")

    def test_no_questions(self):
        result = solve_choice(lambda a: {}, {"chooses": []})
        self.assertFalse(result["passed"])
        self.assertEqual(result["route"], "no-questions")
        self.assertEqual(result["attempts"], 0)

    def test_probe_refused_when_budget_short(self):
        calls = []

        def submit(answers):
            calls.append(answers)
            return {}

        result = solve_choice(submit, make_detail(), remaining_submits=1)
        self.assertFalse(result["passed"])
        self.assertEqual(result["route"], "refused")
        self.assertEqual(result["attempts"], 0)
        self.assertEqual(calls, [])
        self.assertEqual(result["fallback"], "existing-choice-route")


if __name__ == "__main__":
    unittest.main()
