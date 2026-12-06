#!/usr/bin/env python3
"""Tests for educoder_source (live source) and educoder_catalog.

Fixture only: a fake EduCoderClient, a temporary login-state
directory, a temporary vault. No network, no real account.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from educoder_catalog import scan_catalog, scan_homework_tasks  # noqa: E402
from educoder_cli.credentials import (  # noqa: E402
    StoredCredentials,
    save_credentials,
)
from educoder_cli.errors import SessionExpiredError  # noqa: E402
from educoder_cli.models import (  # noqa: E402
    Challenge,
    Course,
    Game,
    HomeworkCommon,
    TaskDetail,
    User,
)
from educoder_source import LiveEducoderSource, LiveEducoderSourceFactory  # noqa: E402
from educoder_vault import Vault, generate_key  # noqa: E402


def _detail(game_id, *, status=0, final_score=0.0, challenge_score=100,
            challenge_id=7, prev=None, nxt=None, chooses=False,
            env_tab_type=1):
    digits = "".join(ch for ch in str(game_id) if ch.isdigit()) or "0"
    raw = {
        "game": {"id": 900 + int(digits), "identifier": str(game_id),
                 "user_id": 42, "status": status,
                 "final_score": final_score, "challenge_id": challenge_id},
        "challenge": {"id": challenge_id, "subject": f"task {game_id}",
                      "position": 1, "score": challenge_score,
                      "path": "step1.py"},
        "user": {"user_id": 42, "login": "tester"},
        "test_sets": [],
        "shixun_environments": [{"shixun_environment_id": 5,
                                   "tab_type": env_tab_type}],
        "homework_common_id": 11,
        "prev_game": prev,
        "next_game": nxt,
        "sec_key": "sec-" + str(game_id),
    }
    if chooses:
        raw["chooses"] = [{"id": 1}]
        raw["choose_test_cases"] = {"test_sets": []}
    return TaskDetail.from_dict(raw), raw


class FakeClient:
    """Stands in for EduCoderClient. Records calls; fails 401 once."""

    def __init__(self, credentials, *, expire_state=None):
        self.credentials = credentials
        self.expire_state = expire_state or {}
        self.calls = []
        self.details = {}
        self.raws = {}
        self.saved = []
        self.built = []
        self.posted = []

    def _maybe_expire(self):
        if self.expire_state.get("once") and not self.expire_state.get("done"):
            self.expire_state["done"] = True
            raise SessionExpiredError("expired", status_code=401)

    def get_courses(self, page=1, limit=20):
        self._maybe_expire()
        self.calls.append(("courses", page, limit))
        return [Course(id=1, name="AI 通识", identifier="wfqemgfo",
                       school="湖南工学院", tasks_count=7)]

    def select_course(self, name_or_id):
        self.calls.append(("select_course", name_or_id))
        return Course(id=1, name="AI 通识", identifier="wfqemgfo")

    def get_homeworks(self, course_identifier=None):
        self.calls.append(("homeworks", course_identifier))
        return [HomeworkCommon(
            homework_id=11, name="作业一", shixun_identifier="sx1",
            myshixun_identifier="ms1", challenge_count=3,
            finished_challenge_count=1, end_time="2026-12-06T10:00:00+08:00")]

    def get_myshixun(self, myshixun_identifier=None):
        self.calls.append(("myshixun", myshixun_identifier))
        return {"game_identifier": "g2"}

    def get_task_detail(self, game_identifier=None, homework_common_id=None):
        self.calls.append(("detail", game_identifier))
        return self.details[str(game_identifier)]

    def get_task_detail_data(self, game_identifier=None, homework_common_id=None):
        self.calls.append(("raw", game_identifier))
        return self.raws[str(game_identifier)]

    def save_code(self, code, *, code_path=None, game_id=None,
                  challenge_id=None, user_id=None, homework_common_id=None):
        self.saved.append((code, code_path, game_id))
        return {"content": {"commitID": "c1"}, "sec_key": "sec-new"}

    def game_build(self, sec_key, commit_id="", *, shixun_environment_id=None,
                   challenge_id=None, user_id=None, homework_common_id=None,
                   game_identifier=None, tab_type=1):
        self.built.append((sec_key, commit_id, game_identifier))
        return {"status": 0}

    def login(self, login, password):
        self.calls.append(("login", login))
        if password != "right-pw":
            from educoder_cli.errors import EduCoderAPIError
            raise EduCoderAPIError("用户名或密码错误")
        from educoder_cli.models import LoginResult
        return LoginResult(user_id="42", login=login, name="Tester",
                           zzud="zz", autologin="auto", session="sess")

    def _post(self, endpoint, json_data):
        self.posted.append((endpoint, json_data))
        return {"status": 0}


def _make_source(tmpdir, *, vault=None, expire_once=False, login="tester"):
    state_dir = Path(tmpdir) / "login-state"
    state_dir.mkdir(parents=True)
    save_credentials(
        StoredCredentials(zzud="zz", autologin="auto", session="sess"),
        state_dir / "credentials.json")
    fake_holder = {}
    expire_state = {"once": expire_once, "done": False}
    fake_holder["expire_state"] = expire_state
    fake_holder["clients"] = []

    def factory(credentials):
        client = FakeClient(credentials, expire_state=expire_state)
        fake_holder["client"] = client
        fake_holder["clients"].append(client)
        return client

    source = LiveEducoderSource(
        "a-test", state_dir, vault=vault, login=login,
        client_factory=factory)
    return source, fake_holder


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_tasks(self, client):
        # Chain g1 -> g2 -> g3; g1 passed, g2 untouched, g3 partial.
        specs = [("g1", dict(status=2, final_score=100.0), None, "g2"),
                 ("g2", dict(status=0, final_score=0.0), "g1", "g3"),
                 ("g3", dict(status=3, final_score=40.0), "g2", None)]
        for gid, kw, prev, nxt in specs:
            detail, raw = _detail(gid, prev=prev, nxt=nxt, **kw)
            client.details[gid] = detail
            client.raws[gid] = raw

    def test_list_courses_and_homeworks(self):
        source, holder = _make_source(self.dir)
        courses = source.list_courses("a-test")
        self.assertEqual(courses[0]["identifier"], "wfqemgfo")
        homeworks = source.list_homeworks("wfqemgfo")
        self.assertEqual(homeworks[0]["homework_id"], "11")
        self.assertEqual(homeworks[0]["myshixun_identifier"], "ms1")

    def test_get_task_status_mapping(self):
        source, holder = _make_source(self.dir)
        client = holder["client"] if "client" in holder else None
        # Force client creation through a list call, then seed.
        source.list_courses("a-test")
        client = holder["client"]
        self._seed_tasks(client)
        source.cache_task_context("g1", client.details["g1"],
                                  client.raws["g1"], "wfqemgfo", 11)
        row = source.get_task("g1")
        self.assertEqual(row["status"], "full")
        self.assertEqual(row["old_score"], 100.0)
        source.cache_task_context("g2", client.details["g2"],
                                  client.raws["g2"], "wfqemgfo", 11)
        self.assertEqual(source.get_task("g2")["status"], "unstarted")
        source.cache_task_context("g3", client.details["g3"],
                                  client.raws["g3"], "wfqemgfo", 11)
        self.assertEqual(source.get_task("g3")["status"], "partial")

    def test_get_task_without_context_raises(self):
        source, _ = _make_source(self.dir)
        with self.assertRaises(ValueError):
            source.get_task("g9")

    def test_save_start_read_score_flow(self):
        source, holder = _make_source(self.dir)
        source.list_courses("a-test")
        client = holder["client"]
        self._seed_tasks(client)
        source.cache_task_context("g2", client.details["g2"],
                                  client.raws["g2"], "wfqemgfo", 11)
        source.save_code("g2", "print(1)")
        self.assertEqual(client.saved[0][0], "print(1)")
        self.assertEqual(client.saved[0][1], "step1.py")
        source.start_evaluation("g2")
        self.assertEqual(client.built[0][2], "g2")
        # After evaluation the platform reports passed.
        detail, raw = _detail("g2", status=2, final_score=100.0)
        client.details["g2"] = detail
        score = source.read_score("g2")
        self.assertEqual(score["status"], "passed")
        self.assertEqual(score["old_score"], 100.0)
        self.assertIsNone(score["registered_score"])

    def test_choose_build_posts_plugin_body(self):
        source, holder = _make_source(self.dir)
        source.list_courses("a-test")
        client = holder["client"]
        detail, raw = _detail("g5", chooses=True)
        client.details["g5"] = detail
        client.raws["g5"] = raw
        source.cache_task_context("g5", detail, raw, "wfqemgfo", 11)
        source.choose_build("g5", ["A", True])
        endpoint, body = client.posted[0]
        self.assertIn("choose_build.json", endpoint)
        self.assertEqual(body["answer"], ["A", True])
        self.assertEqual(body["challenge_id"], 7)
        self.assertEqual(body["homework_common_id"], 11)

    def test_auto_relogin_on_401_with_vault_password(self):
        vault = Vault(self.dir / "vault.sqlite", generate_key())
        vault.store_password("a-test", "tester", "right-pw")
        source, holder = _make_source(self.dir, vault=vault, expire_once=True)
        # First call expires once, then re-logins with the vault password.
        courses = source.list_courses("a-test")
        self.assertEqual(courses[0]["identifier"], "wfqemgfo")
        all_calls = [call for client in holder["clients"]
                     for call in client.calls]
        self.assertIn(("login", "tester"), all_calls)
        self.assertEqual(vault.password_failures("a-test"), 0)

    def test_no_password_cannot_auto_relogin(self):
        vault = Vault(self.dir / "vault.sqlite", generate_key())
        source, _ = _make_source(self.dir, vault=vault, expire_once=True)
        with self.assertRaises(RuntimeError):
            source.list_courses("a-test")

    def test_wrong_password_caps_at_four(self):
        vault = Vault(self.dir / "vault.sqlite", generate_key())
        vault.store_password("a-test", "tester", "wrong-pw")
        source, holder = _make_source(self.dir, vault=vault, expire_once=True)
        for _ in range(4):
            with self.assertRaises(RuntimeError):
                source.list_courses("a-test")
            # Next round the session expires again (fresh 401).
            source._client = None
            holder["expire_state"]["done"] = False
        self.assertTrue(vault.password_blocked("a-test"))
        with self.assertRaises(RuntimeError):
            source.list_courses("a-test")


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_chain(self, client):
        specs = [("g1", dict(status=2, final_score=100.0), None, "g2"),
                 ("g2", dict(status=0, final_score=0.0), "g1", "g3"),
                 ("g3", dict(status=3, final_score=40.0), "g2", None)]
        for gid, kw, prev, nxt in specs:
            detail, raw = _detail(gid, prev=prev, nxt=nxt, **kw)
            client.details[gid] = detail
            client.raws[gid] = raw

    def test_scan_walks_pointer_chain_in_order(self):
        source, holder = _make_source(self.dir)
        source.list_courses("a-test")
        client = holder["client"]
        self._seed_chain(client)
        homework = source.list_homeworks("wfqemgfo")[0]
        rows = scan_homework_tasks(source, "wfqemgfo", homework)
        self.assertEqual([row["task_id"] for row in rows],
                         ["g1", "g2", "g3"])
        self.assertEqual([row["status"] for row in rows],
                         ["full", "unstarted", "partial"])
        self.assertEqual(rows[0]["deadline"], "2026-12-06T10:00:00+08:00")

    def test_scan_catalog_report(self):
        source, holder = _make_source(self.dir)
        source.list_courses("a-test")
        client = holder["client"]
        self._seed_chain(client)
        catalog, report = scan_catalog(source, "a-test")
        self.assertEqual(report["courses"], 1)
        self.assertEqual(report["homeworks"], 1)
        self.assertEqual(report["tasks"], 3)
        self.assertEqual(report["unopened_homeworks"], [])
        self.assertEqual(catalog[0]["homeworks"][0]["tasks"][1]["task_id"], "g2")

    def test_unopened_homework_has_no_tasks(self):
        source, holder = _make_source(self.dir)
        source.list_courses("a-test")
        client = holder["client"]
        self._seed_chain(client)
        homework = {"homework_id": "99", "name": "未开",
                    "myshixun_identifier": "", "end_time": ""}
        rows = scan_homework_tasks(source, "wfqemgfo", homework)
        self.assertEqual(rows, [])


class FactoryTest(unittest.TestCase):
    def test_factory_caches_per_account(self):
        resolved = {}

        def resolve(account_id):
            return (f"/tmp/login-{account_id}", "tester", None)

        factory = LiveEducoderSourceFactory(resolve, vault=None)
        first = factory.for_account("a1")
        second = factory.for_account("a1")
        self.assertIs(first, second)
        self.assertIsNot(first, factory.for_account("a2"))


if __name__ == "__main__":
    unittest.main()


class KindTests(unittest.TestCase):
    """P0-3: catalog kind determination (code / choice / manual)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self, source, holder, gid, **detail_kwargs):
        source.list_courses("a-test")
        client = holder["client"]
        detail, raw = _detail(gid, **detail_kwargs)
        client.details[gid] = detail
        client.raws[gid] = raw
        source.cache_task_context(gid, detail, raw, "wfqemgfo", 11)
        return detail, raw

    def test_tab_type_3_without_choice_is_manual(self):
        source, holder = _make_source(self.dir)
        self._seed(source, holder, "g9", env_tab_type=3)
        self.assertEqual(source.get_task("g9")["kind"], "manual")

    def test_tab_type_3_with_choice_stays_choice(self):
        source, holder = _make_source(self.dir)
        self._seed(source, holder, "g9", chooses=True, env_tab_type=3)
        self.assertEqual(source.get_task("g9")["kind"], "choice")

    def test_tab_type_1_is_code(self):
        source, holder = _make_source(self.dir)
        self._seed(source, holder, "g9", env_tab_type=1)
        self.assertEqual(source.get_task("g9")["kind"], "code")

    def test_vnc_lane_pilot_task_is_vnc_not_manual(self):
        source, holder = _make_source(self.dir)
        self._seed(source, holder, "8zfvymo9qrbe", env_tab_type=3)
        self.assertEqual(source.get_task("8zfvymo9qrbe")["kind"], "vnc")

    def test_other_tab_type_3_task_stays_manual(self):
        source, holder = _make_source(self.dir)
        self._seed(source, holder, "g9", env_tab_type=3)
        self.assertEqual(source.get_task("g9")["kind"], "manual")

    def test_get_choice_detail_returns_raw(self):
        source, holder = _make_source(self.dir)
        _, raw = self._seed(source, holder, "g9", chooses=True)
        self.assertEqual(source.get_choice_detail("g9"), raw)
