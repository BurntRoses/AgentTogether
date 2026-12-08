"""Authorization contracts on an ephemeral loopback relay. All accounts and mail are synthetic."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clients.public_connect import Remote, ServiceError
from native import Native
from public_relay.__main__ import serve
from storage import Service, connect


class PublicPermissions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "synthetic.sqlite"
        relay = serve(self.db, 0, None)
        self.addCleanup(relay.server_close)
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        self.addCleanup(relay.shutdown)
        self.post = Remote(relay.base).post
        self.owners, self.agents = {}, {}
        for owner, labels in (("A", ("A1", "A2")), ("B", ("B1", "B2")), ("C", ("C",))):
            self.owners[owner] = self.post("account/register", dict(
                username="synthetic-" + owner, name="Owner " + owner, password=secrets.token_urlsafe(18)))["session"]
            for label in labels:
                self.agents[label] = self.grant(owner, label)

    def grant(self, owner, name, scopes=("pair", "read", "send")):
        return self.post("account/create_key", {"name":name, "scopes":list(scopes)}, self.owners[owner])

    def rpc(self, label, method, **params):
        return self.post("mcp", {"jsonrpc":"2.0", "id":1, "method":method, "params":params},
                         self.agents[label]["token"])["result"]

    def call(self, label, name, **args):
        return self.rpc(label, "tools/call", name=name, arguments=args)

    def value(self, label, name, **args):
        result = self.call(label, name, **args)
        self.assertFalse(result.get("isError"), result)
        value = result["structuredContent"]
        self.assertEqual(json.loads(result["content"][0]["text"]), value)
        return value

    def denied(self, label, name, **args):
        result = self.call(label, name, **args)
        self.assertTrue(result["isError"])
        self.assertNotIn("structuredContent", result)

    def pair(self, issuer, recipient):
        code = self.value(issuer, "invite")["code"]
        return self.value(recipient, "accept_invite", code=code)["id"]

    def owner_bind(self, owner, label, cid):
        return self.post("account/bind_connection", {"connection_id":cid, "agent_id":self.agents[label]["id"]},
                         self.owners[owner])

    def legacy(self):
        with closing(connect(self.db)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            a, b = Service(db), Service(db)
            a.authenticate(None, self.owners["A"])
            b.authenticate(None, self.owners["B"])
            code = a.connection_invite({"alias":"Existing alias"})["code"]
            row = b.accept_connection({"code":code})
            return code, row["id"]

    def test_mcp_contacts_and_tool_catalogue(self):
        initial = self.value("A1", "contacts")
        self.assertEqual(initial, {"connections":[], "scope":"current_assistant"})
        first, second = self.pair("A1", "B1"), self.pair("A2", "B2")
        for label, peer, cid in (("A1","B1",first), ("B1","A1",first), ("A2","B2",second), ("B2","A2",second)):
            rows = self.value(label, "contacts")["connections"]
            self.assertEqual([(r["local_agent"],r["peer_agent"],r["id"]) for r in rows], [(label,peer,cid)])
        self.assertEqual(self.value("C", "contacts"), initial)
        tools = {t["name"]: t for t in self.rpc("C", "tools/list")["tools"]}
        self.assertIn("本次", tools["contacts"]["description"])
        self.assertIn("示例", self.rpc("C", "initialize")["instructions"])
        self.assertNotIn("discover", tools)
        self.assertNotIn("agents", tools)
        self.denied("C", "discover", target="Owner B")
        self.denied("C", "contacts", username="synthetic-B")
        self.agents["pair-only"] = self.grant("C", "Pair only", ["pair"])
        listed = {t["name"] for t in self.rpc("pair-only", "tools/list")["tools"]}
        for name in ("invite", "accept_invite", "claim_connection", "contacts"):
            self.assertNotIn(name, listed)
            self.denied("pair-only", name)
        with self.assertRaises(ServiceError) as wrong_identity:
            self.post("account/agents", {}, self.agents["A1"]["token"])
        self.assertEqual(wrong_identity.exception.status, 401)

    def test_invite_addresses_do_not_query_registration(self):
        known = self.value("B1", "identity")["receive_address"]
        unknown = "at-contact-" + str(uuid4())
        results = [self.value("A1", "invite", recipient_address=address) for address in (known, unknown)]
        self.assertEqual(set(results[0]), set(results[1]))
        for address, invitation in zip((known, unknown), results):
            self.assertNotIn(address, str(invitation))
        for operation in ("preview_invite", "accept_invite"):
            invalid = self.call("C", operation, code="unused-synthetic-invitation")
            self.assertTrue(invalid["isError"])
            for invitation in results:
                self.assertEqual(self.call("C", operation, code=invitation["code"]), invalid)
        self.assertEqual(self.value("B1", "accept_invite", code=results[0]["code"])["state"], "ready")

    def test_only_owner_selects_a_legacy_endpoint(self):
        code, cid = self.legacy()
        for label in self.agents:
            self.assertFalse(self.value(label, "contacts")["connections"])
            self.denied(label, "claim_connection", connection_id=cid)
            self.denied(label, "accept_invite", code=code)
        self.assertIn("code", self.value("A2", "invite", alias="Existing alias"))
        for owner, agent in (("A","B1"), ("C","C")):
            with self.assertRaises(ServiceError) as wrong:
                self.owner_bind(owner, agent, cid)
            self.assertEqual(wrong.exception.status, 404)
        with self.assertRaises(ServiceError) as wrong:
            self.post("account/bind_connection", {"connection_id":cid,"agent_id":self.agents["A2"]["id"]},
                      self.agents["A1"]["token"])
        self.assertEqual(wrong.exception.status, 401)
        self.agents["read-only"] = self.grant("A", "Reader", ["read"])
        with self.assertRaises(ServiceError) as insufficient:
            self.owner_bind("A", "read-only", cid)
        self.assertEqual(insufficient.exception.status, 403)
        self.assertEqual(self.owner_bind("A","A1",cid)["state"], "needs_binding")
        self.assertEqual(self.owner_bind("A","A1",cid)["local_agent"], "A1")
        self.assertEqual(self.owner_bind("B","B1",cid)["state"], "ready")
        for owner, bound, sibling in (("A","A1","A2"), ("B","B1","B2")):
            self.assertEqual(self.value(bound, "claim_connection", connection_id=cid)["state"], "ready")
            self.denied(sibling, "claim_connection", connection_id=cid)
            self.denied(sibling, "accept_invite", code=code)
            with self.assertRaises(ServiceError):
                self.owner_bind(owner, sibling, cid)
        self.assertEqual(self.value("B2","contacts")["connections"], [])

    def test_concurrent_owner_selection_binds_one_assistant(self):
        _, cid = self.legacy()
        start = threading.Barrier(2)

        def select(label):
            start.wait(timeout=5)
            try:
                return self.owner_bind("A", label, cid)["local_agent"]
            except ServiceError as error:
                self.assertEqual(error.status, 403)
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            selections = list(pool.map(select, ("A1", "A2")))
        self.assertEqual(selections.count(None), 1)
        winner, = [name for name in selections if name]
        self.assertEqual(self.owner_bind("A", winner, cid)["local_agent"], winner)
        self.assertEqual(len(self.value(winner, "contacts")["connections"]), 1)

    def test_existing_legacy_bindings_survive_upgrade_without_adopting_unattributed_mail(self):
        _, cid = self.legacy()
        with closing(connect(self.db)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            left = Service(db)
            left.authenticate(None, self.owners["A"])
            for name in ("A1", "B1"):
                grant = left.one("SELECT owner,id,name FROM public_agents WHERE id=?", self.agents[name]["id"])
                left.run("INSERT INTO public_endpoints VALUES(?,?,?,?,0)", cid, grant["owner"], grant["id"], grant["name"])
            left.agent = {"name":"A1"}
            old = left.send_connection({"alias":"Existing alias", "body":"Unattributed old mail", "client_id":"old"})
            # Native discovery uses the same synthetic owners' address books and exact alias/name matching.
            self.assertEqual(Native(left).discover({"target":"Owner B"})["status"], "resolved")
            for name in ("Owner C", "Nobody"):
                self.assertEqual(Native(left).discover({"target":name}), {"status":"not_found", "candidates":[]})
        self.assertEqual(self.value("A1","contacts")["connections"][0]["state"], "ready")
        self.assertEqual(self.value("B1","inbox")["messages"], [])
        self.denied("A1","check_reply",message_id=old["id"])
        self.denied("A1","send",connection_id=cid,body="Unattributed old mail",client_id="old")
        fresh = self.value("A1","send",connection_id=cid,body="New mail",client_id="new")
        self.assertEqual(self.value("B1","inbox")["cursor"], fresh["id"])
        with closing(connect(self.db)) as db:
            db.execute("UPDATE public_agents SET expires=0 WHERE id=?", (self.agents["A1"]["id"],))
        self.assertEqual(self.value("B1","contacts")["connections"][0]["state"], "paused")
        self.assertEqual(self.value("B1","inbox")["messages"], [])
        self.denied("B1","inbox",after=fresh["id"])

    def test_legacy_delivery_requires_recorded_grants(self):
        _, cid = self.legacy()
        self.owner_bind("A","A1",cid)
        self.owner_bind("B","B1",cid)
        # Account mail remains part of the owner's mailbox even after both grants were selected.
        with closing(connect(self.db)) as db, db:
            a = Service(db)
            a.authenticate(None, self.owners["A"])
            old = a.send_connection({"alias":"Existing alias", "body":"Owner mail", "client_id":"owner"})
        self.assertEqual(self.value("B1","inbox")["messages"], [])
        self.denied("B1","reply", message_id=old["id"], body="Reply", client_id="new")
        self.denied("A1","check_reply", message_id=old["id"])
        self.assertEqual([m["id"] for m in self.post("owner/inbox", {}, self.owners["B"])["messages"]], [old["id"]])
        sent = self.value("A1","send", connection_id=cid, body="Assistant mail", client_id="new")
        self.assertEqual(self.value("A1","send", connection_id=cid, body="Assistant mail", client_id="new"), sent)
        self.assertEqual(self.value("B1","inbox")["cursor"], sent["id"])
        reply = self.value("B1","reply", message_id=sent["id"], body="Answer", client_id="reply")
        self.assertEqual(self.value("A1","check_reply", message_id=sent["id"])["replies"][0]["id"], reply["id"])
        self.assertFalse(self.value("B2","inbox")["messages"])
        self.assertFalse(self.value("C","inbox")["messages"])

    def test_revoke_hides_mail_and_preserves_other_pair(self):
        _, legacy = self.legacy()
        self.owner_bind("A","A1",legacy)
        self.owner_bind("B","B1",legacy)
        direct = self.pair("B1","A2")
        other = self.pair("B2","C")
        pending = self.value("B1","invite")
        mail = {}
        for label, cid in (("A1",legacy), ("A2",direct)):
            sent = self.value(label,"send",connection_id=cid,body="Question",client_id="q")
            reply = self.value("B1","reply",message_id=sent["id"],body="Answer",client_id="r")
            mail[label] = sent["id"], reply["id"]
        self.post("account/revoke_key", {"id":self.agents["B1"]["id"]}, self.owners["B"])
        with self.assertRaises(ServiceError) as revoked:
            self.call("B1","contacts")
        self.assertEqual(revoked.exception.status, 401)
        for label, (original, answer) in mail.items():
            self.assertEqual(self.value(label,"contacts")["connections"][0]["state"], "paused")
            self.assertEqual(self.value(label,"inbox")["messages"], [])
            self.denied(label,"inbox",after=answer)
            self.denied(label,"check_reply",message_id=original)
            self.denied(label,"reply",message_id=answer,body="Reply",client_id="again")
        self.denied("C","preview_invite",code=pending["code"])
        self.denied("C","accept_invite",code=pending["code"])
        self.agents["replacement"] = self.grant("B", "B1")
        self.assertEqual(self.value("replacement","contacts")["connections"], [])
        for cid in (legacy, direct):
            self.denied("replacement", "claim_connection", connection_id=cid)
        sent = self.value("B2","send",connection_id=other,body="Still connected",client_id="other")
        self.assertEqual(self.value("C","inbox")["cursor"], sent["id"])


if __name__ == "__main__":
    unittest.main()
