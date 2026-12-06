"""Tests for run_report.py -- fixture data only, no network, no accounts."""

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from run_report import render_report_md, render_result_json, summarize

PASSED = {
    "receipt_id": "e1ef8164-37f5-4354-a8ec-757a43f71dbb",
    "account": "a25",
    "course": "操作系统",
    "homework_id": 4288087,
    "level_id": "xpvnehyb7384",
    "title": "第二次进程切换过程分析",
    "old_score": 0,
    "new_score": 300,
    "content_score": 300,
    "registered_score": None,
    "attempts": 2,
    "status": "passed",
    "started_at": "2026-12-06T04:43:00+08:00",
    "finished_at": "2026-12-06T05:49:24+08:00",
    "verification": [
        "平台两次独立重读 status=2 final_score=300",
        "作业列表复核 OS 剩余 30→29",
    ],
}

FAILED = dict(PASSED, receipt_id="f2", homework_id=4288088,
              level_id="8zfvymo9qrbe", title="开发自己的 mysh 程序",
              old_score=0, new_score=0, content_score=0, attempts=1,
              status="failed", reason="评测 0/1，gdb 地址不符",
              verification=[])

MANUAL = dict(PASSED, receipt_id="f3", homework_id=4288088,
              level_id="8zfvymo9qrbe", title="开发自己的 mysh 程序",
              old_score=0, new_score=0, content_score=0, attempts=0,
              status="manual", reason="tab_type 3 图形化，插件判 manual",
              verification=[])

BLOCKED = dict(PASSED, receipt_id="f4", homework_id=4288069,
               level_id="x1", title="实验四", old_score=0, new_score=0,
               content_score=0, attempts=0, status="blocked",
               reason="平台卡住，整项无法提交", verification=[])

PLACEHOLDERS = ("{{", "}}", "TODO", "TBD", "待填", "xxx")


class ResultJsonTests(unittest.TestCase):
    def test_passed_maps_to_submitted_with_strict_fields(self):
        result = render_result_json(PASSED)
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["submitted_at"], PASSED["finished_at"])
        self.assertEqual(result["receipt_id"], PASSED["receipt_id"])
        self.assertTrue(result["readback_verified"])
        self.assertIsNone(result["registered_score"])
        self.assertFalse(result["registered_score_known"])

    def test_failed_maps_to_error_and_requires_reason(self):
        result = render_result_json(FAILED)
        self.assertEqual(result["status"], "error")
        self.assertIn("gdb", result["notes"])

    def test_manual_is_skipped_and_deferred(self):
        result = render_result_json(MANUAL)
        self.assertEqual(result["status"], "skipped")
        self.assertTrue(result["deferred_to_next_run"])

    def test_blocked_is_skipped_without_deferral(self):
        result = render_result_json(BLOCKED)
        self.assertEqual(result["status"], "skipped")
        self.assertFalse(result["deferred_to_next_run"])

    def test_submitted_without_receipt_id_raises(self):
        bad = dict(PASSED, receipt_id=None)
        with self.assertRaises(ValueError):
            render_result_json(bad)

    def test_submitted_without_finished_at_raises(self):
        bad = dict(PASSED, finished_at=None)
        with self.assertRaises(ValueError):
            render_result_json(bad)

    def test_error_without_reason_raises(self):
        bad = dict(FAILED, reason="")
        with self.assertRaises(ValueError):
            render_result_json(bad)

    def test_unknown_status_raises(self):
        with self.assertRaises(ValueError):
            render_result_json(dict(PASSED, status="weird"))


class SummarizeTests(unittest.TestCase):
    def test_counts_by_status(self):
        counts = summarize([PASSED, FAILED, MANUAL, BLOCKED])
        self.assertEqual(counts, {"submitted": 1, "skipped": 2,
                                  "error": 1, "total": 4})

    def test_empty(self):
        self.assertEqual(summarize([]),
                         {"submitted": 0, "skipped": 0, "error": 0, "total": 0})


class ReportMdTests(unittest.TestCase):
    def test_summary_counts_and_tables(self):
        md = render_report_md({
            "run_date": "2026-12-06", "account": "a25",
            "items": [PASSED, FAILED, MANUAL, BLOCKED],
        })
        self.assertIn("已提交：1", md)
        self.assertIn("已跳过：2", md)
        self.assertIn("失败：1", md)
        self.assertIn("合计：4", md)
        self.assertIn("0→300", md)
        self.assertIn("未知（无读取接口，未猜 0）", md)
        self.assertIn("走 VNC/浏览器路线", md)
        self.assertIn("## Verified Facts", md)
        self.assertIn("平台两次独立重读 status=2 final_score=300", md)
        self.assertIn("## Judgment Calls", md)
        self.assertIn("tab_type 3 图形化", md)

    def test_deterministic_under_shuffle(self):
        run = {"run_date": "2026-12-06", "account": "a25",
               "items": [PASSED, FAILED, MANUAL, BLOCKED]}
        shuffled = dict(run, items=[BLOCKED, MANUAL, FAILED, PASSED])
        self.assertEqual(render_report_md(run), render_report_md(shuffled))

    def test_no_placeholder_tokens(self):
        md = render_report_md({
            "run_date": "2026-12-06", "account": "a25",
            "items": [PASSED, FAILED, MANUAL, BLOCKED],
        })
        for token in PLACEHOLDERS:
            self.assertNotIn(token, md)

    def test_empty_run(self):
        md = render_report_md({"run_date": "2026-12-06", "account": "a25",
                                "items": []})
        self.assertIn("合计：0", md)
        self.assertIn("本轮没有可核实的事实。", md)

    def test_non_dict_run_raises(self):
        with self.assertRaises(ValueError):
            render_report_md(None)


if __name__ == "__main__":
    unittest.main()
