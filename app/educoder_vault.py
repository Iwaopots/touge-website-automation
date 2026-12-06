#!/usr/bin/env python3
"""Server-side encrypted vault for Educoder platform passwords.

Zone separation (three zones, never mixed):

* site logins (panel members) live in the pilot's jobs.sqlite as
  scrypt hashes -- untouched by this module;
* service secrets (model relay token, SMS config, invites) live in
  the protected credential entry -- untouched here;
* platform passwords live ONLY in this vault: one SQLite file next
  to jobs.sqlite (``educoder_vault.sqlite``), each password encrypted
  with Fernet under a master key that is NOT stored in the database.

The master key comes from ``$CREDENTIALS_DIRECTORY/educoder-master-key``
(a systemd LoadCredential file, e.g. ``/etc/touge-real-pilot/educoder-master-key``)
or from the ``EDUCODER_VAULT_KEY`` environment variable. If neither
exists the vault is unavailable and password auto re-login is
disabled (cookie-only mode). The key is never written to disk by
this module, never logged, and never leaves the server.

Password failures are capped at 4 (the standing login_retry_cap
rule): on the 4th consecutive wrong-password failure the account is
flagged and auto re-login stops until a human clears it.

Nothing in this module ever logs a password, a login name together
with a password, or a decrypted value. Errors are generic.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

MAX_PASSWORD_FAILURES = 4


def generate_key() -> bytes:
    """Generate a fresh Fernet master key (urlsafe base64, 32 bytes)."""
    return Fernet.generate_key()


def load_key_from_file(path) -> bytes | None:
    """Read a master key from a credential file. None if absent."""
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not text:
        return None
    try:
        Fernet(text.encode("ascii"))
    except (ValueError, TypeError):
        return None
    return text.encode("ascii")


def load_key() -> bytes | None:
    """Load the vault master key.

    First ``$CREDENTIALS_DIRECTORY/educoder-master-key``, then the
    ``EDUCODER_VAULT_KEY`` environment variable. Returns None when
    neither is configured (vault unavailable).
    """
    credentials_dir = os.environ.get("CREDENTIALS_DIRECTORY")
    if credentials_dir:
        key = load_key_from_file(Path(credentials_dir) / "educoder-master-key")
        if key is not None:
            return key
    env_key = os.environ.get("EDUCODER_VAULT_KEY", "").strip()
    if env_key:
        try:
            Fernet(env_key.encode("ascii"))
        except (ValueError, TypeError):
            return None
        return env_key.encode("ascii")
    return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class VaultUnavailable(RuntimeError):
    """No master key configured; the vault cannot be opened."""


class Vault:
    """Fernet-encrypted per-account password store.

    ``db_path`` is a dedicated SQLite file (never jobs.sqlite).
    The file is created 0600 and its parent directory 0700.
    """

    def __init__(self, db_path, key: bytes | None):
        if key is None:
            raise VaultUnavailable(
                "no vault master key: set $CREDENTIALS_DIRECTORY/"
                "educoder-master-key or EDUCODER_VAULT_KEY")
        self._fernet = Fernet(key)
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self.db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(self.db_path.parent, 0o700)
        except OSError:
            pass
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS platform_passwords (
                    account_id TEXT PRIMARY KEY,
                    login TEXT NOT NULL,
                    password_cipher BLOB NOT NULL,
                    updated_at TEXT NOT NULL,
                    failures INTEGER NOT NULL DEFAULT 0,
                    failures_window_started INTEGER NOT NULL DEFAULT 0
                )""")
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=8)
        db.row_factory = sqlite3.Row
        return db

    def store_password(self, account_id: str, login: str, password: str) -> None:
        """Encrypt and store a platform password. Resets the failure count."""
        if not account_id or not login or not password:
            raise ValueError("account_id, login and password are required")
        cipher = self._fernet.encrypt(password.encode("utf-8"))
        with self._lock, closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO platform_passwords "
                "(account_id, login, password_cipher, updated_at, failures,"
                " failures_window_started) VALUES (?,?,?,?,0,0) "
                "ON CONFLICT(account_id) DO UPDATE SET login=excluded.login,"
                " password_cipher=excluded.password_cipher,"
                " updated_at=excluded.updated_at, failures=0,"
                " failures_window_started=0",
                (account_id, login, cipher, _now_iso()))

    def get_password(self, account_id: str):
        """Return (login, password) for an account, or None if not stored."""
        with self._lock, closing(self.connect()) as db:
            row = db.execute(
                "SELECT login, password_cipher FROM platform_passwords "
                "WHERE account_id=?", (account_id,)).fetchone()
        if row is None:
            return None
        try:
            password = self._fernet.decrypt(bytes(row["password_cipher"])).decode("utf-8")
        except InvalidToken:
            raise ValueError("stored password cannot be decrypted (wrong master key?)")
        return row["login"], password

    def has_password(self, account_id: str) -> bool:
        with self._lock, closing(self.connect()) as db:
            return db.execute(
                "SELECT 1 FROM platform_passwords WHERE account_id=?",
                (account_id,)).fetchone() is not None

    def delete_password(self, account_id: str) -> None:
        with self._lock, closing(self.connect()) as db, db:
            db.execute("DELETE FROM platform_passwords WHERE account_id=?",
                       (account_id,))

    def list_accounts(self):
        """List stored accounts WITHOUT secrets (login name only)."""
        with self._lock, closing(self.connect()) as db:
            return [dict(row) for row in db.execute(
                "SELECT account_id, login, updated_at, failures "
                "FROM platform_passwords ORDER BY account_id").fetchall()]

    def password_failures(self, account_id: str) -> int:
        with self._lock, closing(self.connect()) as db:
            row = db.execute(
                "SELECT failures FROM platform_passwords WHERE account_id=?",
                (account_id,)).fetchone()
        return int(row["failures"]) if row is not None else 0

    def password_blocked(self, account_id: str) -> bool:
        """True once the 4-failure cap is reached; a human must clear it."""
        return self.password_failures(account_id) >= MAX_PASSWORD_FAILURES

    def record_password_failure(self, account_id: str) -> int:
        """Record one wrong-password failure. Returns the new count."""
        import time
        with self._lock, closing(self.connect()) as db, db:
            row = db.execute(
                "SELECT failures FROM platform_passwords WHERE account_id=?",
                (account_id,)).fetchone()
            if row is None:
                return 0
            failures = int(row["failures"]) + 1
            db.execute(
                "UPDATE platform_passwords SET failures=?, "
                "failures_window_started=? WHERE account_id=?",
                (failures, int(time.time()), account_id))
            return failures

    def reset_password_failures(self, account_id: str) -> None:
        with self._lock, closing(self.connect()) as db, db:
            db.execute(
                "UPDATE platform_passwords SET failures=0, "
                "failures_window_started=0 WHERE account_id=?",
                (account_id,))

    def file_mode_ok(self) -> bool:
        """Check the vault file is not group/world readable (0600)."""
        try:
            mode = stat.S_IMODE(os.stat(self.db_path).st_mode)
        except OSError:
            return False
        return mode & 0o077 == 0
