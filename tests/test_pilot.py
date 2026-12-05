import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import pilot


class PilotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = self.root / 'jobs.sqlite'
        for alias in ('trial', 'smoke'):
            (self.root / ('invite-' + alias)).write_text('fixture-' + alias)
        self.sms = Mock()
        self.app = pilot.Pilot(self.database, self.root, 0, '', self.sms)
        self.alice_invite = self.app.admin_update('trial', 'alice', 2, False, True)
        self.app.admin_update('trial', 'bob', 0, False, False)

    def wait_for_status(self, job_id, expected):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            job = self.app.jobs('alice', job_id)[0]
            if job['status'] == expected:
                return job
            time.sleep(0.02)
        self.fail(f'{job_id} did not reach {expected}: {job["status"]}')

    def test_invitation_password_and_revocation(self):
        first = self.app.login(self.alice_invite)
        self.assertEqual(self.app.owner(first), 'alice')
        self.assertIsNone(self.app.login(self.alice_invite))
        self.app.set_password('alice', 'fixture-password-2026', '')
        session = self.app.login_password('alice', 'fixture-password-2026')
        self.assertEqual(self.app.owner(session), 'alice')
        with self.assertRaises(PermissionError):
            self.app.admin_update('alice', 'bob', 9, False, True)
        self.app.admin_update('trial', 'alice', 2, True, False)
        self.assertIsNone(self.app.owner(first))
        self.assertIsNone(self.app.owner(session))
        self.assertIsNone(self.app.login_password('alice', 'fixture-password-2026'))

    def test_sms_code_expires_after_use_and_respects_throttle(self):
        phone = '+8613800000000'
        self.app.admin_update('trial', 'alice', 2, False, False, phone)
        self.app.send_code(phone)
        self.app.send_code(phone)
        self.sms.send.assert_called_once()
        recipient, code = self.sms.send.call_args.args
        self.assertEqual(recipient, phone)
        self.assertIsNone(self.app.login_sms(phone, '000000' if code != '000000' else '000001'))
        self.assertEqual(self.app.owner(self.app.login_sms(phone, code)), 'alice')
        self.assertIsNone(self.app.login_sms(phone, code))

    def test_batch_deduplicates_and_queued_cancel_releases_quota(self):
        entered = threading.Event()
        finish = threading.Event()
        self.addCleanup(finish.set)

        def execute(_port, _token, exercise, _cancelled):
            entered.set()
            self.assertTrue(finish.wait(8))
            return 'session-fixture', len(pilot.EXERCISES[exercise]['cases']), 'fixture-source'

        with patch.object(pilot, 'run_dsh', side_effect=execute):
            first = self.app.enqueue('alice', ('clamp',))[0]
            self.assertTrue(entered.wait(4))
            repeat, queued, refused = self.app.enqueue('alice', pilot.EXERCISES)
            self.assertEqual(repeat['id'], first['id'])
            self.assertFalse(repeat['created'])
            self.assertTrue(queued['created'])
            self.assertEqual(refused['reason'], '额度不足')
            self.assertEqual(self.app.quota('alice'), 2)
            self.assertEqual(self.app.jobs('bob', first['id']), [])
            self.assertFalse(self.app.cancel('bob', queued['id']))
            self.assertTrue(self.app.cancel('alice', queued['id']))
            self.assertEqual(self.app.quota('alice'), 1)
            retry = self.app.enqueue('alice', ('max_pair',), queued['id'])[0]
            self.assertTrue(retry['created'])
            self.assertEqual(self.app.enqueue('alice', ('max_pair',), queued['id'])[0]['id'], retry['id'])
            finish.set()
            self.wait_for_status(first['id'], 'passed')
            self.wait_for_status(retry['id'], 'passed')
            self.assertEqual(self.app.quota('alice'), 2)

        restarted = pilot.Pilot(self.database, self.root, 0, '')
        self.assertEqual(restarted.jobs('alice', first['id'])[0]['dsh_session'], 'session-fixture')
        self.assertEqual(restarted.quota('alice'), 2)

    def test_running_cancel_survives_late_model_result(self):
        entered = threading.Event()
        observed_cancel = threading.Event()
        finish = threading.Event()
        self.addCleanup(finish.set)

        def execute(_port, _token, _exercise, cancelled):
            entered.set()
            if cancelled.wait(4):
                observed_cancel.set()
            finish.wait(4)
            return 'session-late', 6, 'fixture-source'

        with patch.object(pilot, 'run_dsh', side_effect=execute):
            task = self.app.enqueue('alice', ('clamp',))[0]
            self.assertTrue(entered.wait(4))
            self.assertTrue(self.app.cancel('alice', task['id']))
            self.assertTrue(observed_cancel.wait(4))
            finish.set()
            with self.app.worker_lock:
                job = self.app.jobs('alice', task['id'])[0]
                self.assertEqual(job['status'], 'cancelled')
                self.assertIsNone(job['dsh_session'])
                self.assertEqual(self.app.quota('alice'), 1)

    def test_legacy_receipt_is_preserved_on_storage_migration(self):
        old = self.root / 'legacy.sqlite'
        with closing(sqlite3.connect(old)) as db, db:
            db.executescript("""
                CREATE TABLE jobs (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, status TEXT NOT NULL,
                    started_at TEXT NOT NULL, ended_at TEXT, dsh_session TEXT,
                    passed INTEGER, source_hash TEXT, error TEXT,
                    loaded_model TEXT NOT NULL, reasoning TEXT NOT NULL
                );
                CREATE UNIQUE INDEX one_active_or_passed ON jobs(owner)
                    WHERE status IN ('queued','running','passed');
                INSERT INTO jobs VALUES (
                    'legacy-id','trial','passed','started','ended','session-legacy',
                    6,NULL,NULL,'deepseek-v4.1-flash','max'
                );
            """)
        migrated = pilot.Pilot(old, self.root, 0, '')
        job = migrated.jobs('trial', 'legacy-id')[0]
        self.assertEqual((job['exercise'], job['total'], job['passed']), ('clamp', 6, 6))
        self.assertEqual(job['dsh_session'], 'session-legacy')
        self.assertEqual(migrated.quota('trial'), 0)


class GraderTests(unittest.TestCase):
    def test_pure_result_is_graded_and_boolean_type_matters(self):
        passed, _ = pilot.grade('def is_even(value: int) -> bool:\n    return value % 2 == 0', 'is_even')
        self.assertEqual(passed, 5)
        passed, _ = pilot.grade('def is_even(value):\n    return 1', 'is_even')
        self.assertEqual(passed, 0)

    def test_grader_rejects_source_outside_the_exercise_subset(self):
        samples = (
            'def is_even(value):\n    return open("fixture.txt")',
            'def is_even(value: open("fixture.txt")):\n    return False',
            'def is_even(value):\n    return is_even(value)',
        )
        for sample in samples:
            with self.subTest(sample=sample), self.assertRaises(pilot.InvalidSolution):
                pilot.grade(sample, 'is_even')


if __name__ == '__main__':
    unittest.main()
