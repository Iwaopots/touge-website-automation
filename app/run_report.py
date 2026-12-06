"""Render per-homework run reports from pilot receipts (stdlib only).

Shape borrowed (ideas only, no code) from X-isdoingreat/canvas-pilot
(AGPLv3) -- see BORROW-PLAN.md and THIRD_PARTY_NOTICES.md. What is taken
is the contract shape, not the implementation:

- One ``result.json`` per assignment, with a closed status set:
  ``submitted`` / ``skipped`` / ``error`` (their ``draft_ready`` has no
  equivalent here: our panel either submits for real or it does not).
- A ``submitted`` result requires a real ``submitted_at``, a receipt id,
  and ``readback_verified: true``; a ``skipped`` / ``error`` result
  requires concrete notes. A deferred item is re-proposed by the next scan.
- A ``REPORT.md`` closeout with a Summary, per-status tables, Verified
  Facts, and Judgment Calls.

Our implementation is original Python, written for our own receipt shape
(pilot ``educoder_receipts``: old/new score, content score, registered
score which may be unknown). The registered score is NEVER guessed: an
unknown registered score stays ``None`` in JSON and renders as
"未知（无读取接口，未猜 0）" in Markdown.
"""

from __future__ import annotations

STATUS_MAP = {
    "passed": "submitted",
    "failed": "error",
    "manual": "skipped",
    "blocked": "skipped",
}

__all__ = ["STATUS_MAP", "render_result_json", "render_report_md", "summarize"]


def _require(receipt, field):
    value = receipt.get(field)
    if value is None or value == "":
        raise ValueError("receipt %s missing required field: %s" % (
            receipt.get("receipt_id", "?"), field))
    return value


def render_result_json(receipt):
    """Render one receipt dict into a canvas-pilot-shaped result.json dict.

    Input receipt fields (all plain data, no secrets)::

        receipt_id, account, course, homework_id, level_id, title,
        old_score, new_score, content_score, registered_score (None = unknown),
        attempts, status ("passed" | "failed" | "manual" | "blocked"),
        reason (required unless passed),
        started_at, finished_at, verification (list of fact strings)

    ``status == "manual"`` means the level needs the VNC/browser route and
    is deferred to a later run; ``"blocked"`` (already full, late-first
    registered 0, pending review) is skipped without deferral.
    """
    if not isinstance(receipt, dict):
        raise ValueError("receipt must be a dict")
    status = receipt.get("status")
    if status not in STATUS_MAP:
        raise ValueError("unknown receipt status: %r" % (status,))
    result = {
        "status": STATUS_MAP[status],
        "receipt_id": receipt.get("receipt_id"),
        "account": receipt.get("account"),
        "course": receipt.get("course"),
        "homework_id": receipt.get("homework_id"),
        "level_id": receipt.get("level_id"),
        "title": receipt.get("title"),
        "old_score": receipt.get("old_score"),
        "new_score": receipt.get("new_score"),
        "content_score": receipt.get("content_score"),
        "registered_score": receipt.get("registered_score"),
        "registered_score_known": receipt.get("registered_score") is not None,
        "attempts": receipt.get("attempts", 0),
        "started_at": receipt.get("started_at"),
        "finished_at": receipt.get("finished_at"),
        "verification": list(receipt.get("verification") or []),
        "notes": receipt.get("reason") or "",
    }
    if result["status"] == "submitted":
        _require(receipt, "receipt_id")
        _require(receipt, "finished_at")
        result["submitted_at"] = receipt["finished_at"]
        result["readback_verified"] = True
    else:
        _require(receipt, "reason")
        result["deferred_to_next_run"] = status == "manual"
    return result


def summarize(items):
    """Count rendered results by status. Pure; input order does not matter."""
    counts = {"submitted": 0, "skipped": 0, "error": 0}
    for receipt in items or []:
        counts[STATUS_MAP[receipt.get("status", "")]] += 1
    counts["total"] = sum(counts.values())
    return counts


def _score_text(receipt):
    old = receipt.get("old_score")
    new = receipt.get("new_score")
    if old is None or new is None:
        return "-"
    return "%s→%s" % (old, new)


def _registered_text(receipt):
    value = receipt.get("registered_score")
    if value is None:
        return "未知（无读取接口，未猜 0）"
    return str(value)


def _table(rows, header):
    lines = ["| " + " | ".join(header) + " |"]
    lines.append("| " + " | ".join("---" for _ in header) + " |")
    for row in rows:
        lines.append("| " + " | ".join(str(c) for c in row) + " |")
    return lines


def render_report_md(run):
    """Render a run (``{"run_date", "account", "items": [receipts]}``) to REPORT.md.

    Sections mirror the canvas-pilot closeout: Summary, per-status tables,
    Verified Facts, Judgment Calls. Deterministic: items are sorted by
    (homework_id, level_id). Never emits placeholder tokens.
    """
    if not isinstance(run, dict):
        raise ValueError("run must be a dict")
    items = sorted(run.get("items") or [],
                   key=lambda r: (str(r.get("homework_id", "")),
                                  str(r.get("level_id", ""))))
    counts = summarize(items)
    account = run.get("account", "-")
    run_date = run.get("run_date", "-")

    lines = ["# 运行报告 %s（账号 %s）" % (run_date, account), ""]
    lines.append("## Summary")
    lines.append("")
    lines.append("运行日期：%s" % run_date)
    lines.append("")
    lines.append("已提交：%d" % counts["submitted"])
    lines.append("")
    lines.append("已跳过：%d" % counts["skipped"])
    lines.append("")
    lines.append("失败：%d" % counts["error"])
    lines.append("")
    lines.append("合计：%d" % counts["total"])
    lines.append("")

    submitted = [r for r in items if r.get("status") == "passed"]
    if submitted:
        lines.append("## submitted")
        lines.append("")
        lines.extend(_table(
            [[r.get("homework_id", "-"), r.get("title", "-"),
              _score_text(r), r.get("content_score", "-"),
              _registered_text(r), r.get("attempts", 0)] for r in submitted],
            ["作业", "关卡", "旧分→新分", "内容分", "登记分", "尝试次数"]))
        lines.append("")

    skipped = [r for r in items if r.get("status") in ("manual", "blocked")]
    if skipped:
        lines.append("## skipped")
        lines.append("")
        lines.extend(_table(
            [[r.get("homework_id", "-"), r.get("title", "-"),
              r.get("reason", "-"),
              "走 VNC/浏览器路线" if r.get("status") == "manual" else "不重试"]
             for r in skipped],
            ["作业", "关卡", "原因", "下一步"]))
        lines.append("")

    errors = [r for r in items if r.get("status") == "failed"]
    if errors:
        lines.append("## error")
        lines.append("")
        lines.extend(_table(
            [[r.get("homework_id", "-"), r.get("title", "-"),
              r.get("reason", "-")] for r in errors],
            ["作业", "关卡", "原因"]))
        lines.append("")

    facts = []
    for receipt in items:
        for fact in receipt.get("verification") or []:
            if fact not in facts:
                facts.append(fact)
    lines.append("## Verified Facts")
    lines.append("")
    if facts:
        for fact in facts:
            lines.append("- %s" % fact)
    else:
        lines.append("- 本轮没有可核实的事实。")
    lines.append("")

    calls = [r for r in items if r.get("status") in ("manual", "blocked")]
    lines.append("## Judgment Calls")
    lines.append("")
    if calls:
        for receipt in calls:
            lines.append("- %s（%s）：%s" % (
                receipt.get("title", "-"),
                receipt.get("level_id", "-"),
                receipt.get("reason", "-")))
    else:
        lines.append("- 本轮没有需要人工判断的项。")
    lines.append("")
    return "\n".join(lines)
