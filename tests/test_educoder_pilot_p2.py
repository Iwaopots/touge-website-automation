#!/usr/bin/env python3
"""P2 pilot tests: batch spool, choice dispatch, factory resolution,
background catalog refresh.

Fixture data only. No live network, no real account, no credential,
no server.
"""

import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import educoder_catalog  # noqa: E402
import pilot  # noqa: E402
from test_educoder_submit import (  # noqa: E402
    ScriptedSource,
    catalog,
    passed_score,
    running_score,
)


class FakeFactory:
    """Stands in for LiveEducoderSourceFactory."""

    def __init__(self):
        self.sources = {}
        self.resolved = []

    def for_account(self, account_id):
        self.resolved.append(account_id)
        if account_id not in self.sources:
            self.sources[account_id] = ScriptedSource(scores={
                "t1": [running_score("t1"), passed_score("t1")]})
        return self.sources[account_id]


class PilotP2Tests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = self.root / 'jobs.sqlite'
        for alias in ('trial', 'smoke'):
            (self.root / ('invite-' + alias)).write_text('fixture-' + alias)
        self.app = pilot.Pilot(self.database, self.root, 0, '')
        self.app.register_platform_account(
            'trial', 'a99', 'pfa123317f0eb',
            '/srv/state/educoder-cli-account-a99',
            student_id='26203030121', user_id=4021164)
        self.app.set_educoder_catalog('trial', catalog())

    def test_enqueue_queues_executable_only(self):
        result = self.app.enqueue_educoder_batch(
            'trial', 'a99', ['t1', 't2', 't3', 't4', 't5'])
        self.assertEqual(result['queued_ids'], ['t1', 't3'])
        self.assertEqual(result['queued_count'], 2)
        self.assertEqual(result['skipped_full_count'], 1)
        self.assertEqual(result['blocked_count'], 2)
        queued = self.app.educoder_queue('trial')
        self.assertEqual({row['task_id'] for row in queued}, {'t1', 't3'})
        self.assertTrue(all(row['status'] == 'queued' for row in queued))

    def test_enqueue_is_idempotent(self):
        first = self.app.enqueue_educoder_batch('trial', 'a99', ['t1'])
        second = self.app.enqueue_educoder_batch('trial', 'a99', ['t1'])
        self.assertEqual(first['queued_count'], 1)
        self.assertEqual(second['queued_count'], 0)
        self.assertEqual(len(self.app.educoder_queue('trial')), 1)

    def test_enqueue_queues_vnc_lane_pilot_task(self):
        tasks = catalog()
        tasks[0]['homeworks'][0]['tasks'].append({
            "task_id": "8zfvymo9qrbe", "homework_id": "4288088",
            "course_id": "46CXUWNA", "title": "开发自己的 mysh 程序",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "vnc",
            "deadline": "2026-12-31T23:59:00"})
        tasks[0]['homeworks'][0]['tasks'].append({
            "task_id": "m-other", "homework_id": "4288088",
            "course_id": "46CXUWNA", "title": "另一图形化",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "manual",
            "deadline": "2026-12-31T23:59:00"})
        self.app.set_educoder_catalog('trial', tasks)
        result = self.app.enqueue_educoder_batch(
            'trial', 'a99', ['8zfvymo9qrbe', 'm-other'])
        self.assertEqual(result['queued_ids'], ['8zfvymo9qrbe'])
        self.assertEqual(result['queued_count'], 1)
        self.assertEqual(result['blocked_ids'], ['m-other'])

    def test_enqueue_stores_task_kind(self):
        tasks = catalog()
        tasks[0]['homeworks'][0]['tasks'].append({
            "task_id": "8zfvymo9qrbe", "homework_id": "4288088",
            "course_id": "46CXUWNA", "title": "开发自己的 mysh 程序",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "vnc",
            "deadline": "2026-12-31T23:59:00+08:00"})
        tasks[0]['homeworks'][0]['tasks'].append({
            "task_id": "c1", "homework_id": "4280851",
            "course_id": "46CXUWNA", "title": "选择题",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "choice",
            "deadline": "2026-12-31T23:59:00+08:00"})
        self.app.set_educoder_catalog('trial', tasks)
        result = self.app.enqueue_educoder_batch(
            'trial', 'a99', ['t1', '8zfvymo9qrbe', 'c1'])
        self.assertEqual(result['queued_count'], 3)
        kinds = {row['task_id']: row['kind']
                 for row in self.app.educoder_queue('trial')}
        self.assertEqual(kinds, {'t1': 'code', '8zfvymo9qrbe': 'vnc',
                                 'c1': 'choice'})

    def test_pilot_init_adds_kind_column_to_old_queue_table(self):
        import sqlite3
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        database = root / 'jobs.sqlite'
        for alias in ('trial', 'smoke'):
            (root / ('invite-' + alias)).write_text('fixture-' + alias)
        db = sqlite3.connect(database)
        db.executescript(
            "CREATE TABLE educoder_queue ("
            " id TEXT PRIMARY KEY, owner TEXT NOT NULL,"
            " platform_account_id TEXT NOT NULL, task_id TEXT NOT NULL,"
            " homework_id TEXT NOT NULL, course_id TEXT NOT NULL,"
            " status TEXT NOT NULL DEFAULT 'queued',"
            " created_at TEXT NOT NULL, handed_off_at TEXT,"
            " receipt_id TEXT, error TEXT);")
        db.commit()
        db.close()
        pilot.Pilot(database, root, 0, '')
        db = sqlite3.connect(database)
        columns = {row[1] for row in
                   db.execute("PRAGMA table_info(educoder_queue)").fetchall()}
        db.close()
        self.assertIn('kind', columns)

    def test_direct_submit_refuses_vnc_lane_task_without_writes(self):
        tasks = catalog()
        tasks[0]['homeworks'][0]['tasks'].append({
            "task_id": "8zfvymo9qrbe", "homework_id": "4288088",
            "course_id": "46CXUWNA", "title": "开发自己的 mysh 程序",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "vnc",
            "deadline": "2026-12-31T23:59:00"})
        self.app.set_educoder_catalog('trial', tasks)
        source = ScriptedSource()
        source.tasks["8zfvymo9qrbe"] = {
            "task_id": "8zfvymo9qrbe", "homework_id": "4288088",
            "course_id": "46CXUWNA", "title": "开发自己的 mysh 程序",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "vnc"}
        self.app.educoder_source = source
        receipt = self.app.submit_educoder_task(
            'trial', 'a99', '8zfvymo9qrbe', 'int main() { return 0; }')
        self.assertEqual(receipt['status'], 'refused')
        self.assertEqual(receipt['attempts'], 0)
        self.assertEqual(source.save_calls, [])
        self.assertEqual(source.start_calls, [])
        self.assertEqual(source.choose_calls, [])

    def test_enqueue_wrong_owner_forbidden(self):
        with self.assertRaises(PermissionError):
            self.app.enqueue_educoder_batch('smoke', 'a99', ['t1'])
        self.assertEqual(self.app.educoder_queue('smoke'), [])

    def test_choice_task_dispatches_to_submit_choices(self):
        tasks = catalog()
        tasks[0]['homeworks'][0]['tasks'].append({
            "task_id": "c1", "homework_id": "4280843",
            "course_id": "46CXUWNA", "title": "选择题",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "choice",
            "deadline": "2026-12-31T20:42:00+08:00"})
        self.app.set_educoder_catalog('trial', tasks)
        source = ScriptedSource(scores={
            "c1": [running_score("c1"), passed_score("c1")]})
        source.tasks["c1"] = {
            "task_id": "c1", "homework_id": "4280843",
            "course_id": "46CXUWNA", "title": "选择题",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "choice"}
        self.app.educoder_source = source
        receipt = self.app.submit_educoder_task(
            'trial', 'a99', 'c1', '', answers=['A', 'B'])
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(source.choose_calls, [('c1', ['A', 'B'])])
        self.assertEqual(source.save_calls, [])

    def _choice_catalog(self, task_id, kind):
        tasks = catalog()
        tasks[0]['homeworks'][0]['tasks'].append({
            "task_id": task_id, "homework_id": "4280843",
            "course_id": "46CXUWNA", "title": "选择题",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": kind,
            "deadline": "2026-12-31T20:42:00+08:00"})
        self.app.set_educoder_catalog('trial', tasks)

    def _choice_source(self, task_id, **kwargs):
        source = ScriptedSource(**kwargs)
        source.tasks[task_id] = {
            "task_id": task_id, "homework_id": "4280843",
            "course_id": "46CXUWNA", "title": "选择题",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "choice"}
        return source

    def test_choice_task_without_answers_runs_probe_route(self):
        # No answers supplied: the probe-harvest route runs instead of
        # raising. Published answers are submitted directly (1 submit).
        self._choice_catalog('c1', 'choice')
        source = self._choice_source(
            'c1', scores={"c1": [passed_score("c1")]},
            choose_response={"status": 0, "choose_correct_num": 2,
                             "challenge_chooses_count": 2},
            choice_detail={
                "chooses": [{}, {}],
                "choose_test_cases": {"test_sets": [
                    {"position": 1, "standard_answer": "B"},
                    {"position": 2, "standard_answer": "C"}]}})
        self.app.educoder_source = source
        receipt = self.app.submit_educoder_task('trial', 'a99', 'c1', '')
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(source.choose_calls, [('c1', ['B', 'C'])])
        self.assertEqual(source.save_calls, [])

    def test_choice_task_without_answers_probe_refused_when_no_detail(self):
        self._choice_catalog('c1', 'choice')
        source = self._choice_source(
            'c1', scores={"c1": [passed_score("c1")]})
        self.app.educoder_source = source
        receipt = self.app.submit_educoder_task('trial', 'a99', 'c1', '')
        self.assertEqual(receipt['status'], 'refused')
        self.assertIn('探针', receipt['error'])
        self.assertEqual(source.choose_calls, [])
        self.assertEqual(source.save_calls, [])

    def test_manual_task_refused_without_any_write(self):
        self._choice_catalog('m1', 'manual')
        source = ScriptedSource(scores={"m1": [passed_score("m1")]})
        source.tasks["m1"] = {
            "task_id": "m1", "homework_id": "4280843",
            "course_id": "46CXUWNA", "title": "图形化",
            "old_score": 0, "max_score": 100, "status": "unstarted",
            "kind": "manual"}
        self.app.educoder_source = source
        receipt = self.app.submit_educoder_task(
            'trial', 'a99', 'm1', "print('fixture')\n")
        self.assertEqual(receipt['status'], 'refused')
        self.assertIn('VNC', receipt['error'])
        self.assertEqual(source.save_calls, [])
        self.assertEqual(source.choose_calls, [])
        self.assertEqual(source.start_calls, [])

    def test_run_report_written_after_submit(self):
        factory = FakeFactory()
        self.app.educoder_source = factory
        receipt = self.app.submit_educoder_task(
            'trial', 'a99', 't1', "print('fixture')\n")
        self.assertEqual(receipt['status'], 'passed')
        run_date = receipt['submitted_at'][:10]
        result_path = (self.root / 'runs' / 'trial' / run_date
                       / 'result.json')
        report_path = (self.root / 'runs' / 'trial' / run_date
                       / 'REPORT.md')
        self.assertTrue(result_path.is_file())
        self.assertTrue(report_path.is_file())
        import json
        items = json.loads(result_path.read_text(encoding='utf-8'))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['status'], 'submitted')
        self.assertEqual(items[0]['level_id'], 't1')
        latest = self.app.latest_educoder_run_report('trial')
        self.assertEqual(latest['run_date'], run_date)
        self.assertEqual(len(latest['items']), 1)
        self.assertIn('运行报告', latest['report_md'])

    def test_factory_source_resolved_per_account(self):
        factory = FakeFactory()
        self.app.educoder_source = factory
        receipt = self.app.submit_educoder_task(
            'trial', 'a99', 't1', "print('fixture')\n")
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(factory.resolved, ['a99'])

    def test_refresh_runs_in_background_and_sets_catalog(self):
        calls = {}

        def fake_scan(source, account):
            calls['account'] = account
            time.sleep(0.05)
            return catalog(), {"courses": 1, "homeworks": 1, "tasks": 5,
                               "unopened_homeworks": []}

        real_scan = educoder_catalog.scan_catalog
        educoder_catalog.scan_catalog = fake_scan
        try:
            factory = FakeFactory()
            self.app.educoder_source = factory
            state = self.app.refresh_educoder_catalog('trial', 'a99')
            self.assertEqual(state['state'], 'running')
            again = self.app.refresh_educoder_catalog('trial', 'a99')
            self.assertEqual(again['state'], 'running')
            deadline = time.monotonic() + 5
            while (self.app.educoder_refresh_status('trial')['state']
                   == 'running' and time.monotonic() < deadline):
                time.sleep(0.05)
            final = self.app.educoder_refresh_status('trial')
            self.assertEqual(final['state'], 'done')
            self.assertEqual(final['report']['tasks'], 5)
            self.assertEqual(calls['account'], 'a99')
            self.assertEqual(factory.resolved, ['a99'])
        finally:
            educoder_catalog.scan_catalog = real_scan

    def test_refresh_without_source_fails_cleanly(self):
        self.app.educoder_source = None
        state = self.app.refresh_educoder_catalog('trial', 'a99')
        deadline = time.monotonic() + 5
        while (self.app.educoder_refresh_status('trial')['state']
               == 'running' and time.monotonic() < deadline):
            time.sleep(0.05)
        final = self.app.educoder_refresh_status('trial')
        self.assertEqual(final['state'], 'failed')
        self.assertIn('提交来源未配置', final['error'])

    def test_platform_account_by_id(self):
        row = self.app.platform_account_by_id('a99')
        self.assertEqual(row['owner'], 'trial')
        self.assertEqual(row['login_state_dir'],
                         '/srv/state/educoder-cli-account-a99')
        self.assertIsNone(self.app.platform_account_by_id('missing'))


if __name__ == '__main__':
    unittest.main()
