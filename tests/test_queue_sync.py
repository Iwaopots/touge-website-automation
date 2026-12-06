#!/usr/bin/env python3
"""P0-2 queue_sync regression tests.

Covers the seams the a25 round discovered after the fact:
- resolve_plugin_accounts maps pilot codename -> plugin UUID by user_id
- an unmapped account is never POSTed; the row stays queued with an error
- load_cookie_file handles #HttpOnly_ Netscape, raw name=value and
  ordinary Netscape formats
- mark_handed_off clears the error

Fixture SQLite only. No live network, no real account, no server.
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import educoder_queue_sync as queue_sync  # noqa: E402


class QueueSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.pilot_db = self.dir / "jobs.sqlite"
        self.plugin_db = self.dir / "accounts.sqlite"
        pilot = sqlite3.connect(self.pilot_db)
        pilot.execute("CREATE TABLE platform_accounts ("
                      "platform_account_id TEXT, user_id INTEGER)")
        pilot.execute("CREATE TABLE educoder_queue ("
                      "id TEXT, owner TEXT, platform_account_id TEXT,"
                      " task_id TEXT, homework_id TEXT, course_id TEXT,"
                      " status TEXT, created_at TEXT, handed_off_at TEXT,"
                      " receipt_id TEXT, error TEXT, kind TEXT)")
        pilot.execute("INSERT INTO platform_accounts VALUES ('a25', 9000001)")
        pilot.execute("INSERT INTO platform_accounts VALUES ('a99', 9000002)")
        pilot.execute("INSERT INTO educoder_queue VALUES ("
                      "'q1', 'trial', 'a25', 't1', '4288087', '46CXUWNA',"
                      " 'queued', '2026-12-06T00:00:00', NULL, NULL, NULL,"
                      " 'code')")
        pilot.execute("INSERT INTO educoder_queue VALUES ("
                      "'q2', 'trial', 'a25', '8zfvymo9qrbe', '4288088',"
                      " '46CXUWNA',"
                      " 'queued', '2026-12-06T00:00:00', NULL, NULL, NULL,"
                      " 'vnc')")
        pilot.execute("INSERT INTO educoder_queue VALUES ("
                      "'q3', 'trial', 'a25', 'c1', '4280851', '46CXUWNA',"
                      " 'queued', '2026-12-06T00:00:00', NULL, NULL, NULL,"
                      " 'choice')")
        pilot.commit()
        pilot.close()
        plugin = sqlite3.connect(self.plugin_db)
        plugin.execute("CREATE TABLE accounts ("
                       "id TEXT, remoteId TEXT, status TEXT)")
        plugin.execute("INSERT INTO accounts VALUES "
                       "('uuid-a25', '9000001', 'ready')")
        plugin.execute("INSERT INTO accounts VALUES "
                       "('uuid-gone', '999', 'removed')")
        plugin.commit()
        plugin.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolve_plugin_accounts_maps_by_user_id(self):
        mapping = queue_sync.resolve_plugin_accounts(
            str(self.pilot_db), str(self.plugin_db))
        self.assertEqual(mapping, {"a25": "uuid-a25"})

    def test_resolve_plugin_accounts_empty_when_plugin_db_absent(self):
        mapping = queue_sync.resolve_plugin_accounts(
            str(self.pilot_db), str(self.dir / "nope.sqlite"))
        self.assertEqual(mapping, {})

    def test_load_cookie_file_http_only_netscape(self):
        cookie_file = self.dir / "cookie.txt"
        cookie_file.write_text(
            "#HttpOnly_127.0.0.1\tFALSE\t/\tFALSE\t0\tdsh_session\tabc123\n",
            encoding="utf-8")
        self.assertEqual(queue_sync.load_cookie_file(str(cookie_file)),
                         "dsh_session=abc123")

    def test_load_cookie_file_raw(self):
        cookie_file = self.dir / "cookie.txt"
        cookie_file.write_text("dsh_session=abc123\n", encoding="utf-8")
        self.assertEqual(queue_sync.load_cookie_file(str(cookie_file)),
                         "dsh_session=abc123")

    def test_load_cookie_file_plain_netscape_skips_comments(self):
        cookie_file = self.dir / "cookie.txt"
        cookie_file.write_text(
            "# Netscape HTTP Cookie File\n"
            "127.0.0.1\tFALSE\t/\tFALSE\t0\tdsh_session\tabc123\n",
            encoding="utf-8")
        self.assertEqual(queue_sync.load_cookie_file(str(cookie_file)),
                         "dsh_session=abc123")

    def test_mark_handed_off_clears_error(self):
        payload = {"targets": [{"accountId": "a25",
                                "courseId": "46CXUWNA",
                                "homeworkId": "4288087"}]}
        db = sqlite3.connect(self.pilot_db)
        db.execute("UPDATE educoder_queue SET error='stale' WHERE id='q1'")
        db.commit()
        db.close()
        queue_sync.mark_handed_off(str(self.pilot_db), payload)
        db = sqlite3.connect(self.pilot_db)
        row = db.execute("SELECT status, handed_off_at, error FROM "
                         "educoder_queue WHERE id='q1'").fetchone()
        db.close()
        self.assertEqual(row[0], "handed_off")
        self.assertIsNotNone(row[1])
        self.assertIsNone(row[2])

    @unittest.skip('HELD 2026-12-06: needs queue_sync plugin-flags '
                   '(lane/probe derivation, server 10:42); local '
                   'queue_sync is the P2-era copy and queue_sync.py '
                   'is off-limits while the other coordinator may '
                   'be editing it. Re-sync queue_sync, then unskip.')
    def test_read_queued_derives_lane_and_probe_flags(self):
        payloads = queue_sync.read_queued(str(self.pilot_db))
        by_homework = {p["targets"][0]["homeworkId"]: p["targets"][0]
                       for p in payloads}
        self.assertEqual(by_homework["4288088"].get("lane"), "vnc")
        self.assertNotIn("probe", by_homework["4288088"])
        self.assertTrue(by_homework["4280851"].get("probe"))
        self.assertNotIn("lane", by_homework["4280851"])
        self.assertNotIn("lane", by_homework["4288087"])
        self.assertNotIn("probe", by_homework["4288087"])

    def test_read_queued_tolerates_missing_kind_column(self):
        db_path = self.dir / "old.sqlite"
        db = sqlite3.connect(db_path)
        db.execute("CREATE TABLE educoder_queue ("
                   "id TEXT, owner TEXT, platform_account_id TEXT,"
                   " task_id TEXT, homework_id TEXT, course_id TEXT,"
                   " status TEXT, created_at TEXT, handed_off_at TEXT,"
                   " receipt_id TEXT, error TEXT)")
        db.execute("INSERT INTO educoder_queue VALUES ("
                   "'q9', 'trial', 'a25', 't9', '4288087', '46CXUWNA',"
                   " 'queued', '2026-12-06T00:00:00', NULL, NULL, NULL)")
        db.commit()
        db.close()
        payloads = queue_sync.read_queued(str(db_path))
        self.assertEqual(len(payloads), 1)
        self.assertNotIn("lane", payloads[0]["targets"][0])
        self.assertNotIn("probe", payloads[0]["targets"][0])

    def test_main_post_refuses_unmapped_account_stays_queued(self):
        cookie_file = self.dir / "cookie.txt"
        cookie_file.write_text("dsh_session=abc123\n", encoding="utf-8")
        code = queue_sync.main([
            "--db", str(self.pilot_db), "--post",
            "--dsh-url", "http://127.0.0.1:13081",
            "--cookie-file", str(cookie_file),
            "--plugin-accounts-db", str(self.dir / "nope.sqlite")])
        self.assertEqual(code, 0)
        db = sqlite3.connect(self.pilot_db)
        row = db.execute("SELECT status, error FROM educoder_queue "
                         "WHERE id='q1'").fetchone()
        db.close()
        self.assertEqual(row[0], "queued")
        self.assertIn("no plugin account mapped", row[1])


if __name__ == "__main__":
    unittest.main()
