#!/usr/bin/env python3
"""Test double for the ``educoder_cli`` package.

The real CLI (``~/workspace/educoder-cli``) is intentionally NOT in this
repository: the server-side pilot ships a subset of it, and the repo only
records its provenance. But ``app/educoder_source.py`` imports
``educoder_cli.client/credentials/errors`` at module level, and the
source tests need its model dataclasses. This stub installs fake
``educoder_cli`` modules into ``sys.modules`` so the repo test suite is
self-contained and runnable with plain ``python -B -m unittest``.

The API surface below mirrors the real CLI exactly for the names this
repo uses (verified against ``educoder-cli/src/educoder_cli/``):
``StoredCredentials`` + ``load/save_credentials``, ``EduCoderAPIError`` /
``SessionExpiredError``, the ``models`` dataclasses with their
``from_dict`` constructors, and the ``EduCoderClient`` constructor
signature. The stub client never talks to the network: tests inject a
``FakeClient`` through the source's ``client_factory``. Anything the
stub does not implement is deliberately absent -- using it in
production code would fail loudly instead of silently half-working.
"""

import json
import os
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self


# ---------------------------------------------------------------- errors
class EduCoderAPIError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class SignatureError(EduCoderAPIError):
    pass


class SessionExpiredError(EduCoderAPIError):
    pass


class EvaluationTimeoutError(EduCoderAPIError):
    pass


# -------------------------------------------------------------- credentials
@dataclass(frozen=True)
class StoredCredentials:
    zzud: str
    autologin: str
    session: str

    @classmethod
    def from_login_result(cls, result: "LoginResult") -> Self:
        return cls(
            zzud=result.zzud,
            autologin=result.autologin,
            session=result.session,
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        credentials = cls(
            zzud=str(data.get("zzud") or ""),
            autologin=str(data.get("autologin") or ""),
            session=str(data.get("session") or ""),
        )
        if not credentials.zzud or not credentials.autologin or not credentials.session:
            raise ValueError("保存的登录状态不完整，请重新运行 educoder login")
        return credentials

    def to_dict(self) -> dict[str, str]:
        return {
            "zzud": self.zzud,
            "autologin": self.autologin,
            "session": self.session,
        }

    def as_tuple(self) -> tuple[str, str, str]:
        return self.zzud, self.autologin, self.session


def default_credentials_path() -> Path:
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config_home:
        return Path(xdg_config_home) / "educoder-cli" / "credentials.json"
    if sys.platform == "darwin":
        return (
            Path.home() / "Library" / "Application Support"
            / "educoder-cli" / "credentials.json"
        )
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "educoder-cli" / "credentials.json"
    return Path.home() / ".config" / "educoder-cli" / "credentials.json"


def load_credentials(path: Path | None = None) -> StoredCredentials | None:
    credentials_path = path or default_credentials_path()
    if not credentials_path.exists():
        return None
    try:
        raw_data = json.loads(credentials_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("无法读取保存的登录状态，请重新运行 educoder login") from exc
    if not isinstance(raw_data, dict):
        raise ValueError("保存的登录状态格式无效，请重新运行 educoder login")
    return StoredCredentials.from_dict(raw_data)


def save_credentials(credentials: StoredCredentials, path: Path | None = None) -> Path:
    credentials_path = path or default_credentials_path()
    data = json.dumps(credentials.to_dict(), ensure_ascii=False, indent=2) + "\n"
    temp_path = credentials_path.with_name(f".{credentials_path.name}.tmp")
    try:
        credentials_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(credentials_path.parent, 0o700)
        temp_path.write_text(data, encoding="utf-8")
        os.chmod(temp_path, 0o600)
        temp_path.replace(credentials_path)
        os.chmod(credentials_path, 0o600)
    except OSError as exc:
        raise ValueError("无法保存登录状态") from exc
    return credentials_path


# ------------------------------------------------------------------ models
def _string_or_empty(value: Any) -> str:
    return "" if value is None else str(value)


@dataclass
class LoginResult:
    user_id: str = ""
    login: str = ""
    name: str = ""
    identity: str = ""
    school: str = ""
    grade: str = ""
    zzud: str = ""
    autologin: str = ""
    session: str = ""

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        *,
        fallback_zzud: str,
        autologin: str,
        session: str,
    ) -> Self:
        login = _string_or_empty(data.get("login"))
        return cls(
            user_id=_string_or_empty(data.get("user_id")),
            login=login,
            name=_string_or_empty(data.get("name")),
            identity=_string_or_empty(data.get("identity")),
            school=_string_or_empty(data.get("school")),
            grade=_string_or_empty(data.get("grade")),
            zzud=login or fallback_zzud,
            autologin=autologin,
            session=session,
        )


@dataclass
class Course:
    id: int
    name: str
    identifier: str
    school: str = ""
    creator: str = ""
    tasks_count: int = 0
    course_members_count: int = 0
    is_end: bool = False
    is_accessible: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            id=data["id"],
            name=data.get("name", ""),
            identifier=data.get("identifier", ""),
            school=data.get("school", ""),
            creator=data.get("creator", ""),
            tasks_count=data.get("tasks_count", 0),
            course_members_count=data.get("course_members_count", 0),
            is_end=data.get("is_end", False),
            is_accessible=data.get("is_accessible", True),
        )


@dataclass
class HomeworkCommon:
    homework_id: int
    name: str
    shixun_identifier: str
    myshixun_identifier: str | None
    status: list[str] = field(default_factory=list)
    time_status: int = 0
    challenge_count: int = 0
    finished_challenge_count: int = 0
    checked_challenge_count: int = 0
    shixun_finished_status: int = 0
    publish_time: str = ""
    end_time: str = ""
    upper_category_name: str = ""
    author: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            homework_id=data.get("homework_id", 0),
            name=data.get("name", ""),
            shixun_identifier=data.get("shixun_identifier", ""),
            myshixun_identifier=data.get("myshixun_identifier"),
            status=data.get("status", []),
            time_status=data.get("time_status", 0),
            challenge_count=data.get("challenge_count", 0),
            finished_challenge_count=data.get("finished_challenge_count", 0),
            checked_challenge_count=data.get("checked_challenge_count", 0),
            shixun_finished_status=data.get("shixun_finished_status", 0),
            publish_time=data.get("publish_time", ""),
            end_time=data.get("end_time", ""),
            upper_category_name=data.get("upper_category_name", ""),
            author=data.get("author", ""),
        )


@dataclass
class Challenge:
    id: int
    subject: str = ""
    position: int = 0
    score: int = 0
    path: str = ""
    difficulty: int = 0
    task_pass: str = ""
    exec_time: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            id=data["id"],
            subject=data.get("subject", ""),
            position=data.get("position", 0),
            score=data.get("score", 0),
            path=data.get("path", ""),
            difficulty=data.get("difficulty", 0),
            task_pass=data.get("task_pass", ""),
            exec_time=data.get("exec_time", 0),
        )

    @property
    def clean_path(self) -> str:
        return (self.path or "").rstrip("；;")


@dataclass
class TestSet:
    result: bool | None = None
    output: str | None = ""
    actual_output: str | None = ""
    compile_success: int | None = None
    is_public: bool = False
    ts_time: float | None = None
    ts_mem: float | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            result=data.get("result"),
            output=data.get("output"),
            actual_output=data.get("actual_output"),
            compile_success=data.get("compile_success"),
            is_public=data.get("is_public", False),
            ts_time=data.get("ts_time"),
            ts_mem=data.get("ts_mem"),
        )


@dataclass
class ShixunEnvironment:
    shixun_environment_id: int
    name: str = ""
    tab_type: int = 1
    resource_type: int = 1

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            shixun_environment_id=data.get("shixun_environment_id", 0),
            name=data.get("name", ""),
            tab_type=data.get("tab_type", 1),
            resource_type=data.get("resource_type", 1),
        )


@dataclass
class Game:
    id: int
    identifier: str = ""
    user_id: int = 0
    status: int = 0
    final_score: float = 0.0
    challenge_id: int = 0
    myshixun_id: int = 0
    accuracy: float = 0.0
    cost_time: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            id=data["id"],
            identifier=data.get("identifier", ""),
            user_id=data.get("user_id", 0),
            status=data.get("status", 0),
            final_score=data.get("final_score", 0.0),
            challenge_id=data.get("challenge_id", 0),
            myshixun_id=data.get("myshixun_id", 0),
            accuracy=data.get("accuracy", 0.0),
            cost_time=data.get("cost_time", 0),
        )


@dataclass
class User:
    user_id: int
    login: str = ""
    name: str = ""
    identity: int = 6

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls(
            user_id=data.get("user_id", 0),
            login=data.get("login", ""),
            name=data.get("name", ""),
            identity=data.get("identity", 6),
        )


@dataclass
class TaskDetail:
    game: Game = field(default_factory=lambda: Game(id=0))
    challenge: Challenge = field(default_factory=lambda: Challenge(id=0))
    user: User = field(default_factory=lambda: User(user_id=0))
    test_sets: list[TestSet] = field(default_factory=list)
    shixun_environments: list[ShixunEnvironment] = field(default_factory=list)
    homework_common_id: int = 0
    homework_common_name: str = ""
    sec_key: str = ""
    prev_game: str | None = None
    next_game: str | None = None
    last_compile_output: str = ""
    game_count: int = 0
    time_limit: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        game = Game.from_dict(data["game"]) if data.get("game") else Game(id=0)
        challenge = (
            Challenge.from_dict(data["challenge"])
            if data.get("challenge")
            else Challenge(id=0)
        )
        user = User.from_dict(data["user"]) if data.get("user") else User(user_id=0)
        test_sets = [TestSet.from_dict(test_set) for test_set in data.get("test_sets", [])]
        environments = [
            ShixunEnvironment.from_dict(environment)
            for environment in data.get("shixun_environments", [])
        ]
        return cls(
            game=game,
            challenge=challenge,
            user=user,
            test_sets=test_sets,
            shixun_environments=environments,
            homework_common_id=data.get("homework_common_id", 0),
            homework_common_name=data.get("homework_common_name", ""),
            sec_key=data.get("sec_key", ""),
            prev_game=data.get("prev_game"),
            next_game=data.get("next_game"),
            last_compile_output=data.get("last_compile_output", ""),
            game_count=data.get("game_count", 0),
            time_limit=data.get("time_limit", 0),
        )


# ------------------------------------------------------------------ client
class EduCoderClient:
    """Stand-in for the real client: constructor only, never used live.

    Tests inject a ``FakeClient`` through the source's ``client_factory``,
    so this class is never instantiated by the suite. It exists only so
    ``app/educoder_source.py`` can import the name at module level.
    """

    def __init__(
        self,
        zzud: str = "",
        cookie_autologin: str = "",
        cookie_session: str = "",
        *,
        http_client: Any = None,
    ) -> None:
        self.zzud = zzud
        self.cookie_autologin = cookie_autologin
        self.cookie_session = cookie_session
        self.http_client = http_client


# ------------------------------------------------------------- installation
def install() -> None:
    """Register the fake ``educoder_cli`` package in ``sys.modules``."""
    if "educoder_cli" in sys.modules:
        return
    package = types.ModuleType("educoder_cli")
    package.__path__ = []

    errors_mod = types.ModuleType("educoder_cli.errors")
    errors_mod.EduCoderAPIError = EduCoderAPIError
    errors_mod.SignatureError = SignatureError
    errors_mod.SessionExpiredError = SessionExpiredError
    errors_mod.EvaluationTimeoutError = EvaluationTimeoutError

    credentials_mod = types.ModuleType("educoder_cli.credentials")
    credentials_mod.StoredCredentials = StoredCredentials
    credentials_mod.load_credentials = load_credentials
    credentials_mod.save_credentials = save_credentials
    credentials_mod.default_credentials_path = default_credentials_path

    models_mod = types.ModuleType("educoder_cli.models")
    for _name in (
        "LoginResult", "Course", "HomeworkCommon", "Challenge",
        "TestSet", "ShixunEnvironment", "Game", "User", "TaskDetail",
    ):
        setattr(models_mod, _name, globals()[_name])

    client_mod = types.ModuleType("educoder_cli.client")
    client_mod.EduCoderClient = EduCoderClient

    package.errors = errors_mod
    package.credentials = credentials_mod
    package.models = models_mod
    package.client = client_mod
    sys.modules["educoder_cli"] = package
    sys.modules["educoder_cli.errors"] = errors_mod
    sys.modules["educoder_cli.credentials"] = credentials_mod
    sys.modules["educoder_cli.models"] = models_mod
    sys.modules["educoder_cli.client"] = client_mod


install()
