"""P1 blueforst bridge tests.

Command shapes, status mapping and task mapping only. No live
network, no real account, no credential, no execution. Run from the
repo root:

    python -B -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import blueforst_bridge as bridge


class CommandShapeTests(unittest.TestCase):
    def test_all_fourteen_commands_build(self):
        self.assertEqual(bridge.build_cli_command("accounts"),
                         ["./cli/educoder.mjs", "accounts"])
        self.assertEqual(
            bridge.build_cli_command("courses", account="a99"),
            ["./cli/educoder.mjs", "courses", "--account", "a99"])
        self.assertEqual(
            bridge.build_cli_command("homeworks", account="a99",
                                     course_id="46CXUWNA"),
            ["./cli/educoder.mjs", "homeworks", "--account", "a99",
             "--course", "46CXUWNA"])
        self.assertEqual(
            bridge.build_cli_command("inspect", account="a99", task_id="t1"),
            ["./cli/educoder.mjs", "inspect", "--account", "a99",
             "--task", "t1"])
        self.assertEqual(
            bridge.build_cli_command("read-file", account="a99", task_id="t1",
                                     path="train.py"),
            ["./cli/educoder.mjs", "read-file", "--account", "a99",
             "--task", "t1", "--path", "train.py"])
        self.assertEqual(
            bridge.build_cli_command("save-file", account="a99", task_id="t1",
                                     path="train.py", file="/tmp/train.py"),
            ["./cli/educoder.mjs", "save-file", "--account", "a99",
             "--task", "t1", "--path", "train.py", "--file", "/tmp/train.py"])
        self.assertEqual(
            bridge.build_cli_command("evaluate", account="a99", task_id="t1"),
            ["./cli/educoder.mjs", "evaluate", "--account", "a99",
             "--task", "t1"])
        self.assertEqual(
            bridge.build_cli_command("submit-choices", account="a99",
                                     task_id="t1", file="/tmp/choices.json"),
            ["./cli/educoder.mjs", "submit-choices", "--account", "a99",
             "--task", "t1", "--file", "/tmp/choices.json"])
        self.assertEqual(
            bridge.build_cli_command("terminal", account="a99", task_id="t1",
                                     command="ls"),
            ["./cli/educoder.mjs", "terminal", "--account", "a99",
             "--task", "t1", "--command", "ls"])
        self.assertEqual(
            bridge.build_cli_command("browser", account="a99", task_id="t1"),
            ["./cli/educoder.mjs", "browser", "--account", "a99",
             "--task", "t1"])
        self.assertEqual(
            bridge.build_cli_command("images", account="a99", task_id="t1"),
            ["./cli/educoder.mjs", "images", "--account", "a99",
             "--task", "t1"])
        self.assertEqual(bridge.build_cli_command("doctor"),
                         ["./cli/educoder.mjs", "doctor"])
        self.assertEqual(bridge.build_cli_command("cli-diff"),
                         ["./cli/educoder.mjs", "cli-diff"])
        self.assertEqual(bridge.build_cli_command("cli-restore"),
                         ["./cli/educoder.mjs", "cli-restore"])

    def test_only_submit_choices_is_a_submit_form(self):
        submit_forms = [name for name in bridge.CLI_COMMANDS
                        if "submit" in name]
        self.assertEqual(submit_forms, ["submit-choices"])

    def test_unknown_command_and_missing_argument_raise(self):
        with self.assertRaises(ValueError):
            bridge.build_cli_command("submit")
        with self.assertRaises(ValueError):
            bridge.build_cli_command("courses")
        with self.assertRaises(ValueError):
            bridge.build_cli_command("inspect", account="a99")


class StatusMappingTests(unittest.TestCase):
    def test_pending_review_is_blocked_not_complete(self):
        self.assertEqual(bridge.map_blueforst_status("pending_review"),
                         "blocked")

    def test_full_maps_to_skipped(self):
        self.assertEqual(bridge.map_blueforst_status("full"), "skipped")

    def test_plain_statuses_pass_through(self):
        for status in ("queued", "running", "passed", "failed",
                       "cancelled", "unknown"):
            self.assertEqual(bridge.map_blueforst_status(status), status)

    def test_unknown_status_raises(self):
        with self.assertRaises(ValueError):
            bridge.map_blueforst_status("done")


class PanelTaskMappingTests(unittest.TestCase):
    def test_executable_task_maps_to_queue_task(self):
        queue_task = bridge.panel_task_to_queue_task({
            "task_id": "t1", "homework_id": "4280843",
            "course_id": "46CXUWNA", "platform_account_id": "a99",
            "title": "实验一 ch1", "status": "unstarted",
            "old_score": 0, "max_score": 100})
        self.assertEqual(queue_task, {
            "account": "a99", "course": "46CXUWNA",
            "homework": "4280843", "task": "t1",
            "title": "实验一 ch1", "status": "unstarted",
            "score": 0, "max_score": 100})

    def test_full_task_maps_to_skipped(self):
        queue_task = bridge.panel_task_to_queue_task({
            "task_id": "t2", "homework_id": "4280843",
            "course_id": "46CXUWNA", "platform_account_id": "a99",
            "status": "full", "old_score": 100, "max_score": 100})
        self.assertEqual(queue_task["status"], "skipped")

    def test_pending_review_maps_to_blocked(self):
        queue_task = bridge.panel_task_to_queue_task({
            "task_id": "t4", "homework_id": "4280843",
            "course_id": "46CXUWNA", "platform_account_id": "a99",
            "status": "pending_review", "old_score": 100, "max_score": 100})
        self.assertEqual(queue_task["status"], "blocked")

    def test_missing_fields_raise(self):
        with self.assertRaises(ValueError):
            bridge.panel_task_to_queue_task({"task_id": "t1"})
        with self.assertRaises(ValueError):
            bridge.panel_task_to_queue_task({
                "task_id": "t1", "homework_id": "4280843",
                "course_id": "46CXUWNA", "status": "unstarted"})

    def test_queue_files_and_rule(self):
        self.assertEqual(bridge.QUEUE_FILES,
                         ("accounts.sqlite", "queue.sqlite"))
        self.assertIn("同一套任务", bridge.PANEL_QUEUE_RULE)
        self.assertEqual(bridge.PLUGIN_VERSION, "0.2.10")
        self.assertEqual(
            bridge.PLUGIN_COMMIT,
            "ea777ee40010c5453047c083d7672b8288f27171")


if __name__ == '__main__':
    unittest.main()
