"""Public relay contracts for separately authorized assistants of one owner."""
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clients.public_connect import Remote, ServiceError
from public_relay.__main__ import serve


class PublicOwnAgents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        relay = serve(Path(tmp.name) / "relay.sqlite", 0, None)
        self.addCleanup(relay.server_close)
        thread = threading.Thread(target=relay.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(relay.shutdown)
        self.post = Remote(relay.base).post
        self.owner = self.account("Alice")
        self.writer = self.grant(self.owner, "Writer")["token"]
        self.reader_grant = self.grant(self.owner, "Reader")
        self.reader = self.reader_grant["token"]

    def account(self, name):
        return self.post("account/register", {
            "name": name, "username": name, "password": secrets.token_urlsafe(20),
        })["session"]

    def grant(self, owner, name):
        return self.post("account/create_key", {
            "name": name, "scopes": ["pair", "read", "send"],
        }, owner)

    def tool(self, token, operation, **args):
        return self.post("tools/" + operation, args, token)

    def invite(self, **options):
        return self.tool(self.writer, "invite", **options)["code"]

    def pair(self, peer, **options):
        return self.tool(peer, "accept_invite", code=self.invite(**options))["id"]

    def send(self, token, connection, body, client_id):
        return self.tool(token, "send", connection_id=connection, body=body, client_id=client_id)["id"]

    def contacts(self, token):
        return [c["id"] for c in self.tool(token, "contacts")["connections"]]

    def inbox(self, token):
        return [m["id"] for m in self.tool(token, "inbox")["messages"]]

    def assert_denied(self, token, operation, *, statuses=(403, 404), **args):
        with self.assertRaises(ServiceError, msg=operation) as caught:
            self.tool(token, operation, **args)
        self.assertIn(caught.exception.status, statuses, str(caught.exception))

    def test_self_invite_requires_another_authorized_assistant_of_its_owner(self):
        external = self.grant(self.account("Beryl"), "External")["token"]
        code = self.invite(audience="self")
        self.assert_denied(external, "accept_invite", code=code)
        self.assert_denied(self.writer, "accept_invite", code=code, statuses=(403, 404, 409))
        with self.assertRaises(ServiceError) as denied:
            self.post("owner/accept_invite", {"code": code}, self.owner)
        self.assertEqual(denied.exception.status, 403)
        preview = self.tool(self.reader, "preview_invite", code=code)
        self.assertEqual(preview["assistant"], "Writer")
        contact = self.tool(self.reader, "accept_invite", code=code)
        self.assertEqual(contact["state"], "ready")
        third = self.grant(self.owner, "Third")["token"]
        self.assert_denied(third, "accept_invite", code=code, statuses=(403, 404, 409))
        self.assertEqual(self.contacts(third), [])

    def test_ordinary_invite_identifies_both_assistants(self):
        code = self.invite()
        self.assert_denied(self.writer, "accept_invite", code=code, statuses=(403, 404, 409))
        connection = self.tool(self.reader, "accept_invite", code=code)["id"]
        for token, local, peer in ((self.writer, "Writer", "Reader"), (self.reader, "Reader", "Writer")):
            contact, = self.tool(token, "contacts")["connections"]
            self.assertEqual((contact["id"], contact["local_agent"], contact["peer_agent"]),
                             (connection, local, peer))
            self.assertEqual((contact["state"], contact["can_send"], contact["can_receive"]),
                             ("ready", True, True))

    def test_recipient_address_binds_an_ordinary_invite_to_the_named_owner(self):
        external = self.grant(self.account("Beryl"), "External")["token"]
        other = self.grant(self.account("Cory"), "Other")["token"]
        address = self.tool(external, "identity")["receive_address"]
        code = self.invite(recipient_address=address)
        for token in (self.reader, other):
            self.assert_denied(token, "accept_invite", code=code)
        self.assertEqual(self.tool(external, "accept_invite", code=code)["state"], "ready")

    def test_own_recipient_address_allows_another_assistant_of_that_account(self):
        external = self.grant(self.account("Beryl"), "External")["token"]
        address = self.tool(self.reader, "identity")["receive_address"]
        code = self.invite(recipient_address=address)
        self.assert_denied(external, "accept_invite", code=code)
        self.assertEqual(self.tool(self.reader, "accept_invite", code=code)["state"], "ready")

    def test_self_audience_and_recipient_address_apply_together(self):
        external = self.grant(self.account("Beryl"), "External")["token"]
        own_address = self.tool(self.reader, "identity")["receive_address"]
        external_address = self.tool(external, "identity")["receive_address"]
        # Disjoint restrictions may be rejected at issue time or at redemption.
        try:
            code = self.invite(audience="self", recipient_address=external_address)
        except ServiceError as error:
            self.assertIn(error.status, (400, 403, 409, 422))
        else:
            for token in (self.reader, external):
                self.assert_denied(token, "accept_invite", code=code)
        connection = self.pair(self.reader, audience="self", recipient_address=own_address)
        self.assertEqual(self.contacts(self.reader), [connection])

    def test_inbox_and_replies_are_directional_and_correlated(self):
        connection = self.pair(self.reader)
        question = self.send(self.writer, connection, "第一份清单有几项？", "first")
        later = self.send(self.writer, connection, "第二份呢？", "second")
        incoming = self.tool(self.reader, "inbox")
        self.assertEqual([(m["id"], m["body"]) for m in incoming["messages"]],
                         [(question, "第一份清单有几项？"), (later, "第二份呢？")])
        self.assertEqual(self.inbox(self.writer), [])
        waiting = self.tool(self.writer, "check_reply", message_id=question)
        self.assertEqual((waiting["status"], waiting["replies"]), ("waiting", []))
        reply = self.tool(self.reader, "reply", message_id=question, body="三项", client_id="answer")["id"]
        note = self.send(self.reader, connection, "另附说明", "note")
        self.assertEqual(self.inbox(self.writer), [reply, note])
        self.assertEqual(self.tool(self.reader, "inbox", after=incoming["cursor"])["messages"], [])
        checked = self.tool(self.writer, "check_reply", message_id=question)
        self.assertEqual(checked["status"], "replied")
        self.assertEqual([(m["id"], m["reply_to"], m["body"]) for m in checked["replies"]],
                         [(reply, question, "三项")])
        unanswered = self.tool(self.writer, "check_reply", message_id=later)
        self.assertEqual((unanswered["status"], unanswered["replies"]), ("waiting", []))

    def test_connection_and_message_access_follow_the_assistant(self):
        connection = self.pair(self.reader)
        message = self.send(self.writer, connection, "仅发给接收助手", "private")
        third = self.grant(self.owner, "Third")["token"]
        self.assertEqual(self.contacts(third), [])
        self.assertEqual(self.inbox(third), [])
        self.assert_denied(third, "send", connection_id=connection, body="测试", client_id="third")
        self.assert_denied(third, "claim_connection", connection_id=connection)
        self.assert_denied(third, "disconnect", connection_id=connection)
        for token in (third, self.writer):
            self.assert_denied(token, "inbox", after=message)
            self.assert_denied(token, "reply", message_id=message, body="答复", client_id="wrong-side")
        for token in (third, self.reader):
            self.assert_denied(token, "check_reply", message_id=message)
        self.assertEqual(self.inbox(self.reader), [message])

    def test_independent_endpoints_can_reuse_operation_ids(self):
        connection = self.pair(self.reader, audience="self")
        sent = self.send(self.writer, connection, "甲的消息", "first")
        received = self.send(self.reader, connection, "乙的消息", "first")
        self.assertNotEqual(sent, received)
        self.assertEqual(self.send(self.writer, connection, "甲的消息", "first"), sent)
        self.assertEqual(self.inbox(self.writer), [received])
        self.assertEqual(self.inbox(self.reader), [sent])
        self.assertEqual(len(self.post("owner/contacts", {}, self.owner)["connections"]), 1)
        self.assertEqual([m["id"] for m in self.post("owner/inbox", {}, self.owner)["messages"]], [sent, received])

    def test_two_different_agent_pairs_between_same_accounts(self):
        company = self.account("Team")
        reviews = self.grant(company, "Reviewer")["token"]
        dispatch = self.grant(company, "Planner")["token"]
        first = self.pair(reviews)
        invite = self.tool(self.reader, "invite")
        second = self.tool(dispatch, "accept_invite", code=invite["code"])["id"]
        self.assertNotEqual(first, second)
        message = self.send(self.writer, first, "核对报告", "start")
        self.assertEqual(self.inbox(reviews), [message])
        self.assertEqual(self.inbox(dispatch), [])
        self.assertEqual(self.contacts(self.reader), [second])

    def test_issuer_can_withdraw_an_unused_self_invite(self):
        code = self.invite(audience="self")
        self.assert_denied(self.reader, "cancel_invite", code=code)
        self.assertTrue(self.tool(self.writer, "cancel_invite", code=code)["cancelled"])
        self.assert_denied(self.reader, "accept_invite", code=code)
        self.assertEqual(self.contacts(self.reader), [])

    def test_revoking_a_grant_pauses_its_connection(self):
        connection = self.pair(self.reader)
        self.assertEqual(self.contacts(self.reader), [connection])
        self.post("account/revoke_key", {"id": self.reader_grant["id"]}, self.owner)
        self.assert_denied(self.reader, "inbox", statuses=(401,))
        contact, = self.tool(self.writer, "contacts")["connections"]
        self.assertEqual((contact["id"], contact["state"], contact["can_send"]), (connection, "paused", False))
        self.assert_denied(self.writer, "send", connection_id=connection, body="测试", client_id="paused",
                           statuses=(409,))
        replacement = self.grant(self.owner, "Reader")["token"]
        self.assertEqual(self.contacts(replacement), [])
        self.assert_denied(replacement, "claim_connection", connection_id=connection)

    def test_disconnecting_own_pair_preserves_concurrent_cross_account_contact(self):
        external = self.grant(self.account("Beryl"), "External")["token"]
        across = self.pair(external)
        within = self.pair(self.reader)
        self.assertNotEqual(across, within)
        self.assertCountEqual(self.contacts(self.writer), [within, across])
        self.assertEqual(self.contacts(self.reader), [within])
        self.assertEqual(self.contacts(external), [across])
        private = self.send(self.writer, within, "内部问题", "internal")
        shared = self.send(self.writer, across, "合作问题", "external")
        self.assertEqual(self.inbox(self.reader), [private])
        self.assertEqual(self.inbox(external), [shared])
        self.tool(self.reader, "disconnect", connection_id=within)
        self.assertEqual(self.contacts(self.writer), [across])
        self.assertEqual(self.contacts(self.reader), [])
        self.assertEqual(self.inbox(self.reader), [])
        for token in (self.reader, self.writer):
            self.assert_denied(token, "send", connection_id=within, body="测试", client_id="closed")
        self.assert_denied(self.writer, "check_reply", message_id=private)
        answer = self.tool(external, "reply", message_id=shared, body="已收到", client_id="answer")["id"]
        self.assertEqual(self.inbox(self.writer), [answer])
        self.assertEqual([m["id"] for m in self.tool(self.writer, "check_reply", message_id=shared)["replies"]],
                         [answer])


if __name__ == "__main__":
    unittest.main()
