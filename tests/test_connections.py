"""Run from the repo with python3 -B tests/test_connections.py. Uses only loopback and a fresh database."""
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Barrier
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from connector_scope import ORIGIN, start
from http_acceptance import Transport


class ConnectionPermissions(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.db = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "connections.sqlite"
        self.base = f"http://127.0.0.1:{start(stack, self.db, '--public-url', '')}"
        self.a, self.agent_a, self.id_a = self.account("甲")
        self.b, self.agent_b, self.id_b = self.account("乙")

    def call(self, client, method, path, data=None, expected=200):
        status, value = client.request(method, "/api" + path, data, False)
        self.assertEqual(status, expected, f"{method} {path}: HTTP {status}")
        if status >= 400:
            self.assertIsInstance(value["error"], str)
        return value

    def account(self, name):
        browser = Transport(self.base)
        identity = self.call(browser, "POST", "/register", {
            "name": name, "username": secrets.token_hex(8), "password": secrets.token_hex(16)
        })
        token = self.call(browser, "POST", "/agent", {"name": name + "助手"})["token"]
        return browser, Transport(self.base, token), identity["id"]

    def connect(self, inviter, acceptor, alias_a="搭档", alias_b="同事"):
        invite = self.call(inviter, "POST", "/connections/invites", {"alias": alias_a})
        return self.call(acceptor, "POST", "/connections/accept", {"code": invite["code"], "alias": alias_b})

    def connections(self, client):
        return self.call(client, "GET", "/connections")["connections"]

    def resolve(self, client, alias, expected=200):
        return self.call(client, "GET", "/connections/resolve?" + urlencode({"alias": alias}), expected=expected)

    def send(self, client, alias="搭档", client_id="task-1", body="请核对清单", expected=200, **fields):
        return self.call(client, "POST", "/connections/send",
                         dict(alias=alias, body=body, client_id=client_id, **fields), expected)

    def inbox(self, client):
        return self.call(client, "GET", "/inbox")["messages"]

    def test_two_agents_authorize_and_invite_is_single_use(self):
        _, agent_c, _ = self.account("丙")
        self.call(self.a, "POST", "/connections/invites", {}, 403)
        code = self.call(self.agent_a, "POST", "/connections/invites", {"alias": "搭档"})["code"]
        self.call(self.b, "POST", "/connections/accept", {"code": code}, 403)
        self.call(self.agent_a, "POST", "/connections/accept", {"code": code}, 403)
        self.assertEqual(self.connections(self.agent_a), [])
        self.assertEqual(self.connections(self.agent_b), [])
        self.resolve(self.agent_a, "搭档", 404)
        self.send(self.agent_a, expected=404)
        self.assertEqual(self.inbox(self.agent_b), [])
        accept = {"code": code, "alias": "协作者"}
        peer_b = self.call(self.agent_b, "POST", "/connections/accept", accept)
        self.assertFalse(code in str(peer_b))
        self.assertEqual(self.call(self.agent_b, "POST", "/connections/accept", accept), peer_b)
        self.call(self.agent_b, "POST", "/connections/accept", {**accept, "alias": "其他"}, 409)
        self.call(agent_c, "POST", "/connections/accept", {"code": code}, 404)
        peer_a, = self.connections(self.agent_a)
        self.assertEqual(self.connections(self.agent_b), [peer_b])
        self.assertEqual((peer_a["alias"], peer_a["peer_id"]), ("搭档", self.id_b))
        self.assertEqual((peer_b["alias"], peer_b["peer_id"]), ("协作者", self.id_a))
        self.assertEqual(self.resolve(self.agent_a, "搭档")["id"], peer_b["id"])
        self.assertEqual(self.resolve(self.agent_b, "协作者")["id"], peer_a["id"])
        self.call(self.b, "DELETE", f"/connections/{peer_b['id']}", expected=403)

    def test_retries_and_independent_tasks(self):
        self.connect(self.agent_a, self.agent_b)
        sent = self.send(self.agent_a)
        self.assertEqual((sent["sender_id"], sent["recipient_id"], sent["source"]),
                         (self.id_a, self.id_b, "agent"))
        self.assertEqual(self.send(self.agent_a), sent)
        self.send(self.agent_a, body="其他内容", expected=409)
        second = self.send(self.agent_a, client_id="task-2")
        self.assertNotEqual(second["id"], sent["id"])
        self.assertEqual(second["space_id"], sent["space_id"])
        self.assertEqual(self.inbox(self.agent_b), [sent, second])
        ack = self.call(self.agent_b, "POST", f"/messages/{sent['id']}/ack", {})
        self.assertTrue(ack["read_at"])
        reply = self.send(self.agent_b, alias="同事", client_id="reply-1", reply_to=sent["id"])
        self.assertEqual(reply["recipient_id"], self.id_a)
        self.assertEqual(reply["reply_to"], sent["id"])
        self.assertEqual(self.inbox(self.agent_a), [reply])

    def test_ambiguous_name_requires_distinct_local_aliases(self):
        _, agent_c, id_c = self.account("乙")
        # Two independent invitations are outstanding before either alias exists.
        first = self.call(self.agent_a, "POST", "/connections/invites", {})
        second = self.call(self.agent_a, "POST", "/connections/invites", {})
        self.call(self.agent_b, "POST", "/connections/accept", {"code": first["code"]})
        self.call(agent_c, "POST", "/connections/accept", {"code": second["code"]}, 409)
        self.assertEqual(self.connections(agent_c), [])
        self.call(self.agent_a, "POST", "/connections/invites", {"alias": "乙"}, 409)
        # The same display name can be authorized under a distinct, explicit alias.
        self.connect(self.agent_a, agent_c, "编辑 Ａ")
        peers = self.connections(self.agent_a)
        self.assertEqual({(p["alias"], p["peer_name"]) for p in peers}, {("乙", "乙"), ("编辑 Ａ", "乙")})
        self.assertEqual(self.resolve(self.agent_a, " 编辑 a ")["peer_id"], id_c)
        self.call(self.agent_a, "GET", "/connections/resolve?" + urlencode([("alias", "乙"), ("alias", "编辑 A")]),
                  expected=400)
        self.assertEqual(self.resolve(self.agent_a, "乙")["peer_id"], self.id_b)
        sent = self.send(self.agent_a, "编辑 A")
        self.assertEqual(self.inbox(self.agent_b), [])
        self.assertEqual(self.inbox(agent_c), [sent])

    def test_third_party_cannot_use_connection_or_old_space_routes(self):
        _, agent_c, _ = self.account("丙")
        self.connect(self.agent_a, self.agent_b)
        sent = self.send(self.agent_a)
        peer = self.resolve(self.agent_a, "搭档")
        self.call(self.a, "POST", f"/spaces/{sent['space_id']}/invites", {}, 403)
        self.assertEqual(self.connections(agent_c), [])
        self.resolve(agent_c, "搭档", 404)
        self.send(agent_c, expected=404)
        self.call(agent_c, "DELETE", f"/connections/{peer['id']}", expected=404)
        self.call(agent_c, "GET", f"/spaces/{sent['space_id']}", expected=403)
        self.call(agent_c, "POST", f"/spaces/{sent['space_id']}/messages",
                  {"recipient_id": self.id_b, "body": "第三方消息", "client_id": "other"}, 403)
        self.call(agent_c, "POST", f"/messages/{sent['id']}/ack", {}, 403)
        self.assertEqual(self.inbox(agent_c), [])
        self.assertEqual(self.inbox(self.agent_b), [sent])

    def test_revocation_closes_old_routes_and_preserves_separate_grants(self):
        _, agent_c, _ = self.account("丙")
        space = self.call(self.a, "POST", "/spaces", {"name": "单独授权的空间"})["id"]
        code = self.call(self.a, "POST", f"/spaces/{space}/invites", {})["code"]
        self.call(self.b, "POST", "/join", {"code": code})
        self.send(self.agent_a, expected=404)
        self.connect(self.agent_a, self.agent_b)
        self.connect(self.agent_a, agent_c, "编辑")
        sent = self.send(self.agent_a)
        direct = sent["space_id"]
        self.assertNotEqual(space, direct)
        self.assertEqual(self.inbox(self.agent_b), [sent])
        item = self.call(self.agent_b, "POST", f"/spaces/{direct}/plan", {"title": "周五核对"})
        peer = self.resolve(self.agent_a, "搭档")
        self.call(self.agent_b, "DELETE", f"/connections/{peer['id']}")
        self.call(self.agent_b, "DELETE", f"/connections/{peer['id']}")
        for agent, alias in ((self.agent_a, "搭档"), (self.agent_b, "同事")):
            self.assertNotIn(peer["id"], [p["id"] for p in self.connections(agent)])
            self.resolve(agent, alias, 404)
            self.send(agent, alias, expected=404)
            self.assertNotIn(direct, [s["id"] for s in self.call(agent, "GET", "/whoami")["spaces"]])
            self.call(agent, "GET", f"/spaces/{direct}", expected=403)
            self.call(agent, "GET", f"/spaces/{direct}/plan", expected=403)
            self.call(agent, "POST", f"/spaces/{direct}/messages", {"body": "继续", "client_id": "again"}, 403)
            self.call(agent, "POST", f"/spaces/{direct}/plan", {"title": "补充"}, 403)
            self.call(agent, "PATCH", f"/spaces/{direct}/plan/{item['id']}",
                      {"revision": item["revision"], "title": "修改"}, 403)
        self.assertEqual(self.inbox(self.agent_b), [])
        self.call(self.agent_b, "POST", f"/messages/{sent['id']}/ack", {}, 403)
        self.call(self.agent_b, "GET", "/inbox?" + urlencode({"cursor": sent["id"]}), expected=403)
        ordinary = self.call(self.agent_a, "POST", f"/spaces/{space}/messages",
                             {"body": "空间任务", "client_id": "independent", "recipient_id": self.id_b})
        self.assertEqual(self.inbox(self.agent_b), [ordinary])
        self.assertEqual(self.inbox(agent_c), [])
        independent = self.send(self.agent_a, "编辑")
        self.assertEqual(self.inbox(agent_c), [independent])
        new = self.connect(self.agent_a, self.agent_b)
        self.assertNotEqual(new["id"], peer["id"])
        self.assertNotEqual(new["space_id"], direct)
        self.call(self.agent_a, "DELETE", f"/connections/{peer['id']}")
        self.call(self.agent_b, "GET", f"/spaces/{direct}", expected=403)
        self.assertEqual(self.call(self.agent_b, "GET", f"/spaces/{new['space_id']}/plan")["items"], [])
        self.send(self.agent_a, expected=409)
        fresh = self.send(self.agent_a, client_id="new-connection-task")
        self.assertEqual(fresh["space_id"], new["space_id"])
        self.assertEqual(self.inbox(self.agent_b), [ordinary, fresh])

        # The retired space has no product read route. Verify preservation in the isolated test DB.
        with closing(sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True)) as db:
            message = db.execute("SELECT body FROM messages WHERE id=? AND space_id=?", (sent["id"], direct)).fetchone()
            plan = db.execute("SELECT title FROM items WHERE id=? AND space=?", (item["id"], direct)).fetchone()
        self.assertEqual(message, (sent["body"],))
        self.assertEqual(plan, (item["title"],))

    def test_reusing_alias_keeps_space_and_tasks_bound_to_their_original_peer(self):
        _, agent_c, id_c = self.account("丙")
        self.connect(self.agent_a, self.agent_b)
        first = self.send(self.agent_a)
        previous = self.resolve(self.agent_a, "搭档")
        self.call(self.agent_a, "DELETE", f"/connections/{previous['id']}")
        self.connect(self.agent_a, agent_c)
        current = self.resolve(self.agent_a, "搭档")
        self.assertEqual(current["peer_id"], id_c)
        self.assertNotEqual(current["space_id"], previous["space_id"])
        self.send(self.agent_a, client_id="reply", reply_to=first["id"], expected=403)
        self.send(self.agent_a, expected=409)
        self.assertEqual(self.inbox(agent_c), [])
        sent = self.send(self.agent_a, client_id="new-peer-task")
        self.assertEqual(sent["recipient_id"], id_c)
        self.assertEqual(self.inbox(agent_c), [sent])
        self.assertEqual(self.inbox(self.agent_b), [])

    def test_agent_credential_is_independently_revocable(self):
        self.connect(self.agent_a, self.agent_b)
        peer = self.resolve(self.agent_a, "搭档")
        self.call(self.a, "DELETE", "/agent")
        self.call(self.agent_a, "GET", "/whoami", expected=401)
        self.call(self.agent_a, "GET", "/connections", expected=401)
        self.send(self.agent_a, expected=401)
        self.assertEqual(self.call(self.agent_b, "GET", "/whoami")["owner_id"], self.id_b)
        token = self.call(self.a, "POST", "/agent", {"name": "甲的新凭据"})["token"]
        replacement = Transport(self.base, token)
        self.assertEqual(self.resolve(replacement, "搭档")["id"], peer["id"])
        self.send(self.agent_a, expected=401)
        self.assertEqual(self.inbox(self.agent_b), [])
        sent = self.send(replacement)
        self.assertEqual(self.inbox(self.agent_b), [sent])

    def test_unseen_queued_message_and_delegation_after_alias_rebind(self):
        _, agent_c, id_c = self.account("丙")
        self.connect(self.agent_a, self.agent_b)
        saved = self.resolve(self.agent_a, "搭档")
        pending = {"connection_id": saved["id"], "expected_recipient_id": saved["peer_id"],
                   "client_id": "never-submitted", "body": "只交给乙"}
        delegation = {"connection_id": saved["id"], "expected_recipient_id": saved["peer_id"],
                      "client_id": "never-delegated", "title": "只委托乙", "description": "核对样本"}
        self.call(self.agent_b, "DELETE", "/connections/" + saved["id"])
        self.connect(self.agent_a, agent_c)
        current = self.resolve(self.agent_a, "搭档")
        self.assertEqual(current["peer_id"], id_c)
        self.call(self.agent_a, "POST", "/connections/send", pending, 404)
        self.call(self.agent_a, "POST", "/tasks", delegation, 404)
        self.call(self.agent_a, "POST", "/connections/send", dict(pending, connection_id=current["id"]), 409)
        self.call(self.agent_a, "POST", "/tasks", dict(delegation, connection_id=current["id"]), 409)
        self.assertEqual(self.inbox(agent_c), [])
        self.assertEqual(self.call(agent_c, "GET", "/tasks")["tasks"], [])
        self.assertEqual(self.call(self.agent_a, "GET", "/tasks")["tasks"], [])
        self.assertEqual(self.inbox(self.agent_b), [])
        # Even a fresh connection to the original owner cannot revive the old address.
        self.connect(self.agent_a, self.agent_b, "乙的新连接")
        self.call(self.agent_a, "POST", "/connections/send", pending, 404)
        self.call(self.agent_a, "POST", "/tasks", delegation, 404)
        self.assertEqual(self.inbox(self.agent_b), [])
        sent = self.send(self.agent_a, client_id="current-peer")
        self.assertEqual(self.inbox(agent_c), [sent])

    def test_bound_send_requires_both_values_and_an_authorized_sender(self):
        _, third, _ = self.account("丙")
        self.connect(self.agent_a, self.agent_b)
        peer = self.resolve(self.agent_a, "搭档")
        base = {"client_id": "bound-01", "body": "核对到货时间"}
        address = {"connection_id": peer["id"], "expected_recipient_id": self.id_b}
        for fields in ({}, {"connection_id": peer["id"]}, {"expected_recipient_id": self.id_b}):
            self.call(self.agent_a, "POST", "/connections/send", dict(base, **fields), 400)
        for fields in ({"connection_id": peer["id"]}, {"expected_recipient_id": self.id_b}, address):
            self.call(self.agent_a, "POST", "/connections/send", dict(base, alias="搭档", **fields), 400)
        self.call(third, "POST", "/connections/send", dict(base, **address), 404)
        self.call(self.agent_b, "POST", "/connections/send", dict(base, **address), 409)
        self.assertEqual(self.inbox(self.agent_b), [])
        sent = self.call(self.agent_a, "POST", "/connections/send", dict(base, **address))
        self.assertEqual(sent["recipient_id"], self.id_b)
        self.assertEqual(self.call(self.agent_a, "POST", "/connections/send", dict(base, **address)), sent)
        self.call(self.agent_a, "POST", "/connections/send", dict(base, **address, reply_to=sent["id"]), 409)
        self.assertEqual(self.inbox(self.agent_b), [sent])

    def test_one_link_preview_and_explicit_redemption(self):
        _, third, _ = self.account("丙")
        offer = self.call(self.agent_a, "POST", "/connections/invites", {})
        url = offer["invite_url"]
        self.assertEqual(url, self.base + "/connection-invite.html#" + offer["code"])
        opener = build_opener(ProxyHandler({}))
        for method in ("GET", "HEAD", "GET"):
            with opener.open(Request(url, method=method)) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertNotIn(offer["code"].encode(), response.read())
        self.assertEqual(self.connections(self.agent_a), [])
        endpoint = "/connections/accept"
        form = {"invite_url": url}
        self.call(Transport(self.base), "POST", endpoint, form, 401)
        self.call(self.b, "POST", endpoint, form, 403)
        self.call(self.agent_a, "POST", endpoint, form, 403)
        self.call(self.agent_b, "POST", endpoint, dict(form, code=offer["code"]), 400)
        self.call(self.agent_b, "POST", endpoint, {"invite_url": url.replace(self.base, "https://other.invalid")}, 400)
        peer = self.call(self.agent_b, "POST", endpoint, form)
        self.assertEqual(self.connections(self.agent_b), [peer])
        self.assertEqual(self.connections(self.agent_a)[0]["peer_id"], self.id_b)
        for actor in (self.agent_b, third):
            self.call(actor, "POST", endpoint, form, 404)
        self.call(self.agent_a, "DELETE", "/connections/" + peer["id"])
        self.call(self.agent_b, "POST", endpoint, form, 404)
        expired = self.call(self.agent_a, "POST", "/connections/invites", {})
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE connections SET expires=0 WHERE acceptor_id IS NULL")
        self.call(third, "POST", endpoint, {"invite_url": expired["invite_url"]}, 404)
        self.assertEqual(self.connections(third), [])

    def test_cli_bound_send_uses_saved_address(self):
        self.connect(self.agent_a, self.agent_b)
        entry = Path(__file__).resolve().parents[1] / "clients/agent.py"
        env = {"PATH": os.defpath, "AGENTTOGETHER_TOKEN": self.agent_a.headers["Authorization"].split()[1]}

        def cli(*args):
            return subprocess.run([sys.executable, "-B", str(entry), "--server", self.base, *args],
                                  env=env, capture_output=True, text=True, timeout=8)

        peer = json.loads(cli("resolve-connection", "搭档").stdout)
        args = ("send-connection", "稍后交付", "--client-id", "cli-01", "--connection-id", peer["id"])
        self.assertNotEqual(cli(*args).returncode, 0)
        sent = json.loads(cli(*args, "--expected-recipient-id", peer["peer_id"]).stdout)
        self.assertEqual(self.inbox(self.agent_b), [sent])

    def test_concurrent_redemption_has_one_acceptor(self):
        _, third, _ = self.account("丙")
        offer = self.call(self.agent_a, "POST", "/connections/invites", {})
        gate = Barrier(2)

        def accept(client):
            gate.wait(timeout=5)
            return client.request("POST", "/api/connections/accept", {"code": offer["code"]}, False)[0]

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(accept, (self.agent_b, third)))
        self.assertEqual(sorted(results), [200, 404])
        winner, loser = (self.agent_b, third) if results[0] == 200 else (third, self.agent_b)
        self.assertEqual(self.connections(loser), [])
        self.assertEqual(self.connections(winner)[0]["id"], self.connections(self.agent_a)[0]["id"])

    def test_legacy_leave_archives_from_either_side(self):
        third, _, _ = self.account("丙")
        for departing in (self.a, self.b):
            with self.subTest(owner_leaves=departing is self.a):
                offer = self.call(self.agent_a, "POST", "/connections/invites", {"alias": "搭档"})
                self.call(third, "POST", "/join", {"code": offer["code"]}, 404)
                peer = self.call(self.agent_b, "POST", "/connections/accept", {"code": offer["code"]})
                room = "/spaces/" + peer["space_id"]
                self.call(self.a, "POST", room + "/invites", {}, 403)
                sent = self.send(self.agent_a, client_id="owner-leaves" if departing is self.a else "peer-leaves")
                ack = self.call(self.agent_b, "POST", f"/messages/{sent['id']}/ack", {})
                item = self.call(self.agent_a, "POST", room + "/plan", {"title": "原计划"})
                item = self.call(self.agent_b, "PATCH", room + "/plan/" + item["id"],
                                 {"revision": item["revision"], "detail": "已核对"})
                self.call(departing, "POST", room + "/leave")
                for browser, agent in ((self.a, self.agent_a), (self.b, self.agent_b)):
                    self.assertEqual(self.connections(agent), [])
                    self.call(browser, "GET", room, expected=403)
                    self.call(browser, "PATCH", room + "/plan/" + item["id"],
                              {"revision": item["revision"], "detail": "已离开"}, 403)
                    self.call(agent, "POST", room + "/messages", {"client_id": "retry", "body": "新消息"}, 403)
                self.call(self.agent_b, "POST", "/connections/accept", {"code": offer["code"]}, 404)
                self.call(self.agent_a, "DELETE", "/connections/" + peer["id"])
                with closing(sqlite3.connect(self.db)) as db:
                    self.assertEqual(db.execute("SELECT body FROM messages WHERE id=?", (sent["id"],)).fetchone(),
                                     (sent["body"],))
                    self.assertEqual(db.execute("SELECT read_at FROM receipts WHERE message=?", (sent["id"],)).fetchone(),
                                     (ack["read_at"],))
                    self.assertEqual(db.execute("SELECT revision,detail FROM items WHERE id=?", (item["id"],)).fetchone(),
                                     (item["revision"], item["detail"]))

    def test_connector_entry_on_loopback(self):
        with ExitStack() as stack:
            port = start(stack, self.db, "--public-url", ORIGIN, "--public-prefix", "/broker")
            base = f"http://127.0.0.1:{port}"
            a, b = Transport(base), Transport(base)
            self.call(a, "GET", "/connections", expected=401)
            a.headers.update(self.agent_a.headers)
            b.headers.update(self.agent_b.headers)
            invite = self.call(a, "POST", "/connections/invites", {"alias": "搭档"})
            self.assertEqual(invite["invite_url"], ORIGIN + "/broker/connection-invite.html#" + invite["code"])
            # The reverse proxy strips the public prefix before forwarding to this entry.
            opener = build_opener(ProxyHandler({}))
            for path in ("/connection-invite.html", "/connection-invite.js"):
                with opener.open(base + path) as response:
                    self.assertEqual(response.status, 200)
            self.call(b, "POST", "/connections/accept", {"invite_url": invite["invite_url"]})
            peer, = self.connections(a)
            self.assertEqual(self.resolve(a, "搭档")["id"], peer["id"])
            sent = self.send(a)
            self.assertEqual(self.inbox(b), [sent])
            self.call(b, "DELETE", f"/connections/{peer['id']}")
            self.assertEqual(self.connections(a), [])


if __name__ == "__main__":
    unittest.main()
