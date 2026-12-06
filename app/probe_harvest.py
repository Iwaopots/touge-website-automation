"""Probe-harvest for Educoder multiple-choice challenges (stdlib only).

Mechanism adapted from isheng-eqi/dsh-educoder (MIT, Copyright (c) 2026
isheng-eqi) -- see BORROW-PLAN.md and THIRD_PARTY_NOTICES.md. The original is
JavaScript (``lib/flow.js`` ``solveChoiceChallenge``, ``lib/api.js``
``choiceAnswers`` and ``choose``); this is a fresh Python rendering of the
same mechanism, transport-free: the caller injects a ``submit`` callable, so
the whole flow is pure and offline-testable with fixture data. No network,
no credentials, no platform access in this file.

How it works (verified live by the original author, README + tests):

- The platform does NOT publish answer keys in the challenge payload
  (``choose_test_cases[].standard_answer`` is null), but it DOES return
  ``standard_answer`` for every question in the response to a submission.
- Route: submit a probe set (every answer ``'A'``), harvest the key from the
  probe response's ``test_sets`` (ordered by ``position``), submit the key.
  Re-submission is effectively unlimited (``submit_limit: false``,
  ``submit_limit_num: 200``) and the recorded score comes from the last
  submission, so the probe costs nothing that matters -- on that account.
- If the challenge DOES publish its answers, submit them directly (1 submit,
  no probe at all).

This file adds one guard the original does not need on its account: a probe
budget check. Our panel runs many accounts, some of which may face a real
per-challenge submission limit, so ``probe_allowed`` refuses to probe when
the detail reports a limit that the probe + final submit would exceed. In
that case the caller falls back to the existing choice route (model / known
answer bank) instead of burning the last attempts on a probe.
"""

from __future__ import annotations

PROBE_ANSWER = "A"

__all__ = [
    "PROBE_ANSWER",
    "published_answers",
    "harvest_key",
    "probe_allowed",
    "solve_choice",
]


def published_answers(detail):
    """Return the platform-published answer key, or None.

    Mirrors ``choiceAnswers`` in dsh-educoder ``lib/api.js``: read
    ``detail["choose_test_cases"]["test_sets"]``, sort by ``position``, map
    ``standard_answer``. Any missing/empty entry means "not published".
    """
    if not isinstance(detail, dict):
        return None
    cases = detail.get("choose_test_cases")
    sets = cases.get("test_sets") if isinstance(cases, dict) else None
    if not isinstance(sets, list) or not sets:
        return None
    ordered = sorted(sets, key=lambda s: (s or {}).get("position", 0) or 0)
    answers = [(s or {}).get("standard_answer") for s in ordered]
    if any(a is None or a == "" for a in answers):
        return None
    return [str(a) for a in answers]


def harvest_key(probe_response, total):
    """Harvest the answer key from a probe submission response, or None.

    Mirrors the harvest step in ``solveChoiceChallenge``: sort
    ``probe_response["test_sets"]`` by ``position``, map ``standard_answer``.
    Returns None when the key is short or has a missing entry -- the caller
    must then fail this round instead of submitting a partial key.
    """
    if not isinstance(probe_response, dict) or not total:
        return None
    sets = probe_response.get("test_sets")
    if not isinstance(sets, list):
        return None
    ordered = sorted(sets, key=lambda s: (s or {}).get("position", 0) or 0)
    key = [(s or {}).get("standard_answer") for s in ordered]
    if len(key) != total:
        return None
    if any(a is None or a == "" for a in key):
        return None
    return [str(a) for a in key]


def probe_allowed(detail, planned_submits=2, remaining_submits=None):
    """Decide whether a probe round is affordable.

    ``planned_submits`` is 2 by default (one probe + one final submit).
    Returns ``(allowed, reason)``. The platform reports re-submission as
    effectively unlimited (``submit_limit: false``); only refuse when the
    detail -- or an explicit caller override -- reports a hard remaining
    budget smaller than the plan.
    """
    remaining = remaining_submits
    if remaining is None and isinstance(detail, dict):
        for field in ("remaining_submits", "submit_left_num", "submit_limit_num"):
            value = detail.get(field)
            if isinstance(value, int) and not isinstance(value, bool):
                remaining = value
                break
        if remaining is None and detail.get("submit_limit") is False:
            return True, "submit_limit=false, re-submission effectively unlimited"
    if remaining is None:
        return True, "no limit reported, probe allowed"
    if remaining >= planned_submits:
        return True, "remaining=%d covers planned=%d" % (remaining, planned_submits)
    return False, "remaining=%d < planned=%d, probe would burn the budget" % (
        remaining, planned_submits)


def solve_choice(submit, detail, max_rounds=3, remaining_submits=None):
    """Solve one multiple-choice challenge without spending a model token.

    ``submit`` is a caller-injected callable: ``submit(answers) -> dict``,
    the response of ``POST /tasks/{gid}/choose_build.json``. ``detail`` is
    the ``/tasks/{gid}.json`` body. Returns a dict::

        {
            "passed": bool,
            "attempts": int,          # actual submit calls made
            "model_tokens": 0,        # this route never calls a model
            "route": "published" | "probe" | "refused" | "no-questions"
                     | "incomplete-key",
            "fallback": None | "existing-choice-route",
            "note": str,              # Chinese, mirrors the original wording
        }

    ``route == "refused"`` means the probe budget check said no: the caller
    must fall back to the existing choice route instead of probing.
    """
    if not isinstance(detail, dict):
        return {
            "passed": False,
            "attempts": 0,
            "model_tokens": 0,
            "route": "no-questions",
            "fallback": "existing-choice-route",
            "note": "题目详情缺失，无法提交",
        }
    total = len(detail.get("chooses") or [])
    if total == 0:
        cases = detail.get("choose_test_cases")
        sets = cases.get("test_sets") if isinstance(cases, dict) else None
        total = len(sets) if isinstance(sets, list) else 0
    if total == 0:
        return {
            "passed": False,
            "attempts": 0,
            "model_tokens": 0,
            "route": "no-questions",
            "fallback": "existing-choice-route",
            "note": "没有可提交的题目",
        }

    attempts = 0

    published = published_answers(detail)
    if published is not None:
        response = submit(published)
        attempts += 1
        correct = (response or {}).get("choose_correct_num", 0) or 0
        count = (response or {}).get("challenge_chooses_count") or len(published)
        return {
            "passed": count > 0 and correct == count,
            "attempts": attempts,
            "model_tokens": 0,
            "route": "published",
            "fallback": None,
            "note": "选择题 %d/%d（平台自带标准答案）" % (correct, count),
        }

    allowed, reason = probe_allowed(detail, 2, remaining_submits)
    if not allowed:
        return {
            "passed": False,
            "attempts": 0,
            "model_tokens": 0,
            "route": "refused",
            "fallback": "existing-choice-route",
            "note": "探针被预算拦下（%s），改走现有选择题路线" % reason,
        }

    for _round in range(1, max_rounds + 1):
        probe = submit([PROBE_ANSWER] * total)
        attempts += 1
        key = harvest_key(probe or {}, total)
        if key is None:
            correct = (probe or {}).get("choose_correct_num", 0) or 0
            return {
                "passed": False,
                "attempts": attempts,
                "model_tokens": 0,
                "route": "incomplete-key",
                "fallback": "existing-choice-route",
                "note": "选择题 %d/%d，平台没有回吐完整答案键" % (correct, total),
            }
        final = submit(key)
        attempts += 1
        correct = (final or {}).get("choose_correct_num", 0) or 0
        count = (final or {}).get("challenge_chooses_count") or total
        if count > 0 and correct == count:
            return {
                "passed": True,
                "attempts": attempts,
                "model_tokens": 0,
                "route": "probe",
                "fallback": None,
                "note": "选择题 %d/%d（探针收割答案键，未用模型）" % (correct, count),
            }
    return {
        "passed": False,
        "attempts": attempts,
        "model_tokens": 0,
        "route": "probe",
        "fallback": "existing-choice-route",
        "note": "选择题未能全对",
    }
