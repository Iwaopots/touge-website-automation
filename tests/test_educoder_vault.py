#!/usr/bin/env python3
"""Tests for educoder_vault (server-side encrypted password store).

Fixture only: a temporary directory, a generated master key, no
real account, no network.
"""

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from educoder_vault import (  # noqa: E402
    MAX_PASSWORD_FAILURES,
    Vault,
    VaultUnavailable,
    generate_key,
    load_key,
    load_key_from_file,
)


class VaultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.key = generate_key()
        self.vault = Vault(self.dir / "vault.sqlite", self.key)

    def tearDown(self):
        self.tmp.cleanup()

    def test_key_roundtrip_from_file(self):
        key_file = self.dir / "master-key"
        key_file.write_bytes(self.key)
        self.assertEqual(load_key_from_file(key_file), self.key)
        self.assertIsNone(load_key_from_file(self.dir / "missing"))

    def test_load_key_env_fallback(self):
        old = os.environ.pop("EDUCODER_VAULT_KEY", None)
        old_dir = os.environ.pop("CREDENTIALS_DIRECTORY", None)
        try:
            os.environ["EDUCODER_VAULT_KEY"] = self.key.decode("ascii")
            self.assertEqual(load_key(), self.key)
        finally:
            if old is None:
                os.environ.pop("EDUCODER_VAULT_KEY", None)
            else:
                os.environ["EDUCODER_VAULT_KEY"] = old
            if old_dir is not None:
                os.environ["CREDENTIALS_DIRECTORY"] = old_dir

    def test_no_key_raises(self):
        with self.assertRaises(VaultUnavailable):
            Vault(self.dir / "other.sqlite", None)

    def test_store_and_get_roundtrip(self):
        self.vault.store_password("a57", "26203030121", "s3cret-pw")
        self.assertEqual(self.vault.get_password("a57"),
                         ("26203030121", "s3cret-pw"))
        self.assertTrue(self.vault.has_password("a57"))
        self.assertFalse(self.vault.has_password("nobody"))

    def test_wrong_key_cannot_decrypt(self):
        self.vault.store_password("a57", "login1", "pw1")
        other = Vault(self.dir / "vault.sqlite", generate_key())
        with self.assertRaises(ValueError):
            other.get_password("a57")

    def test_list_accounts_hides_secrets(self):
        self.vault.store_password("a57", "login1", "pw1")
        rows = self.vault.list_accounts()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["account_id"], "a57")
        self.assertEqual(rows[0]["login"], "login1")
        self.assertNotIn("pw1", str(rows))
        self.assertNotIn("password_cipher", str(rows[0].keys()))

    def test_failure_cap(self):
        self.vault.store_password("a57", "login1", "pw1")
        for _ in range(MAX_PASSWORD_FAILURES):
            self.assertFalse(self.vault.password_blocked("a57"))
            self.vault.record_password_failure("a57")
        self.assertTrue(self.vault.password_blocked("a57"))
        self.assertEqual(
            self.vault.password_failures("a57"), MAX_PASSWORD_FAILURES)
        self.vault.reset_password_failures("a57")
        self.assertFalse(self.vault.password_blocked("a57"))

    def test_store_resets_failures(self):
        self.vault.store_password("a57", "login1", "pw1")
        self.vault.record_password_failure("a57")
        self.vault.store_password("a57", "login1", "pw2")
        self.assertEqual(self.vault.password_failures("a57"), 0)
        self.assertEqual(self.vault.get_password("a57")[1], "pw2")

    def test_delete(self):
        self.vault.store_password("a57", "login1", "pw1")
        self.vault.delete_password("a57")
        self.assertIsNone(self.vault.get_password("a57"))

    def test_file_mode_0600(self):
        self.assertTrue(self.vault.file_mode_ok())
        mode = stat.S_IMODE(os.stat(self.dir / "vault.sqlite").st_mode)
        self.assertEqual(mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
