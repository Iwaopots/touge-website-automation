#!/usr/bin/env python3
"""Private collaborator pilot for real DSH Python exercises."""

import ast
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from sms import TencentSms

import educoder_adapter

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / 'runtime/node_modules'
MODEL_CONFIG = ROOT / 'opencode-go.yml'
MODEL = 'deepseek-v4.1-flash'
ORIGIN = os.environ.get('TOUGE_ORIGIN', 'http://127.0.0.1:13089')
HOST = urlsplit(ORIGIN).netloc
SECURE_COOKIE = '; Secure' if ORIGIN.startswith('https://') else ''
EXERCISES = {
    'clamp': {
        'title': '数值范围限制', 'args': ['value', 'lower', 'upper'],
        'prompt': 'Write clamp(value, lower, upper) for lower <= upper. Constrain value to the interval.',
        'cases': [((-1, 0, 8), 0), ((9, 0, 8), 8), ((3, 0, 8), 3),
                  ((0, 0, 8), 0), ((8, 0, 8), 8), ((1, 2, 2), 2)],
    },
    'max_pair': {
        'title': '两数取较大值', 'args': ['left', 'right'],
        'prompt': 'Write max_pair(left, right) to return the larger of two integers.',
        'cases': [((3, 8), 8), ((9, 1), 9), ((4, 4), 4), ((-9, -1), -1), ((0, -1), 0)],
    },
    'is_even': {
        'title': '判断整数是否为偶数', 'args': ['value'],
        'prompt': 'Write is_even(value) to return a Python bool: true iff the integer is divisible by 2.',
        'cases': [((0,), True), ((1,), False), ((8,), True), ((-4,), True), ((-9,), False)],
    },
}
MEMBER_NAME = re.compile(r'[a-z][a-z0-9_-]{2,23}')
PHONE = re.compile(r'\+861[3-9][0-9]{9}')
UI = (ROOT / 'index.html').read_bytes()


class InvalidSolution(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def event_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for child in value:
            yield from event_strings(child)
    elif isinstance(value, dict):
        for child in value.values():
            yield from event_strings(child)


def grade(source, exercise_id):
    fenced = re.search(r'```(?:python)?\s*([\s\S]+?)```', source)
    code = (fenced.group(1) if fenced else source).strip()
    if len(code) > 2048:
        raise InvalidSolution('source too large')
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise InvalidSolution('invalid Python syntax') from exc
    allowed = (ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return,
               ast.Call, ast.Name, ast.Load, ast.If, ast.IfExp, ast.Compare,
               ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.BoolOp, ast.And,
               ast.Or, ast.Constant, ast.UnaryOp, ast.USub, ast.Not,
               ast.BinOp, ast.Mod, ast.NotEq)
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        raise InvalidSolution('expected one function')
    fn = tree.body[0]
    args = fn.args
    exercise = EXERCISES[exercise_id]
    if (fn.name != exercise_id or fn.decorator_list or args.defaults
            or args.kw_defaults or args.vararg or args.kwarg or args.posonlyargs
            or args.kwonlyargs or [a.arg for a in args.args] != exercise['args']):
        raise InvalidSolution('unexpected function signature')
    annotations = [fn.returns, *(arg.annotation for arg in args.args)]
    if any(a is not None and (not isinstance(a, ast.Name) or a.id not in {'int', 'bool'})
           for a in annotations):
        raise InvalidSolution('unsupported type annotation')
    fn.returns = None
    for arg in args.args:
        arg.annotation = None
    if ast.get_docstring(fn, clean=False) is not None:
        fn.body.pop(0)
    if not fn.body:
        raise InvalidSolution('empty function')
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            raise InvalidSolution('unsupported AST operation ' + type(node).__name__)
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in ('min', 'max'):
                raise InvalidSolution('unexpected function call')
        if isinstance(node, ast.Constant):
            if type(node.value) not in (int, bool) or abs(node.value) > 10**9:
                raise InvalidSolution('unsupported constant')
    scope = {'__builtins__': {'min': min, 'max': max}}
    exec(compile(tree, '<pilot-exercise>', 'exec'), scope)
    passed = 0
    for values, expected in exercise['cases']:
        actual = scope[exercise_id](*values)
        passed += type(actual) is type(expected) and actual == expected
    return passed, digest(code)


def stop_dsh(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.communicate(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()


def run_dsh(relay_port, relay_token, exercise_id, cancelled):
    with tempfile.TemporaryDirectory(prefix='touge-dsh-') as directory:
        temp = Path(directory)
        dsh_home = temp / '.dsh'
        profile = dsh_home / 'profiles/headless'
        profile.mkdir(parents=True)
        (profile / 'node_modules').symlink_to(RUNTIME, target_is_directory=True)
        model_yaml = MODEL_CONFIG.read_text()
        model_yaml, replaced = re.subn(
            r'(?m)^([ \t]*baseURL:).*$',
            r'\1 http://127.0.0.1:' + str(relay_port) + '/native/v1',
            model_yaml,
        )
        if replaced != 1 or 'apiKeyEnv: OPENCODE_GO_API_KEY' not in model_yaml:
            raise RuntimeError('unsupported DSH model configuration')
        patch = temp / 'model.yml'
        patch.write_text(model_yaml.replace('OPENCODE_GO_API_KEY', 'TOUGE_MODEL_TOKEN'))
        env = {
            'PATH': '/usr/local/bin:/usr/bin:/bin',
            'HOME': directory,
            'DSH_HOME': str(dsh_home),
            'DSH_TELEMETRY_DISABLED': '1',
            'DSH_DESKTOP_ENABLED': '0',
            'DSH_BROWSER_USE_ENABLED': '0',
            'TOUGE_MODEL_TOKEN': relay_token,
        }
        prompt = EXERCISES[exercise_id]['prompt'] + (
            ' Use a single function with no imports, loops, assignments, or annotations. '
            'Do not use tools or read files. Return only Python source in a Python code block.'
        )
        process = subprocess.Popen(
            [str(RUNTIME / '.bin/dsh'), 'headless', '--patch', str(patch),
             '--approval-policy', 'never', '--json', prompt],
            cwd=temp, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding='utf-8', start_new_session=True,
        )
        deadline = time.monotonic() + 75
        while True:
            if cancelled.is_set() or time.monotonic() >= deadline:
                stop_dsh(process)
                raise RuntimeError('DSH task cancelled or timed out')
            try:
                stdout, stderr = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                pass
    if process.returncode:
        hints = re.findall(r'\b(?:EACCES|EPERM|ENOENT|ENOTDIR|ERR_[A-Z_]+|[45][0-9][0-9])\b',
                           stderr)
        print('DSH subprocess failed:', process.returncode, ' '.join(sorted(set(hints))), flush=True)
        raise RuntimeError('DSH subprocess failed')
    events = [json.loads(line) for line in stdout.splitlines() if line.startswith('{')]
    texts = [value for event in events for value in event_strings(event)]
    session = next((value for value in texts if re.fullmatch(r'session-[a-zA-Z0-9_-]{8,100}', value)), None)
    candidates = [value for value in texts if 'def ' + exercise_id + '(' in value]
    if not session or not candidates:
        raise RuntimeError('DSH response missing session or source')
    failure = None
    for candidate in sorted(set(candidates), key=len, reverse=True):
        try:
            passed, source_hash = grade(candidate, exercise_id)
            return session, passed, source_hash
        except InvalidSolution as exc:
            failure = exc
    raise failure


class Pilot:
    def __init__(self, database, credentials, relay_port, relay_token, sms=None):
        self.database = database
        self.relay_port = relay_port
        self.relay_token = relay_token
        self.sms = sms
        self.sms_secret = secrets.token_bytes(32)
        self.worker_lock = threading.Lock()
        self.control_lock = threading.Lock()
        self.running = {}
        # P0 read-only Educoder catalog, kept in memory only. No live
        # source is configured here; a verified source sets it via
        # set_educoder_catalog. Nothing in this store holds a password,
        # SMS code or cookie.
        self.educoder_catalogs = {}
        # P1: verified submit source, injected by the deployment (a
        # fixture in tests). None means submit is unavailable.
        self.educoder_source = None
        # P2 server: background catalog refresh state per site identity.
        self.educoder_refresh = {}
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS invites (
                    token_hash TEXT PRIMARY KEY, owner TEXT NOT NULL, used_at TEXT
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, status TEXT NOT NULL,
                    started_at TEXT NOT NULL, ended_at TEXT, dsh_session TEXT,
                    passed INTEGER, source_hash TEXT, error TEXT,
                    loaded_model TEXT NOT NULL, reasoning TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS platform_accounts (
                    owner TEXT NOT NULL, platform_account_id TEXT NOT NULL,
                    browser_profile_id TEXT NOT NULL, login_state_dir TEXT NOT NULL,
                    student_id TEXT, user_id INTEGER,
                    verified INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (owner, platform_account_id),
                    UNIQUE (browser_profile_id)
                );
                CREATE TABLE IF NOT EXISTS educoder_receipts (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    platform_account_id TEXT NOT NULL, task_id TEXT NOT NULL,
                    homework_id TEXT NOT NULL, course_id TEXT NOT NULL,
                    old_score REAL, new_score REAL, content_score REAL,
                    registered_score REAL, status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    submitted_at TEXT NOT NULL, error TEXT
                );
                -- P2 server: batch spool. The pilot owns this table; the
                -- DSH plugin's queue.sqlite is exclusively owned by the
                -- running plugin (EXCLUSIVE lock) and is never written
                -- here. Handoff to the plugin goes through its
                -- /dsh-educoder/api (allocate) once a live instance
                -- exists; until then rows stay queued and visible.
                CREATE TABLE IF NOT EXISTS educoder_queue (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    platform_account_id TEXT NOT NULL, task_id TEXT NOT NULL,
                    homework_id TEXT NOT NULL, course_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    created_at TEXT NOT NULL, handed_off_at TEXT,
                    receipt_id TEXT, error TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS educoder_queue_active
                    ON educoder_queue(owner, platform_account_id, task_id)
                    WHERE status IN ('queued', 'handed_off', 'running');
                CREATE TABLE IF NOT EXISTS members (
                    owner TEXT PRIMARY KEY, role TEXT NOT NULL DEFAULT 'collaborator',
                    quota INTEGER NOT NULL DEFAULT 6, password_hash TEXT, disabled INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS password_failures (
                    owner TEXT PRIMARY KEY, window_started INTEGER NOT NULL, failures INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sms_requests (
                    id INTEGER PRIMARY KEY, phone TEXT NOT NULL, sent INTEGER NOT NULL,
                    code_hash TEXT, attempts INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS sms_requests_lookup ON sms_requests(phone, sent);
            """)
            queue_columns = {row['name'] for row in db.execute('PRAGMA table_info(educoder_queue)')}
            if 'kind' not in queue_columns:
                db.execute('ALTER TABLE educoder_queue ADD COLUMN kind TEXT')
            job_columns = {row['name'] for row in db.execute('PRAGMA table_info(jobs)')}
            if 'exercise' not in job_columns:
                db.execute("ALTER TABLE jobs ADD COLUMN exercise TEXT NOT NULL DEFAULT 'clamp'")
            if 'charged' not in job_columns:
                db.execute('ALTER TABLE jobs ADD COLUMN charged INTEGER NOT NULL DEFAULT 0')
            member_columns = {row['name'] for row in db.execute('PRAGMA table_info(members)')}
            if 'phone' not in member_columns:
                db.execute('ALTER TABLE members ADD COLUMN phone TEXT')
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS member_phone ON members(phone) WHERE phone IS NOT NULL')
            db.execute('DROP INDEX IF EXISTS one_active_or_passed')
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_active_per_exercise "
                       "ON jobs(owner,exercise) WHERE status IN ('queued','running','passed')")
            db.execute("INSERT OR IGNORE INTO members (owner, role) VALUES ('trial','owner')")
            db.execute("INSERT OR IGNORE INTO members (owner) VALUES ('smoke')")
            db.execute("INSERT OR IGNORE INTO members (owner) SELECT DISTINCT owner FROM invites")
            db.execute("UPDATE jobs SET status='failed', ended_at=?, error='服务重启，任务未完成' "
                       "WHERE status IN ('queued','running')", (now(),))
            db.execute("DELETE FROM sessions WHERE expires_at <= unixepoch()")
            for owner in ('trial', 'smoke'):
                path = credentials / ('invite-' + owner)
                db.execute('INSERT OR IGNORE INTO invites VALUES (?,?,NULL)',
                           (digest(path.read_text().strip()), owner))

    def connect(self):
        db = sqlite3.connect(self.database, timeout=8)
        db.row_factory = sqlite3.Row
        return db

    def login(self, invite):
        token = secrets.token_urlsafe(32)
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT i.owner FROM invites i JOIN members m ON m.owner=i.owner '
                             'WHERE i.token_hash=? AND i.used_at IS NULL AND m.disabled=0',
                             (digest(invite),)).fetchone()
            if row is None:
                return None
            db.execute('UPDATE invites SET used_at=? WHERE token_hash=?', (now(), digest(invite)))
            db.execute('INSERT INTO sessions VALUES (?,?,unixepoch() + 28800)',
                       (digest(token), row['owner']))
        return token

    def owner(self, token):
        with closing(self.connect()) as db:
            row = db.execute('SELECT s.owner FROM sessions s JOIN members m ON m.owner=s.owner '
                             'WHERE s.token_hash=? AND s.expires_at>unixepoch() AND m.disabled=0',
                             (digest(token),)).fetchone()
            return row['owner'] if row else None

    def logout(self, token):
        with closing(self.connect()) as db, db:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (digest(token),))

    @staticmethod
    def password_hash(password, salt):
        result = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
        return salt.hex() + ':' + result.hex()

    def set_password(self, owner, password, current):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT password_hash FROM members WHERE owner=?', (owner,)).fetchone()[0]
            if old and (not current or not hmac.compare_digest(
                    self.password_hash(current, bytes.fromhex(old.split(':')[0])), old)):
                raise PermissionError('当前密码不正确')
            db.execute('UPDATE members SET password_hash=? WHERE owner=?',
                       (self.password_hash(password, secrets.token_bytes(16)), owner))
            db.execute('DELETE FROM password_failures WHERE owner=?', (owner,))

    def login_password(self, owner, password):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM password_failures WHERE window_started <= unixepoch() - 900')
            member = db.execute('SELECT password_hash FROM members WHERE owner=? AND disabled=0',
                                (owner,)).fetchone()
            failure_owner = owner if member else '__unknown__'
            attempted = db.execute('SELECT failures FROM password_failures WHERE owner=?',
                                   (failure_owner,)).fetchone()
            if attempted and attempted[0] >= 5:
                return None
            stored = member['password_hash'] if member else None
            if stored is None:
                self.password_hash(password, bytes(16))
            elif hmac.compare_digest(self.password_hash(password, bytes.fromhex(stored.split(':')[0])), stored):
                token = secrets.token_urlsafe(32)
                db.execute('DELETE FROM password_failures WHERE owner=?', (owner,))
                db.execute('INSERT INTO sessions VALUES (?,?,unixepoch() + 28800)',
                           (digest(token), owner))
                return token
            db.execute('INSERT INTO password_failures VALUES (?,unixepoch(),1) '
                       'ON CONFLICT(owner) DO UPDATE SET failures=failures+1', (failure_owner,))
            return None

    def member(self, owner):
        with closing(self.connect()) as db:
            return dict(db.execute('SELECT owner,role,quota,password_hash IS NOT NULL AS has_password '
                                   'FROM members WHERE owner=?', (owner,)).fetchone())

    def register_platform_account(self, owner, platform_account_id,
                                  browser_profile_id, login_state_dir,
                                  student_id=None, user_id=None):
        """Register one platform account for a site identity (P0).

        Site identity and platform account stay separate. The browser
        profile must be a per-account profile; the shared default
        profile is rejected by educoder_adapter, and the profile id is
        unique across accounts so two accounts can never share one.
        """
        record = educoder_adapter.build_platform_account_record(
            owner, platform_account_id, browser_profile_id, login_state_dir,
            student_id=student_id, user_id=user_id)
        with closing(self.connect()) as db, db:
            db.execute(
                'INSERT INTO platform_accounts '
                '(owner,platform_account_id,browser_profile_id,login_state_dir,'
                'student_id,user_id,verified) VALUES (?,?,?,?,?,?,0) '
                'ON CONFLICT(owner,platform_account_id) DO UPDATE SET '
                'browser_profile_id=excluded.browser_profile_id,'
                'login_state_dir=excluded.login_state_dir,'
                'student_id=excluded.student_id,user_id=excluded.user_id',
                (record['owner'], record['platform_account_id'],
                 record['browser_profile_id'], record['login_state_dir'],
                 record['student_id'], record['user_id']))
        return record

    def platform_accounts(self, owner):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(
                'SELECT owner,platform_account_id,browser_profile_id,'
                'login_state_dir,student_id,user_id,verified '
                'FROM platform_accounts WHERE owner=? ORDER BY platform_account_id',
                (owner,)).fetchall()]

    def platform_account_by_id(self, platform_account_id):
        """Look a platform account up across site identities (P2 server).

        Used by the live-source factory to resolve the per-account
        login-state directory. Returns None when not registered.
        """
        with closing(self.connect()) as db:
            row = db.execute(
                'SELECT owner,platform_account_id,browser_profile_id,'
                'login_state_dir,student_id,user_id,verified '
                'FROM platform_accounts WHERE platform_account_id=?',
                (platform_account_id,)).fetchone()
        return dict(row) if row is not None else None

    def set_educoder_catalog(self, owner, courses):
        """Set the read-only catalog for one site identity (P0).

        ``courses`` is a courses -> homeworks -> tasks list as used by
        educoder_adapter.calculate_selection. It is validated by
        flattening it; no enqueue or execution happens here.
        """
        if not isinstance(courses, list):
            raise ValueError('courses must be a list')
        educoder_adapter.flatten_tasks(courses)
        self.educoder_catalogs[owner] = courses

    def educoder_catalog(self, owner):
        return self.educoder_catalogs.get(owner, [])

    def educoder_view(self, owner):
        courses = self.educoder_catalog(owner)
        return {
            'state': '已连接（只读）' if courses else '未连接',
            'courses': courses,
            'accounts': self.platform_accounts(owner),
        }

    def educoder_preview(self, owner, selected_ids):
        """Server-side selection calculation (P1).

        Recomputes from this server's own catalog; client-supplied
        scores are never trusted. Read-only: no enqueue, no submit.
        """
        if not isinstance(selected_ids, list) or not all(
                isinstance(task_id, str) for task_id in selected_ids):
            raise ValueError('selected_ids must be a list of strings')
        return educoder_adapter.calculate_selection(
            self.educoder_catalog(owner), set(selected_ids))

    def submit_educoder_task(self, owner, platform_account_id, task_id,
                             code, source=None, answers=None):
        """Submit one Educoder task (P1 single-level, P2 choice dispatch).

        Checks that the platform account belongs to this site identity,
        finds the task in this server's catalog, then delegates to the
        adapter. Code tasks go through ``submit_single_task``; choice
        tasks (kind == 'choice' in the catalog) go through
        ``submit_choices`` with ``answers``, or the probe-harvest route
        when no answers are supplied; graphical tasks (kind ==
        'manual') are refused before any write. Every outcome --
        passed, failed, refused, unknown -- is stored as a receipt,
        and today's run report is rewritten.
        """
        submit_source = source if source is not None else self.educoder_source
        if submit_source is None:
            raise RuntimeError('提交来源未配置')
        # P2 server: the injected source may be a per-account factory.
        if hasattr(submit_source, 'for_account'):
            submit_source = submit_source.for_account(platform_account_id)
        with closing(self.connect()) as db:
            account = db.execute(
                'SELECT 1 FROM platform_accounts WHERE owner=? AND platform_account_id=?',
                (owner, platform_account_id)).fetchone()
        if account is None:
            raise PermissionError('平台账号不属于当前站点身份')
        tasks = {task.task_id: task for task in
                 educoder_adapter.flatten_tasks(self.educoder_catalog(owner))}
        task = tasks.get(task_id)
        if task is None:
            raise ValueError('作业不存在')
        kind = 'code'
        for course in self.educoder_catalog(owner):
            for homework in course.get('homeworks', []):
                for row in homework.get('tasks', []):
                    if row.get('task_id') == task_id:
                        kind = row.get('kind', 'code')
        if kind in ('manual', 'vnc'):
            # Graphical task: refused before any write. The VNC /
            # browser route (P1) owns these; never auto-submitted.
            # The VNC-lane pilot task is DSH-only too: direct pilot
            # submit refuses it the same way.
            receipt = educoder_adapter.refuse_manual(submit_source, task)
        elif kind == 'choice':
            if isinstance(answers, list) and answers:
                receipt = educoder_adapter.submit_choices(
                    submit_source, task, answers)
            else:
                # No answers supplied: probe-harvest route (no model
                # token). Refuses with a receipt when the key cannot
                # be harvested; never guesses.
                receipt = educoder_adapter.submit_choices_probe(
                    submit_source, task)
        else:
            if not isinstance(code, str) or not code.strip():
                raise ValueError('code must be a non-empty string')
            if len(code.encode('utf-8')) > educoder_adapter.MAX_CODE_BYTES:
                raise ValueError('code exceeds 64 KiB')
            receipt = educoder_adapter.submit_single_task(
                submit_source, task, code)
        receipt_id = secrets.token_hex(16)
        with closing(self.connect()) as db, db:
            db.execute(
                'INSERT INTO educoder_receipts (id,owner,platform_account_id,'
                'task_id,homework_id,course_id,old_score,new_score,'
                'content_score,registered_score,status,attempts,submitted_at,error) '
                'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (receipt_id, owner, platform_account_id, receipt['task_id'],
                 receipt['homework_id'], receipt['course_id'],
                 receipt['old_score'], receipt['new_score'],
                 receipt['content_score'], receipt['registered_score'],
                 receipt['status'], receipt['attempts'],
                 receipt['submitted_at'], receipt['error']))
        try:
            self.write_educoder_run_report(
                owner, platform_account_id, receipt['submitted_at'][:10])
        except Exception:
            # The report is a convenience read-out; the receipt is
            # already stored. Never fail a submit over it.
            pass
        return dict(receipt, id=receipt_id)

    def educoder_receipts(self, owner, receipt_id=None):
        with closing(self.connect()) as db:
            rows = db.execute(
                'SELECT id,owner,platform_account_id,task_id,homework_id,'
                'course_id,old_score,new_score,content_score,'
                'registered_score,status,attempts,submitted_at,error '
                'FROM educoder_receipts WHERE owner=? AND (? IS NULL OR id=?) '
                'ORDER BY rowid DESC LIMIT 30',
                (owner, receipt_id, receipt_id)).fetchall()
            return [dict(row) for row in rows]

    def write_educoder_run_report(self, owner, platform_account_id,
                                    run_date):
        """Write one day's per-homework run report.

        Reads this owner's receipts for ``run_date`` (from
        ``educoder_receipts``) and renders ``runs/<owner>/<date>/``
        ``result.json`` + ``REPORT.md`` via :mod:`run_report`. The
        registered score stays unknown (None) when the platform gives
        no read interface -- it is never guessed as 0. Refused
        receipts map to ``blocked`` (``manual`` when the reason is the
        graphical route); ``unknown`` maps to ``failed``.
        """
        import json

        import run_report
        titles = {task.task_id: task.title for task in
                  educoder_adapter.flatten_tasks(self.educoder_catalog(owner))}
        items = []
        for row in self.educoder_receipts(owner):
            if not str(row.get('submitted_at', '')).startswith(run_date):
                continue
            status = row['status']
            if status == 'refused':
                error = row.get('error') or ''
                status = ('manual' if error.startswith(
                    educoder_adapter.MANUAL_REASON) else 'blocked')
            elif status == 'unknown':
                status = 'failed'
            if status not in run_report.STATUS_MAP:
                continue
            items.append({
                'receipt_id': row['id'],
                'account': row['platform_account_id'],
                'course': row['course_id'],
                'homework_id': row['homework_id'],
                'level_id': row['task_id'],
                'title': titles.get(row['task_id'], row['task_id']),
                'old_score': row['old_score'],
                'new_score': row['new_score'],
                'content_score': row['content_score'],
                'registered_score': row['registered_score'],
                'attempts': row['attempts'],
                'status': status,
                'reason': row.get('error') or '未记录原因',
                'started_at': row['submitted_at'],
                'finished_at': row['submitted_at'],
                'verification': ([
                    '平台回读：新分 %s（内容分 %s，登记分未知）' % (
                        row['new_score'], row['content_score'])]
                    if status == 'passed' else []),
            })
        results = [run_report.render_result_json(item) for item in items]
        out_dir = self.database.parent / 'runs' / owner / run_date
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / 'result.json').write_text(
            json.dumps(results, ensure_ascii=False, indent=2),
            encoding='utf-8')
        (out_dir / 'REPORT.md').write_text(
            run_report.render_report_md({
                'run_date': run_date, 'account': owner,
                'items': items}),
            encoding='utf-8')
        return {'run_date': run_date, 'count': len(results)}

    def latest_educoder_run_report(self, owner):
        """Latest run report for this owner (result.json + REPORT.md)."""
        import json
        runs_dir = self.database.parent / 'runs' / owner
        if not runs_dir.is_dir():
            return {'run_date': None, 'items': [], 'report_md': None}
        dates = sorted(p.name for p in runs_dir.iterdir() if p.is_dir())
        if not dates:
            return {'run_date': None, 'items': [], 'report_md': None}
        latest = runs_dir / dates[-1]
        result_path = latest / 'result.json'
        report_path = latest / 'REPORT.md'
        items = []
        if result_path.is_file():
            items = json.loads(result_path.read_text(encoding='utf-8'))
        report_md = (report_path.read_text(encoding='utf-8')
                     if report_path.is_file() else None)
        return {'run_date': dates[-1], 'items': items,
                'report_md': report_md}

    # P2 server: catalog refresh (background) and batch spool. ------
    def _resolve_educoder_source(self, platform_account_id):
        """Resolve the live source for one platform account."""
        source = self.educoder_source
        if source is None:
            raise RuntimeError('提交来源未配置')
        if hasattr(source, 'for_account'):
            return source.for_account(platform_account_id)
        return source

    def refresh_educoder_catalog(self, owner, platform_account_id):
        """Start a background read-only catalog scan for one account.

        The scan walks course -> homework -> task chains and may take
        a minute; it runs in a daemon thread and never blocks the
        panel. Returns the current refresh state immediately.
        """
        with self.control_lock:
            state = self.educoder_refresh.get(owner)
            if state is not None and state['state'] == 'running':
                return state
            state = {'state': 'running', 'started_at': now(),
                     'finished_at': None, 'error': None, 'report': None}
            self.educoder_refresh[owner] = state

        def run():
            try:
                import educoder_catalog
                source = self._resolve_educoder_source(platform_account_id)
                catalog, report = educoder_catalog.scan_catalog(
                    source, platform_account_id)
                self.set_educoder_catalog(owner, catalog)
                state.update(state='done', finished_at=now(), report=report)
            except Exception as exc:  # reported, never raised to the panel
                state.update(state='failed', finished_at=now(),
                             error=str(exc)[:300])

        threading.Thread(target=run, daemon=True).start()
        return state

    def educoder_refresh_status(self, owner):
        return self.educoder_refresh.get(
            owner, {'state': 'idle', 'started_at': None,
                    'finished_at': None, 'error': None, 'report': None})

    def enqueue_educoder_batch(self, owner, platform_account_id, task_ids):
        """Enqueue a batch of selected tasks into the pilot spool.

        Server-side preview decides what is executable; full tasks
        are skipped and blocked tasks reported, never enqueued. The
        spool is the pilot's own table -- handoff to the DSH plugin
        happens separately (see the table comment in __init__).
        """
        if not isinstance(task_ids, list) or not all(
                isinstance(task_id, str) for task_id in task_ids):
            raise ValueError('task_ids must be a list of strings')
        with closing(self.connect()) as db:
            account = db.execute(
                'SELECT 1 FROM platform_accounts WHERE owner=? AND platform_account_id=?',
                (owner, platform_account_id)).fetchone()
        if account is None:
            raise PermissionError('平台账号不属于当前站点身份')
        preview = self.educoder_preview(owner, task_ids)
        queued = []
        tasks = {task.task_id: task for task in
                 educoder_adapter.flatten_tasks(self.educoder_catalog(owner))}
        with closing(self.connect()) as db, db:
            for task_id in preview['executable_ids']:
                task = tasks[task_id]
                cursor = db.execute(
                    'INSERT OR IGNORE INTO educoder_queue (id,owner,'
                    'platform_account_id,task_id,homework_id,course_id,'
                    'status,created_at,kind) VALUES (?,?,?,?,?,?,?,?,?)',
                    (secrets.token_hex(16), owner, platform_account_id,
                     task_id, task.homework_id, task.course_id,
                     'queued', now(), task.kind))
                if cursor.rowcount:
                    queued.append(task_id)
        return dict(preview, queued_ids=queued,
                    queued_count=len(queued))

    def educoder_queue(self, owner):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(
                'SELECT id,owner,platform_account_id,task_id,homework_id,'
                'course_id,status,created_at,handed_off_at,receipt_id,error,kind '
                'FROM educoder_queue WHERE owner=? '
                'ORDER BY created_at DESC LIMIT 50',
                (owner,)).fetchall()]

    def sms_code(self, phone, code):
        return hmac.digest(self.sms_secret, (phone + ':' + code).encode(), 'sha256').hex()

    def send_code(self, phone):
        code = f'{secrets.randbelow(1000000):06d}'
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM sms_requests WHERE sent <= unixepoch() - 86400')
            recent = db.execute('SELECT COUNT(*), MAX(sent) > unixepoch() - 90 FROM sms_requests '
                                'WHERE phone=?', (phone,)).fetchone()
            total = db.execute('SELECT COUNT(*) FROM sms_requests WHERE sent > unixepoch() - 3600').fetchone()[0]
            known = db.execute('SELECT 1 FROM members WHERE phone=? AND disabled=0', (phone,)).fetchone()
            if not known or recent[0] >= 5 or recent[1] or total >= 30:
                return
            request_id = db.execute('INSERT INTO sms_requests(phone,sent,code_hash) VALUES (?,unixepoch(),?)',
                                    (phone, self.sms_code(phone, code))).lastrowid
        try:
            self.sms.send(phone, code)
        except (OSError, ValueError, KeyError, RuntimeError):
            with closing(self.connect()) as db, db:
                db.execute('UPDATE sms_requests SET code_hash=NULL WHERE id=?', (request_id,))
            print('SMS provider did not accept the message', flush=True)

    def login_sms(self, phone, code):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            member = db.execute('SELECT owner FROM members WHERE phone=? AND disabled=0', (phone,)).fetchone()
            attempt = db.execute('SELECT id,code_hash,attempts FROM sms_requests WHERE phone=? AND '
                                 'sent > unixepoch() - 300 ORDER BY id DESC LIMIT 1', (phone,)).fetchone()
            if not member or not attempt or not attempt['code_hash'] or attempt['attempts'] >= 5:
                return None
            if not hmac.compare_digest(attempt['code_hash'], self.sms_code(phone, code)):
                db.execute('UPDATE sms_requests SET attempts=attempts+1 WHERE id=?', (attempt['id'],))
                return None
            db.execute('UPDATE sms_requests SET code_hash=NULL WHERE id=?', (attempt['id'],))
            token = secrets.token_urlsafe(32)
            db.execute('INSERT INTO sessions VALUES (?,?,unixepoch() + 28800)',
                       (digest(token), member['owner']))
            return token

    def admin_update(self, actor, target, quota, disabled, invite, phone=None):
        if self.member(actor)['role'] != 'owner' or actor == target:
            raise PermissionError('只有项目所有者可管理协作者')
        token = secrets.token_urlsafe(32) if invite else None
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT INTO members (owner,quota,disabled) VALUES (?,?,?) '
                       'ON CONFLICT(owner) DO UPDATE SET quota=excluded.quota,disabled=excluded.disabled',
                       (target, quota, int(disabled)))
            if phone is not None:
                db.execute('UPDATE members SET phone=? WHERE owner=?', (phone or None, target))
                if phone:
                    db.execute('UPDATE sms_requests SET code_hash=NULL WHERE phone=?', (phone,))
            if disabled:
                db.execute('DELETE FROM sessions WHERE owner=?', (target,))
                db.execute('DELETE FROM invites WHERE owner=? AND used_at IS NULL', (target,))
                db.execute("UPDATE jobs SET status='cancelled',ended_at=? "
                           "WHERE owner=? AND status='queued'", (now(), target))
            elif token:
                db.execute('DELETE FROM invites WHERE owner=? AND used_at IS NULL', (target,))
                db.execute('INSERT INTO invites VALUES (?,?,NULL)', (digest(token), target))
        return token

    def admin_members(self):
        with closing(self.connect()) as db:
            members = [dict(row, used=self.usage(db, row['owner'])) for row in db.execute(
                'SELECT owner,role,quota,disabled FROM members ORDER BY owner')]
            summary = dict(db.execute('SELECT status,COUNT(*) FROM jobs GROUP BY status'))
            return {'members': members, 'summary': summary}

    @staticmethod
    def usage(db, owner):
        return db.execute("SELECT COUNT(*) FROM jobs WHERE owner=? AND "
                          "(charged=1 OR status='queued')", (owner,)).fetchone()[0]

    def quota(self, owner):
        with closing(self.connect()) as db:
            return self.usage(db, owner)

    def enqueue(self, owner, exercises, retry_id=None):
        results = []
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            member = db.execute('SELECT quota,disabled FROM members WHERE owner=?', (owner,)).fetchone()
            if member['disabled']:
                raise PermissionError('账号已停用')
            remaining = member['quota'] - self.usage(db, owner)
            for exercise in exercises:
                job = db.execute(
                    'SELECT id,status FROM jobs WHERE owner=? AND exercise=? ORDER BY rowid DESC LIMIT 1',
                    (owner, exercise)).fetchone()
                if job and (job['status'] not in ('failed', 'cancelled') or job['id'] != retry_id):
                    results.append({'id': job['id'], 'exercise': exercise, 'created': False})
                    continue
                if remaining <= 0:
                    results.append({'exercise': exercise, 'created': False, 'reason': '额度不足'})
                    continue
                job_id = secrets.token_hex(16)
                db.execute("INSERT INTO jobs (id,owner,status,started_at,loaded_model,reasoning,exercise) "
                           "VALUES (?,?,'queued',?,?,?,?)", (job_id, owner, now(), MODEL, 'max', exercise))
                remaining -= 1
                results.append({'id': job_id, 'exercise': exercise, 'created': True})
        for item in results:
            if item['created']:
                threading.Thread(target=self.execute, args=(item['id'], item['exercise']), daemon=True).start()
        return results

    def cancel(self, owner, job_id):
        with self.control_lock:
            with closing(self.connect()) as db, db:
                cursor = db.execute("UPDATE jobs SET status='cancelled',ended_at=? "
                                    "WHERE id=? AND owner=? AND status IN ('queued','running')",
                                    (now(), job_id, owner))
                changed = bool(cursor.rowcount)
            if changed and job_id in self.running:
                self.running[job_id].set()
            return changed

    def execute(self, job_id, exercise):
        with self.worker_lock:
            cancelled = threading.Event()
            with self.control_lock:
                with closing(self.connect()) as db, db:
                    cursor = db.execute("UPDATE jobs SET status='running', started_at=?, charged=1 "
                                        "WHERE id=? AND status='queued'", (now(), job_id))
                    if not cursor.rowcount:
                        return
                self.running[job_id] = cancelled
            try:
                session, passed, source_hash = run_dsh(self.relay_port, self.relay_token, exercise, cancelled)
            except (OSError, subprocess.SubprocessError, ValueError, RuntimeError, ArithmeticError,
                    NameError, SyntaxError, TypeError) as exc:
                if not cancelled.is_set():
                    hint = str(exc) if isinstance(exc, InvalidSolution) else getattr(exc, 'errno', '')
                    print('Pilot execution failed:', type(exc).__name__, hint, flush=True)
                    with closing(self.connect()) as db, db:
                        db.execute("UPDATE jobs SET status='failed', ended_at=?, error=? "
                                   "WHERE id=? AND status='running'",
                                   (now(), 'DSH、模型或测试流程失败，请重试', job_id))
            else:
                status = 'passed' if passed == len(EXERCISES[exercise]['cases']) else 'failed'
                with closing(self.connect()) as db, db:
                    db.execute('UPDATE jobs SET status=?, ended_at=?, dsh_session=?, passed=?, '
                               "source_hash=?, error=? WHERE id=? AND status='running'",
                               (status, now(), session, passed, source_hash,
                                None if status == 'passed' else 'Python 用例未全部通过', job_id))
            finally:
                with self.control_lock:
                    self.running.pop(job_id, None)

    def jobs(self, owner, job_id=None):
        with closing(self.connect()) as db:
            rows = db.execute('SELECT id,status,started_at,ended_at,dsh_session,passed,source_hash,'
                              'error,loaded_model,reasoning,exercise,charged FROM jobs '
                              'WHERE owner=? AND (? IS NULL OR id=?) ORDER BY rowid DESC LIMIT 30',
                              (owner, job_id, job_id)).fetchall()
            return [dict(row, total=len(EXERCISES[row['exercise']]['cases'])) for row in rows]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, body, kind='application/json; charset=utf-8', headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def session_token(self):
        cookie = SimpleCookie()
        cookie.load(self.headers.get('Cookie', ''))
        token = cookie.get('touge_pilot')
        return token.value if token else ''

    def owner(self):
        token = self.session_token()
        return self.server.pilot.owner(token) if token else None

    def login_reply(self, token):
        if not token:
            return self.reply(401, {'error': '登录失败，核对凭据后再试'})
        cookie = 'touge_pilot=' + token + '; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800' + SECURE_COOKIE
        return self.reply(200, {'status': 'ok'}, headers=(('Set-Cookie', cookie),))

    def do_GET(self):
        if self.headers.get('Host') != HOST:
            return self.reply(403, {'error': '仅限私有入口'})
        if self.path == '/health':
            return self.reply(200, {'status': 'ok'})
        if self.path == '/':
            return self.reply(200, UI, 'text/html; charset=utf-8')
        if self.path == '/api/capabilities':
            return self.reply(200, {'sms': self.server.pilot.sms is not None})
        owner = self.owner()
        if not owner:
            return self.reply(401, {'error': '请用试点邀请登录'})
        pilot = self.server.pilot
        if self.path == '/api/view':
            return self.reply(200, {
                'identity': owner, 'member': pilot.member(owner), 'used': pilot.quota(owner),
                'jobs': pilot.jobs(owner), 'exercises': [
                    {'id': key, 'title': item['title'], 'total': len(item['cases'])}
                    for key, item in EXERCISES.items()
                ],
                'platforms': [{'name': '头歌', 'state': '未连接'}, {'name': 'PTA', 'state': '未连接'}],
                # P0: read-only Educoder catalog (courses -> homeworks ->
                # tasks, with old score / status / deadline). Selection
                # math is client-side this round; no enqueue, no execution.
                'educoder': pilot.educoder_view(owner),
            })
        if self.path == '/api/educoder/refresh':
            return self.reply(200, pilot.educoder_refresh_status(owner))
        if self.path == '/api/educoder/queue':
            return self.reply(200, pilot.educoder_queue(owner))
        if self.path == '/api/educoder/latest_report':
            return self.reply(200, pilot.latest_educoder_run_report(owner))
        job_path = re.fullmatch(r'/api/jobs/([a-f0-9]{32})', self.path)
        if job_path:
            jobs = pilot.jobs(owner, job_path[1])
            if jobs:
                return self.reply(200, jobs[0])
            return self.reply(404, {'error': '任务不存在'})
        if self.path == '/api/admin/members':
            if pilot.member(owner)['role'] != 'owner':
                return self.reply(403, {'error': '只有项目所有者可管理协作者'})
            return self.reply(200, pilot.admin_members())
        return self.reply(404, {'error': '未知入口'})

    def do_POST(self):
        if self.headers.get('Host') != HOST or self.headers.get('Origin') != ORIGIN:
            return self.reply(403, {'error': '仅限私有入口'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            # P1: a single code submission may carry up to 64 KiB of
            # code; every other endpoint keeps the 2 KiB limit.
            max_length = 70000 if self.path == '/api/educoder/submit' else 2048
            if not 1 <= length <= max_length or self.headers.get_content_type() != 'application/json':
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except (TypeError, ValueError):
            return self.reply(400, {'error': '请求格式不正确'})
        pilot = self.server.pilot
        if self.path == '/api/login':
            invite = body.get('invite')
            if not isinstance(invite, str) or not re.fullmatch(r'[A-Za-z0-9_-]{32,64}', invite):
                return self.reply(400, {'error': '邀请格式不正确'})
            return self.login_reply(pilot.login(invite))
        if self.path == '/api/login/password':
            username, password = body.get('username'), body.get('password')
            if (not isinstance(username, str) or not MEMBER_NAME.fullmatch(username) or
                    not isinstance(password, str) or not 12 <= len(password) <= 128):
                return self.reply(400, {'error': '账号或密码格式不正确'})
            return self.login_reply(pilot.login_password(username, password))
        if self.path in ('/api/sms/send', '/api/login/sms'):
            if pilot.sms is None:
                return self.reply(503, {'error': '本站短信服务尚未开通'})
            phone = body.get('phone')
            if not isinstance(phone, str) or not PHONE.fullmatch(phone):
                return self.reply(400, {'error': '请输入 +86 开头的手机号'})
            if self.path.endswith('/send'):
                pilot.send_code(phone)
                return self.reply(202, {'status': 'accepted'})
            code = body.get('code')
            if not isinstance(code, str) or not re.fullmatch(r'[0-9]{6}', code):
                return self.reply(400, {'error': '验证码为六位数字'})
            return self.login_reply(pilot.login_sms(phone, code))
        owner = self.owner()
        if not owner:
            return self.reply(401, {'error': '请用试点邀请登录'})
        if self.path == '/api/logout':
            pilot.logout(self.session_token())
            return self.reply(200, {'status': 'ok'}, headers=(
                ('Set-Cookie', 'touge_pilot=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0' + SECURE_COOKIE),
            ))
        if self.path == '/api/password':
            password, current = body.get('password'), body.get('current', '')
            if (not isinstance(password, str) or not 12 <= len(password) <= 128 or
                    not isinstance(current, str) or len(current) > 128):
                return self.reply(400, {'error': '密码需要 12–128 个字符'})
            try:
                pilot.set_password(owner, password, current)
            except PermissionError as exc:
                return self.reply(403, {'error': str(exc)})
            return self.reply(200, {'status': 'ok'})
        if self.path == '/api/admin/members':
            username, quota = body.get('username'), body.get('quota')
            disabled, invite = body.get('disabled'), body.get('invite')
            phone = body.get('phone')
            if (not isinstance(username, str) or not MEMBER_NAME.fullmatch(username) or
                    type(quota) is not int or not 0 <= quota <= 1000 or
                    type(disabled) is not bool or type(invite) is not bool or
                    (phone is not None and (not isinstance(phone, str) or (phone and not PHONE.fullmatch(phone))))):
                return self.reply(400, {'error': '协作者设置格式不正确'})
            try:
                token = pilot.admin_update(owner, username, quota, disabled, invite, phone)
            except PermissionError as exc:
                return self.reply(403, {'error': str(exc)})
            except sqlite3.IntegrityError:
                return self.reply(409, {'error': '手机号已关联其他站点账号'})
            return self.reply(200, {'invite': token})
        if self.path == '/api/run':
            exercise = body.get('exercise', 'clamp')
            retry_id = body.get('retryId')
            if retry_id is not None and (not isinstance(retry_id, str) or
                                         not re.fullmatch(r'[0-9a-f]{32}', retry_id)):
                return self.reply(400, {'error': '任务号格式不正确'})
            if not isinstance(exercise, str) or (exercise != 'all' and exercise not in EXERCISES):
                return self.reply(400, {'error': '作业不存在'})
            selected = EXERCISES if exercise == 'all' else (exercise,)
            try:
                results = pilot.enqueue(owner, selected, retry_id if exercise != 'all' else None)
            except PermissionError as exc:
                return self.reply(403, {'error': str(exc)})
            return self.reply(202, {'jobs': results} if exercise == 'all' else results[0])
        if self.path == '/api/cancel':
            job_id = body.get('id')
            if not isinstance(job_id, str) or not re.fullmatch(r'[a-f0-9]{32}', job_id):
                return self.reply(400, {'error': '任务号格式不正确'})
            if pilot.cancel(owner, job_id):
                return self.reply(200, {'status': 'cancelled'})
            return self.reply(404, {'error': '任务不存在或已结束'})
        if self.path == '/api/educoder/preview':
            task_ids = body.get('task_ids')
            try:
                return self.reply(200, pilot.educoder_preview(owner, task_ids))
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
        if self.path == '/api/educoder/refresh':
            platform_account_id = body.get('platform_account_id')
            if not isinstance(platform_account_id, str) or not platform_account_id:
                return self.reply(400, {'error': '提交参数格式不正确'})
            try:
                state = pilot.refresh_educoder_catalog(owner, platform_account_id)
            except (PermissionError, RuntimeError, ValueError) as exc:
                return self.reply(400, {'error': str(exc)})
            return self.reply(202, state)
        if self.path == '/api/educoder/enqueue':
            platform_account_id, task_ids = (
                body.get('platform_account_id'), body.get('task_ids'))
            if (not isinstance(platform_account_id, str) or not platform_account_id
                    or not isinstance(task_ids, list)):
                return self.reply(400, {'error': '提交参数格式不正确'})
            try:
                result = pilot.enqueue_educoder_batch(
                    owner, platform_account_id, task_ids)
            except PermissionError as exc:
                return self.reply(403, {'error': str(exc)})
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
            return self.reply(202, result)
        if self.path == '/api/educoder/submit':
            platform_account_id, task_id, code, answers = (
                body.get('platform_account_id'), body.get('task_id'),
                body.get('code', ''), body.get('answers'))
            if (not isinstance(platform_account_id, str) or not platform_account_id
                    or not isinstance(task_id, str) or not task_id
                    or not isinstance(code, str)
                    or (answers is not None and not isinstance(answers, list))):
                return self.reply(400, {'error': '提交参数格式不正确'})
            try:
                receipt = pilot.submit_educoder_task(
                    owner, platform_account_id, task_id, code, answers=answers)
            except PermissionError as exc:
                return self.reply(403, {'error': str(exc)})
            except ValueError as exc:
                return self.reply(400, {'error': str(exc)})
            except RuntimeError as exc:
                return self.reply(503, {'error': str(exc)})
            if receipt['status'] == 'refused':
                return self.reply(409, receipt)
            return self.reply(202, receipt)
        return self.reply(404, {'error': '未知入口'})


def main():
    credentials = Path(os.environ['CREDENTIALS_DIRECTORY'])
    relay_token = (credentials / 'model-relay-token').read_text().strip()
    sms_config = credentials / 'sms-config'
    sms = TencentSms(json.loads(sms_config.read_text())) if sms_config.is_file() else None
    with ThreadingHTTPServer(('127.0.0.1', 13089), Handler) as web:
        web.pilot = Pilot(Path(os.environ['STATE_DIRECTORY']) / 'jobs.sqlite',
                          credentials, 13090, relay_token, sms)
        # P2 server: live Educoder source (opt-in). With
        # EDUCODER_LIVE_SOURCE=1 the pilot resolves one live source
        # per platform account from the platform_accounts registry;
        # passwords come from the encrypted vault (master key via
        # LoadCredential educoder-master-key), never from code.
        if os.environ.get('EDUCODER_LIVE_SOURCE') == '1':
            from educoder_source import LiveEducoderSourceFactory
            from educoder_vault import Vault, load_key
            state_dir = Path(os.environ['STATE_DIRECTORY'])
            key = load_key()
            vault = Vault(state_dir / 'educoder_vault.sqlite', key) \
                if key is not None else None

            def resolve_account(account_id):
                row = web.pilot.platform_account_by_id(account_id)
                if row is None:
                    raise ValueError('平台账号未登记')
                # LiveEducoderSourceFactory.for_account unpacks a
                # 3-tuple (login_state_dir, login, phone). login/phone
                # are stored by the source but unused for login (the
                # vault supplies the login name); return None for both.
                return row['login_state_dir'], None, None

            web.pilot.educoder_source = LiveEducoderSourceFactory(
                resolve_account, vault=vault)
        web.serve_forever()


if __name__ == '__main__':
    main()
