"""Exercise recovery through the public HTTP handler on a disposable loopback relay."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clients.public_connect import Remote, ServiceError
from public_relay.__main__ import serve
from storage import Service, connect, digest, init_db


class PublicRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "synthetic.sqlite"
        self.password = secrets.token_urlsafe(18)
        self.new_password = secrets.token_urlsafe(18)

        # This account predates the public recovery schema.
        init_db(self.db)
        with closing(connect(self.db)) as db, db:
            legacy = Service(db)
            legacy.register({"name": "Synthetic owner", "username": "owner", "password": self.password})
            self.owner_id = legacy.owner
            self.session = legacy.new_session

        relay = serve(self.db, 0, None)
        self.addCleanup(relay.server_close)
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.shutdown)
        self.remote = Remote(relay.base)
        self.post = self.remote.post

    def key(self, session):
        return self.post("account/create_key", {"name": "Test assistant", "scopes": ["pair", "read", "send"]},
                         session)["token"]

    def issue(self):
        result = self.post("account/recovery_issue", {"password": self.password}, self.session)
        self.assertEqual(set(result), {"recovery_code"})
        return result["recovery_code"]

    def payload(self, code):
        return {"username": "OWNER", "recovery_code": code, "new_password": self.new_password}

    def failure(self, path, data, token=""):
        with self.assertRaises(ServiceError) as failure:
            self.post(path, data, token)
        return failure.exception.status, str(failure.exception)

    def test_issue_requires_session_and_password_and_stores_only_latest_hash(self):
        agent = self.key(self.session)
        args = {"password": self.password}
        for token in ("", agent):
            self.assertEqual(self.failure("account/recovery_issue", args, token)[0], 401)
        first = self.issue()
        self.assertEqual(self.failure("account/recovery_issue", {}, self.session),
                         self.failure("account/recovery_issue", {"password": "incorrect"}, self.session))
        with closing(connect(self.db)) as db:
            def stored():
                return [tuple(row) for row in db.execute("SELECT * FROM public_recovery_codes")]

            self.assertEqual(stored(), [(self.owner_id, digest(first))])
            second = self.issue()
            self.assertNotEqual(first, second)
            self.assertEqual(stored(), [(self.owner_id, digest(second))])
            # No API or account/profile field returns an earlier recovery code.
            self.assertNotIn(second, str(self.post("account/agents", {}, self.session)))
            self.assertFalse(any(second in line for line in db.iterdump()))
        stale = self.failure("account/recover", self.payload(first))
        self.assertEqual(self.post("account/recover", self.payload(second)), {"ok": True})
        self.assertEqual(self.failure("account/recover", self.payload(second)), stale)
        with closing(connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM public_recovery_codes").fetchone()[0], 0)

    def test_invalid_inputs_and_unknown_accounts_have_one_response(self):
        args = self.payload(self.issue())
        other = {"name": "Other", "username": "other", "password": secrets.token_urlsafe(18)}
        self.post("account/register", other)
        attempts = [dict(args, recovery_code=secrets.token_urlsafe(32)), dict(args, username="unknown"),
                    dict(args, username="other"), dict(args, new_password="short"), dict(args, recovery_code=None), {}]
        failures = {self.failure("account/recover", attempt) for attempt in attempts}
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures.pop()[0], 403)
        self.assertEqual(self.post("account/recover", args), {"ok": True})

    def approve_device(self, session):
        device = self.post("account/begin", {"name": "Synthetic device"})
        self.post("account/approve", {"code": device["url"].split("#device=")[1], "verify_code": device["code"],
                                      "scopes": ["read"]}, session)
        return {"secret": device["secret"]}

    def oauth_code(self, session):
        redirect = "http://127.0.0.1:8177/callback"
        client = self.post("register", {"redirect_uris": [redirect]})["client_id"]
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        query = urlencode(dict(client_id=client, redirect_uri=redirect, response_type="code", scope="read",
                               code_challenge_method="S256", code_challenge=challenge))
        with self.assertRaises(HTTPError) as redirect_response:
            self.remote.http.open(self.remote.base + "/authorize?" + query)
        with redirect_response.exception as response:
            self.assertEqual(response.status, 302)
            ticket = response.headers["Location"].split("#authorize=")[1]
        decision = self.post("account/oauth_approve", {"request": ticket, "scopes": ["read"]}, session)
        code = parse_qs(urlsplit(decision["redirect"]).query)["code"][0]
        return Request(self.remote.base + "/token", data=urlencode(dict(grant_type="authorization_code",
                       client_id=client, redirect_uri=redirect, code_verifier=verifier, code=code)).encode(),
                       headers={"Content-Type": "application/x-www-form-urlencoded"})

    def test_reset_revokes_only_owners_grants_and_keeps_contact_paused(self):
        peer = self.post("account/register", {"name": "Peer", "username": "peer",
                                             "password": secrets.token_urlsafe(18)})["session"]
        peer_agent = self.key(peer)
        old_agent = self.key(self.session)
        first_invite = self.post("tools/invite", {}, old_agent)
        contact = self.post("tools/accept_invite", {"code": first_invite["code"]}, peer_agent)["id"]
        open_invite = self.post("tools/invite", {}, old_agent)
        other_session = self.post("account/login", {"username": "owner", "password": self.password})["session"]
        pending = self.approve_device(self.session)
        issued = self.approve_device(self.session)
        device_agent = self.post("account/poll", issued)["token"]
        peer_device = self.approve_device(peer)
        owner_code = self.oauth_code(self.session)
        peer_code = self.oauth_code(peer)

        self.assertEqual(self.post("account/recover", self.payload(self.issue())), {"ok": True})
        for session in (self.session, other_session):
            self.assertEqual(self.failure("account/agents", {}, session)[0], 401)
        for token in (old_agent, device_agent):
            self.assertEqual(self.failure("tools/identity", {}, token)[0], 401)
        for device in (pending, issued):
            self.assertEqual(self.failure("account/poll", device)[0], 410)
        with self.assertRaises(HTTPError) as rejected:
            self.remote.http.open(owner_code)
        with rejected.exception as response:
            self.assertEqual(json.load(response)["error"], "invalid_grant")
        with self.remote.http.open(peer_code) as response:
            self.assertIn("access_token", json.load(response))
        self.assertEqual(self.post("account/poll", peer_device)["status"], "connected")
        self.assertEqual(self.failure("tools/accept_invite", {"code": open_invite["code"]}, peer_agent)[0], 404)

        self.assertEqual(self.failure("account/login", {"username": "owner", "password": self.password})[0], 401)
        fresh = self.post("account/login", {"username": "owner", "password": self.new_password})["session"]
        self.assertEqual(self.post("account/agents", {}, fresh)["agents"], [])
        fresh_agent = self.key(fresh)
        self.assertFalse(self.post("tools/contacts", {}, fresh_agent)["connections"])
        self.assertEqual(self.failure("tools/claim_connection", {"connection_id": contact}, fresh_agent)[0], 404)
        for session in (fresh, peer):
            row, = self.post("owner/contacts", {}, session)["connections"]
            self.assertEqual((row["id"], row["state"], row["can_send"]), (contact, "paused", False))

    def test_concurrent_redemption_changes_password_once(self):
        code = self.issue()
        barrier = threading.Barrier(2)

        def attempt(password):
            barrier.wait(timeout=5)
            try:
                self.post("account/recover", dict(self.payload(code), new_password=password))
                return True
            except ServiceError as error:
                self.assertEqual(error.status, 403)
                return False

        passwords = [secrets.token_urlsafe(18) for _ in range(2)]
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(attempt, passwords))
        self.assertCountEqual(results, [True, False])
        winner = passwords[results.index(True)]
        loser = passwords[results.index(False)]
        self.assertEqual(self.failure("account/login", {"username": "owner", "password": loser})[0], 401)
        self.assertIn("session", self.post("account/login", {"username": "owner", "password": winner}))

    def test_failed_cleanup_rolls_back_password_grants_and_code(self):
        agent = self.key(self.session)
        args = self.payload(self.issue())
        with closing(connect(self.db)) as db:
            db.execute("""CREATE TRIGGER synthetic_fault BEFORE DELETE ON public_agents
                          BEGIN SELECT * FROM missing_synthetic_table; END""")
            self.assertEqual(self.failure("account/recover", args)[0], 503)
            self.assertTrue(self.post("account/agents", {}, self.session)["agents"])
            self.assertEqual(self.post("tools/identity", {}, agent)["owner"], "Synthetic owner")
            self.assertIn("session", self.post("account/login", {"username": "owner", "password": self.password}))
            db.execute("DROP TRIGGER synthetic_fault")
        self.assertEqual(self.post("account/recover", args), {"ok": True})


if __name__ == "__main__":
    unittest.main()
