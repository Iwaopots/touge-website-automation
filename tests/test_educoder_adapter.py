"""P0 read-only Educoder adapter tests.

Fixture data only. No live network, no real account, no credential,
no submit. Run from the repo root:

    python -B -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import educoder_adapter as adapter
import pilot


class FixtureSource:
    """Stand-in read-back source. Returns fixed catalog rows."""

    def __init__(self):
        self.courses = [
            {"course_id": "46CXUWNA", "identifier": "46CXUWNA",
             "name": "操作系统实验2026秋季班", "school": "湖南工学院",
             "tasks_count": 3},
            {"course_id": "ciuz6nf4", "identifier": "ciuz6nf4",
             "name": "Python程序设计2021春季班", "school": "湖南工学院",
             "tasks_count": 1},
        ]
        self.homeworks = {
            "46CXUWNA": [
                {"homework_id": "4280843", "course_id": "46CXUWNA",
                 "name": "实验一", "challenge_count": 2,
                 "finished_challenge_count": 1,
                 "end_time": "2026-12-31T20:42:00+08:00", "status": "进行中"},
            ],
        }
        self.tasks = {
            "t1": {"task_id": "t1", "homework_id": "4280843",
                   "course_id": "46CXUWNA", "title": "实验一 ch1",
                   "old_score": 0, "max_score": 100, "status": "unstarted",
                   "deadline": "2026-12-31T20:42:00+08:00"},
            "t2": {"task_id": "t2", "homework_id": "4280843",
                   "course_id": "46CXUWNA", "title": "实验一 ch2",
                   "old_score": 100, "max_score": 100, "status": "full",
                   "deadline": "2026-12-31T20:42:00+08:00"},
            "t3": {"task_id": "t3", "homework_id": "4280843",
                   "course_id": "46CXUWNA", "title": "实验一 ch3",
                   "old_score": 50, "max_score": 100, "status": "partial",
                   "deadline": "2026-12-30T20:42:00+08:00"},
            "t4": {"task_id": "t4", "homework_id": "4280843",
                   "course_id": "46CXUWNA", "title": "待评审客观题",
                   "old_score": 100, "max_score": 100,
                   "status": "pending_review",
                   "deadline": "2026-12-31T20:42:00+08:00"},
            "t5": {"task_id": "t5", "homework_id": "4280843",
                   "course_id": "46CXUWNA", "title": "迟交首交",
                   "old_score": 100, "max_score": 100,
                   "content_score": 100, "registered_score": 0,
                   "deadline": "2026-12-31T20:42:00+08:00"},
        }

    def list_courses(self, account):
        return list(self.courses)

    def list_homeworks(self, course_id):
        return list(self.homeworks.get(course_id, []))

    def get_task(self, task_id):
        return dict(self.tasks[task_id])


def catalog():
    return [{
        "course_id": "46CXUWNA", "name": "操作系统实验2026秋季班",
        "homeworks": [{
            "homework_id": "4280843", "name": "实验一",
            "end_time": "2026-12-31T20:42:00+08:00",
            "tasks": [
                {"task_id": "t1", "title": "实验一 ch1", "old_score": 0,
                 "max_score": 100, "status": "unstarted",
                 "deadline": "2026-12-31T20:42:00+08:00"},
                {"task_id": "t2", "title": "实验一 ch2", "old_score": 100,
                 "max_score": 100, "status": "full",
                 "deadline": "2026-12-31T20:42:00+08:00"},
                {"task_id": "t3", "title": "实验一 ch3", "old_score": 50,
                 "max_score": 100, "status": "partial",
                 "deadline": "2026-12-30T20:42:00+08:00"},
                {"task_id": "t4", "title": "待评审客观题", "old_score": 100,
                 "max_score": 100, "status": "pending_review",
                 "deadline": "2026-12-31T20:42:00+08:00"},
                {"task_id": "t5", "title": "迟交首交", "old_score": 100,
                 "max_score": 100, "content_score": 100,
                 "registered_score": 0,
                 "deadline": "2026-12-31T20:42:00+08:00"},
            ],
        }],
    }]


class AdapterReadTests(unittest.TestCase):
    def setUp(self):
        self.api = adapter.ReadOnlyAdapter(FixtureSource())

    def test_list_courses_homeworks_task_score(self):
        courses = self.api.list_courses("fixture-account")
        self.assertEqual([c.identifier for c in courses], ["46CXUWNA", "ciuz6nf4"])
        homeworks = self.api.list_homeworks("46CXUWNA")
        self.assertEqual(homeworks[0].homework_id, "4280843")
        self.assertEqual(homeworks[0].challenge_count, 2)
        task = self.api.get_task("t3")
        self.assertEqual((task.title, task.old_score, task.status),
                         ("实验一 ch3", 50, "partial"))
        score = self.api.get_score("t3")
        self.assertEqual(score, {"task_id": "t3", "old_score": 50,
                                 "max_score": 100, "content_score": None,
                                 "registered_score": None, "status": "partial"})

    def test_no_source_never_touches_a_real_account(self):
        bare = adapter.ReadOnlyAdapter()
        with self.assertRaises(RuntimeError):
            bare.list_courses("fixture-account")
        with self.assertRaises(ValueError):
            self.api.list_courses("")
        with self.assertRaises(ValueError):
            self.api.get_task("")

    def test_pending_review_is_not_complete(self):
        task = self.api.get_task("t4")
        self.assertEqual(task.status, "pending_review")
        self.assertFalse(task.is_full)
        self.assertFalse(task.is_executable)
        self.assertTrue(task.is_blocked)

    def test_late_registered_zero_is_blocked_not_full(self):
        task = self.api.get_task("t5")
        self.assertEqual(task.status, "late_registered_zero")
        self.assertFalse(task.is_full)
        self.assertTrue(task.is_blocked)


class SelectionTests(unittest.TestCase):
    def test_full_skipped_no_quota_partial_and_unstarted_executable(self):
        result = adapter.calculate_selection(
            catalog(), {"t1", "t2", "t3", "t4", "t5"})
        self.assertEqual(result["selected_count"], 5)
        self.assertEqual(result["executable_count"], 2)
        self.assertEqual(result["quota_estimate"], 2)
        self.assertEqual(result["executable_ids"], ["t1", "t3"])
        self.assertEqual(result["skipped_full_ids"], ["t2"])
        self.assertEqual(result["skipped_full_count"], 1)
        self.assertEqual(result["blocked_count"], 2)
        self.assertEqual(result["blocked_ids"], ["t4", "t5"])
        self.assertEqual(result["earliest_deadline"],
                         "2026-12-30T20:42:00+08:00")

    def test_manual_task_blocked_with_reason_never_executable(self):
        courses = catalog()
        courses[0]['homeworks'][0]['tasks'].append({
            "task_id": "m6", "homework_id": "4280843",
            "course_id": "46CXUWNA", "title": "图形化",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "manual",
            "deadline": "2026-12-31T20:42:00+08:00"})
        # Already-full manual task: skipped-full, not blocked.
        courses[0]['homeworks'][0]['tasks'].append({
            "task_id": "m7", "homework_id": "4280843",
            "course_id": "46CXUWNA", "title": "图形化已满",
            "old_score": 100, "max_score": 100, "status": "full",
            "kind": "manual",
            "deadline": "2026-12-31T20:42:00+08:00"})
        result = adapter.calculate_selection(
            courses, {"t1", "t2", "t3", "t4", "t5", "m6", "m7"})
        self.assertEqual(result["executable_ids"], ["t1", "t3"])
        self.assertEqual(result["blocked_count"], 3)
        self.assertEqual(result["blocked_ids"], ["t4", "t5", "m6"])
        self.assertEqual(result["skipped_full_ids"], ["t2", "m7"])
        self.assertEqual(result["skipped_full_count"], 2)
        manual = [entry for entry in result["blocked"]
                  if entry["task_id"] == "m6"][0]
        self.assertEqual(manual["reason"], adapter.MANUAL_REASON)

    def test_select_invert_clear_helpers(self):
        self.assertEqual(adapter.select_all_ids(catalog()),
                         {"t1", "t2", "t3", "t4", "t5"})
        self.assertEqual(adapter.select_executable_ids(catalog()), {"t1", "t3"})
        self.assertEqual(adapter.invert_selection(catalog(), {"t1"}), {"t3"})
        self.assertEqual(adapter.invert_selection(catalog(), {"t1", "t3"}), set())
        self.assertEqual(adapter.clear_selection(), set())


class CompareReadbacksTests(unittest.TestCase):
    def test_difference_reported_not_corrected(self):
        blue = [{"task_id": "t1", "old_score": 100, "max_score": 100,
                 "status": "full", "deadline": "2026-12-31T20:42:00+08:00",
                 "title": "实验一 ch1"}]
        edu = [{"task_id": "t1", "old_score": 0, "max_score": 100,
                "status": "unstarted", "deadline": "2026-12-31T20:42:00+08:00",
                "title": "实验一 ch1"}]
        differences = adapter.compare_readbacks(blue, edu)
        self.assertEqual(len(differences), 2)
        self.assertTrue(all(d["resolution"] == "platform_readback_wins"
                            and d["corrected"] is False for d in differences))
        # Inputs are not mutated by the comparison.
        self.assertEqual(blue[0]["old_score"], 100)
        self.assertEqual(edu[0]["old_score"], 0)

    def test_identical_readbacks_have_no_difference(self):
        rows = [{"task_id": "t1", "old_score": 50, "max_score": 100,
                 "status": "partial", "deadline": "2026-12-30T20:42:00+08:00",
                 "title": "实验一 ch3"}]
        self.assertEqual(adapter.compare_readbacks(rows, rows), [])


class CommandShapeTests(unittest.TestCase):
    def test_blueforst_command_shapes(self):
        self.assertEqual(
            adapter.build_blueforst_command("courses", account="fixture"),
            ["./cli/educoder.mjs", "courses", "--account", "fixture"])
        self.assertEqual(
            adapter.build_blueforst_command(
                "homeworks", account="fixture", course_id="46CXUWNA"),
            ["./cli/educoder.mjs", "homeworks", "--account", "fixture",
             "--course", "46CXUWNA"])
        self.assertEqual(
            adapter.build_blueforst_command(
                "inspect", account="fixture", task_id="t1"),
            ["./cli/educoder.mjs", "inspect", "--account", "fixture",
             "--task", "t1"])
        with self.assertRaises(ValueError):
            adapter.build_blueforst_command("courses")

    def test_educoder_sms_login_type_is_6_and_submit_shape_in_p1(self):
        self.assertEqual(adapter.SMS_LOGIN_TYPE, 6)
        self.assertEqual(
            adapter.build_educoder_command("sms-login-send", phone="13800000000"),
            ["educoder", "sms-login", "--phone", "13800000000",
             "--send-code", "--type", "6"])
        self.assertEqual(
            adapter.build_educoder_command(
                "homeworks", course_id="46CXUWNA"),
            ["educoder", "homeworks", "--course", "46CXUWNA", "--json"])
        # P1 unblocks the submit command shape; execution still needs
        # an injected verified source (see test_educoder_submit.py).
        self.assertEqual(
            adapter.build_educoder_command(
                "submit", course_id="46CXUWNA", homework_id="4280843",
                file="/tmp/fixture.py"),
            ["educoder", "submit", "--course", "46CXUWNA",
             "--homework", "4280843", "--file", "/tmp/fixture.py", "--json"])


class SafetyTests(unittest.TestCase):
    def test_cookie_and_password_never_appear_in_logs(self):
        record = {
            "owner": "fixture",
            "password": "secret-password-123",
            "cookie": "_educoder_session=abcdef123456; autologin_trustie=xyz987",
            "note": "login ok _educoder_session=abcdef123456",
            "nested": {"session": "session-value-123456"},
        }
        cleaned = adapter.sanitize_log(record)
        text = str(cleaned)
        self.assertNotIn("secret-password-123", text)
        self.assertNotIn("abcdef123456", text)
        self.assertNotIn("session-value-123456", text)
        self.assertIn("***", text)
        self.assertEqual(cleaned["owner"], "fixture")

    def test_shared_default_profile_is_forbidden(self):
        with self.assertRaises(ValueError):
            adapter.build_platform_account_record(
                "alice", "a99", "default", "/srv/state/educoder-cli-account-a99")
        with self.assertRaises(ValueError):
            adapter.build_platform_account_record(
                "alice", "a99", "shared", "/srv/state/educoder-cli-account-a99")
        record = adapter.build_platform_account_record(
            "alice", "a99", "pfa123317f0eb",
            "/srv/state/educoder-cli-account-a99",
            student_id="26203030121", user_id=4021164)
        self.assertEqual(record["browser_profile_id"], "pfa123317f0eb")
        self.assertFalse(record["verified"])

    def test_per_account_credential_dir(self):
        base = Path(tempfile.mkdtemp())
        directory = adapter.credential_dir("a99", base)
        self.assertEqual(directory, base / "educoder-cli-account-a99")
        with self.assertRaises(ValueError):
            adapter.credential_dir("a 99", base)


class PilotViewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = self.root / 'jobs.sqlite'
        for alias in ('trial', 'smoke'):
            (self.root / ('invite-' + alias)).write_text('fixture-' + alias)
        self.app = pilot.Pilot(self.database, self.root, 0, '')

    def test_view_includes_empty_educoder_catalog_by_default(self):
        view = self.app.educoder_view('trial')
        self.assertEqual(view['state'], '未连接')
        self.assertEqual(view['courses'], [])

    def test_registered_account_and_catalog_appear_in_view(self):
        self.app.register_platform_account(
            'trial', 'a99', 'pfa123317f0eb',
            '/srv/state/educoder-cli-account-a99',
            student_id='26203030121', user_id=4021164)
        self.app.set_educoder_catalog('trial', catalog())
        view = self.app.educoder_view('trial')
        self.assertEqual(view['state'], '已连接（只读）')
        self.assertEqual(view['courses'][0]['course_id'], '46CXUWNA')
        self.assertEqual(
            view['courses'][0]['homeworks'][0]['tasks'][0]['task_id'], 't1')
        accounts = self.app.platform_accounts('trial')
        self.assertEqual(accounts[0]['browser_profile_id'], 'pfa123317f0eb')
        self.assertEqual(accounts[0]['student_id'], '26203030121')

    def test_register_rejects_shared_profile(self):
        with self.assertRaises(ValueError):
            self.app.register_platform_account(
                'trial', 'a99', 'default',
                '/srv/state/educoder-cli-account-a99')


if __name__ == '__main__':
    unittest.main()
