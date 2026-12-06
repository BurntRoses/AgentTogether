"""Credential observations through the local HTTP service, including pre-upgrade records."""
from contextlib import ExitStack, closing
from pathlib import Path
import hashlib
import secrets
import sqlite3
import tempfile
import unittest

from connector_scope import start
from http_acceptance import Transport


class CredentialStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        db = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "test.sqlite"
        cls.legacy_token = secrets.token_urlsafe()
        cls.legacy_last = "2025-01-01T00:00:00.000Z"
        with closing(sqlite3.connect(db)) as con, con:
            con.executescript("""
                CREATE TABLE users (id TEXT PRIMARY KEY, name TEXT NOT NULL,
                    username TEXT UNIQUE NOT NULL COLLATE NOCASE, salt TEXT, passhash TEXT,
                    demo_group TEXT, created REAL NOT NULL);
                CREATE TABLE agents (id TEXT PRIMARY KEY, owner TEXT NOT NULL UNIQUE REFERENCES users,
                    name TEXT NOT NULL, hash TEXT UNIQUE, last_seen TEXT);
                INSERT INTO users VALUES ('old','旧账号','old',NULL,NULL,NULL,0);
                CREATE TABLE sessions (hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users, expires REAL NOT NULL);
            """)
            cls.legacy_cookie = secrets.token_urlsafe()
            con.execute("INSERT INTO sessions VALUES(?,?,4102444800)",
                        (hashlib.sha256(cls.legacy_cookie.encode()).hexdigest(), "old"))
            con.execute("INSERT INTO agents VALUES('agent','old','旧助手',?,?)",
                        (hashlib.sha256(cls.legacy_token.encode()).hexdigest(), cls.legacy_last))
        cls.base = f"http://127.0.0.1:{start(stack, db)}"

    def setUp(self):
        self.browser = Transport(self.base)
        self.call(self.browser, "POST", "/register", {"name": "成员", "username": secrets.token_hex(6),
                                                     "password": secrets.token_hex(12)})

    def call(self, client, method, path, data=None, expected=200):
        status, value = client.request(method, "/api" + path, data, False)
        self.assertEqual(status, expected)
        return value

    def issue(self, **fields):
        issued = self.call(self.browser, "POST", "/agent", {"name": "助手", **fields})
        return Transport(self.base, issued["token"])

    def status(self):
        return self.call(self.browser, "GET", "/me")["agent"]

    def test_only_successful_bearer_calls_count(self):
        agent = self.issue(name="Muse", platform="Muse", verified=True, first_success_at="invented")
        agent.headers.update({"User-Agent": "Muse", "X-Platform": "Muse"})
        issued = self.status()
        self.assertTrue(issued["created_at"])
        self.assertIsNone(issued["first_success_at"])
        self.assertIsNone(issued["last_seen"])
        self.call(agent, "GET", "/me", expected=403)
        self.call(self.browser, "GET", "/spaces")
        self.assertEqual(self.status(), issued)
        self.call(agent, "GET", "/whoami?platform=Muse")
        first = self.status()
        self.assertTrue(first["first_success_at"])
        self.assertEqual(first["first_success_at"], first["last_seen"])
        self.call(agent, "GET", "/inbox")
        latest = self.status()
        self.assertGreater(latest["last_seen"], first["last_seen"])
        self.assertEqual(latest["first_success_at"], first["first_success_at"])
        self.assertEqual(set(latest), {"id","name","active","created_at","first_success_at","last_seen","revoked_at","verified_platform","verified_at"})
        self.assertIsNone(latest["verified_platform"])
        self.assertIsNone(latest["verified_at"])

    def test_revocation_and_reissue(self):
        old = self.issue()
        self.call(old, "GET", "/spaces")
        success = self.status()
        self.call(self.browser, "DELETE", "/agent")
        revoked = self.status()
        self.assertTrue(revoked["revoked_at"])
        self.assertFalse(revoked["active"])
        self.assertEqual(revoked["first_success_at"], success["first_success_at"])
        self.assertEqual(revoked["last_seen"], success["last_seen"])
        self.call(old, "GET", "/whoami", expected=401)
        self.call(self.browser, "DELETE", "/agent")
        self.assertEqual(self.status(), revoked)
        replaced = self.issue()
        self.call(replaced, "GET", "/whoami")
        self.issue()
        self.call(replaced, "GET", "/whoami", expected=401)
        newest = self.status()
        self.assertTrue(newest["active"])
        self.assertGreater(newest["created_at"], success["created_at"])
        for field in ("first_success_at", "last_seen", "revoked_at"):
            self.assertIsNone(newest[field])

    def test_legacy_first_call_stays_unknown(self):
        old_browser = Transport(self.base)
        old_browser.headers["Cookie"] = "at_session=" + self.legacy_cookie
        before = self.call(old_browser, "GET", "/me")["agent"]
        self.assertEqual(before["last_seen"], self.legacy_last)
        self.assertIsNone(before["created_at"])
        self.assertIsNone(before["first_success_at"])
        self.call(Transport(self.base, self.legacy_token), "GET", "/whoami")
        after = self.call(old_browser, "GET", "/me")["agent"]
        self.assertGreater(after["last_seen"], self.legacy_last)
        self.assertIsNone(after["first_success_at"])


if __name__ == "__main__":
    unittest.main()
