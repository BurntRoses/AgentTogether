"""Task API tests against fresh, temporary brokers and synthetic identities."""
import hashlib
import json
import secrets
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Barrier
from urllib.parse import urlencode

from connector_scope import ORIGIN, start
from http_acceptance import Transport


class TaskAPI(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.db = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "tasks.sqlite"
        self.processes = self.stack.enter_context(ExitStack())
        self.local = self.server()
        self.public = self.server(ORIGIN)
        self.a, self.web_a = self.account("委托方")
        self.b, self.web_b = self.account("接单方")
        self.ab = self.connect(self.a, self.b, "分析师")

    def server(self, origin=""):
        return f"http://127.0.0.1:{start(self.processes, self.db, '--public-url', origin)}"

    def account(self, name):
        web = Transport(self.local)
        self.call(web, "POST", "/register", {"name": name, "username": secrets.token_hex(8),
                                            "password": secrets.token_hex(16)})
        token = self.call(web, "POST", "/agent", {"name": name + "助手"})["token"]
        return Transport(self.public, token), web

    def call(self, client, method, path, data=None, expected=200):
        status, result = client.request(method, "/api" + path, data, False)
        self.assertEqual(status, expected, f"{method} {path}: HTTP {status}")
        return result

    def connect(self, sender, recipient, alias):
        code = self.call(sender, "POST", "/connections/invites", {"alias": alias})["code"]
        self.call(recipient, "POST", "/connections/accept", {"code": code, "alias": "项目负责人"})
        row = self.call(sender, "GET", "/connections/resolve?" + urlencode({"alias": alias}))
        return {"connection_id": row["id"], "expected_recipient_id": row["peer_id"]}

    def creation(self, key="request-1"):
        return {**self.ab, "client_id": key, "title": "核对样本", "description": "合计金额",
                "constraints": "保留两位小数", "acceptance_criteria": "附明细"}

    def create(self, key="request-1"):
        return self.call(self.a, "POST", "/tasks", self.creation(key))

    def route(self, task, suffix=""):
        return "/tasks/" + task["id"] + suffix

    def write(self, who, task, suffix="", expected=200, **changes):
        return self.call(who, "POST" if suffix else "PATCH", self.route(task, suffix),
                         {"revision": task["revision"], **changes}, expected)

    def accepted(self, key="request-1"):
        return self.write(self.b, self.create(key), status="accepted")

    def artifact(self, who, task):
        return self.call(who, "GET", self.route(task, "/artifacts/" + task["latest_artifact_id"]))

    def denied_everywhere(self, who, task):
        artifact_id = task["latest_artifact_id"]
        self.assertNotIn(task["id"], [v["id"] for v in self.call(who, "GET", "/tasks")["tasks"]])
        for suffix in ("", "/events", "/artifacts", "/artifacts/" + artifact_id):
            self.call(who, "GET", self.route(task, suffix), expected=403)
        self.write(who, task, status="accepted", expected=403)
        self.write(who, task, "/artifacts", name="补写", content="旧授权", expected=403)
        self.write(who, task, "/handoff", **self.ab, expected=403)
        self.write(who, task, "/revoke", expected=403)

    def test_delegation_delivery_and_version_history(self):
        initial = self.create()
        self.assertEqual(self.create(), initial)
        self.assertEqual((initial["revision"], initial["status"], initial["recipient_id"]),
                         (1, "requested", self.ab["expected_recipient_id"]))
        edit = self.write(self.a, initial, title="核对费用")
        accepted = self.write(self.b, edit, status="accepted")
        self.write(self.b, accepted, status="submitted", expected=409)
        self.write(self.b, accepted, status="completed", expected=403)
        self.write(self.a, accepted, "/artifacts", name="明细", content="42", expected=403)
        content = '项目,金额\r\n茶,42.00\r\n'
        delivered = self.write(self.b, accepted, "/artifacts", name="结果.csv", content=content, media_type="text/csv")
        art = self.artifact(self.a, delivered)
        self.assertEqual((art["media_type"], art["content"], art["sha256"], art["size_bytes"]),
                         ("text/csv", content, hashlib.sha256(content.encode()).hexdigest(), len(content.encode())))
        self.assertEqual(self.call(self.b, "GET", self.route(initial, "/artifacts"))["artifacts"],
                         [{k: v for k, v in art.items() if k != "content"}])
        self.write(self.b, accepted, "/artifacts", name="重试", content=content, expected=409)
        submitted = self.write(self.b, delivered, status="submitted", note="请复核")
        final = self.write(self.a, submitted, status="completed")
        self.assertEqual(self.call(self.b, "GET", self.route(initial)), final)
        self.assertEqual(self.create(), final)
        history = self.call(self.a, "GET", self.route(initial, "/events"))["events"]
        self.assertEqual([e["task"] for e in history], [initial, edit, accepted, delivered, submitted, final])
        self.assertEqual([e["revision"] for e in history], list(range(1, 7)))
        self.assertEqual(history[4]["note"], "请复核")
        self.assertEqual(self.call(self.b, "GET", self.route(initial, "/events?after_revision=3"))["events"], history[3:])
        self.assertEqual(self.call(self.a, "GET", self.route(initial, "/events?after_revision=6"))["events"], [])

    def test_handoff_preserves_other_grant_and_old_artifacts(self):
        c, _ = self.account("接手方")
        ac = self.connect(self.a, c, "复核员")
        first = self.write(self.b, self.accepted(), "/artifacts", name="底稿", content="12")
        other = self.accepted("独立委托")
        self.denied_everywhere(c, first)
        self.write(self.b, first, "/handoff", **ac, expected=403)
        self.write(self.a, first, "/handoff", **{**ac, "expected_recipient_id": self.ab["expected_recipient_id"]},
                   expected=409)
        moved = self.write(self.a, first, "/handoff", **ac)
        self.assertEqual((moved["id"], moved["revision"], moved["status"], moved["recipient_id"]),
                         (first["id"], first["revision"]+1, "requested", ac["expected_recipient_id"]))
        self.denied_everywhere(self.b, moved)
        self.assertEqual(self.artifact(c, moved)["content"], "12")
        self.assertEqual(self.call(c, "GET", "/tasks")["tasks"], [moved])
        self.call(self.b, "GET", self.route(other, "/artifacts/" + first["latest_artifact_id"]), expected=404)
        self.call(c, "GET", self.route(other, "/events"), expected=403)
        again = self.write(c, moved, status="accepted")
        self.write(c, again, status="submitted", expected=409)
        self.write(c, again, "/artifacts", name="复核", content="12")
        self.write(self.b, other, "/artifacts", name="独立交付", content="24")
        self.assertEqual(self.create()["recipient_id"], ac["expected_recipient_id"])

    def test_single_task_revocation_and_explicit_regrant(self):
        task = self.write(self.b, self.accepted(), "/artifacts", name="原件", content="一")
        other = self.accepted("继续合作")
        revoked = self.write(self.a, task, "/revoke", note="撤回本单")
        self.denied_everywhere(self.b, revoked)
        self.assertEqual(self.artifact(self.a, revoked)["media_type"], "text/plain")
        self.assertEqual(self.call(self.b, "GET", "/tasks")["tasks"], [other])
        self.write(self.b, other, "/artifacts", name="独立交付", content="二")
        self.assertEqual(self.create(), revoked)
        renewed = self.write(self.a, revoked, "/handoff", **self.ab)
        self.assertEqual(self.call(self.b, "GET", self.route(task)), renewed)

    def test_revoked_connection_and_reused_alias_cannot_redirect_or_revive_grants(self):
        task = self.write(self.b, self.accepted(), "/artifacts", name="原件", content="甲乙")
        self.call(self.a, "DELETE", "/connections/" + self.ab["connection_id"])
        c, _ = self.account("新同名")
        ac = self.connect(self.a, c, "分析师")
        self.denied_everywhere(self.b, task)
        self.denied_everywhere(c, task)
        self.call(self.a, "POST", "/tasks", self.creation(), expected=404)
        self.call(self.a, "POST", "/tasks", {**self.creation(), **ac}, expected=409)
        self.call(self.a, "POST", "/tasks", {**self.creation("fresh"), "connection_id": ac["connection_id"]}, expected=409)
        self.call(self.a, "POST", "/tasks", {"alias":"分析师", "client_id":"fresh", "title":"一", "description":"二"}, 400)
        self.write(self.a, task, "/handoff", **self.ab, expected=404)
        self.connect(self.a, self.b, "旧同事")
        self.denied_everywhere(self.b, task)
        self.assertEqual(self.artifact(self.a, task)["content"], "甲乙")
        moved = self.write(self.a, task, "/handoff", **ac)
        self.assertEqual(self.artifact(c, moved)["content"], "甲乙")

    def test_updates_roles_and_invalid_requests_are_atomic(self):
        task = self.create()
        self.call(self.web_a, "GET", self.route(task), expected=403)
        self.call(Transport(self.public), "GET", self.route(task), expected=401)
        self.write(self.a, task, status="accepted", expected=403)
        self.write(self.b, task, title="擅改", expected=403)
        self.write(self.b, task, status="submitted", expected=409)
        self.write(self.b, task, revision=True, status="accepted", expected=400)
        self.write(self.a, task, note="单独备注", expected=400)
        self.call(self.a, "POST", "/tasks", {**self.creation(), "description":"另一任务"}, 409)
        self.call(self.a, "POST", "/tasks", {**self.creation(), "recipient_id":self.ab["expected_recipient_id"]}, 400)
        rejected = self.write(self.b, task, status="rejected", note="请补条件")
        reopened = self.write(self.a, rejected, status="requested", constraints="加两行")
        accepted = self.write(self.b, reopened, status="accepted")
        self.write(self.b, accepted, "/artifacts", name="损坏", content="a", media_type="text", expected=400)
        self.assertEqual(self.call(self.a, "GET", self.route(task, "/artifacts"))["artifacts"], [])
        self.assertEqual(self.call(self.b, "GET", self.route(task)), accepted)
        for cursor in ("-1","1.5","2&after_revision=3","999999999999999999999"):
            self.call(self.b, "GET", self.route(task, "/events?after_revision="+cursor), expected=400)
        first = self.write(self.b, accepted, "/artifacts", name="初稿", content="1")
        submitted = self.write(self.b, first, status="submitted")
        reopened = self.write(self.a, submitted, status="requested", description="复算新样本")
        accepted = self.write(self.b, reopened, status="accepted")
        self.write(self.b, accepted, status="submitted", expected=409)

    def test_concurrent_writers_and_failed_delivery_leave_one_version(self):
        task = self.accepted()
        payload = {"revision":task["revision"], "name":"交付", "content":"同一版本"}
        sync = Barrier(2)
        def submit(_):
            sync.wait()
            return self.b.request("POST", "/api"+self.route(task, "/artifacts"), payload, False)[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(submit, range(2))), [200,409])
        latest = self.call(self.a, "GET", self.route(task))
        self.assertEqual(latest["revision"], task["revision"]+1)
        # Simulate a storage failure after inserting the artifact but before recording the event.
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""CREATE TRIGGER fail_event BEFORE INSERT ON task_events
                          BEGIN SELECT RAISE(ABORT, 'test rollback'); END""")
        self.write(self.b, latest, "/artifacts", name="失败交付", content="应回滚", expected=500)
        self.assertEqual(self.call(self.a, "GET", self.route(task)), latest)
        self.assertEqual(len(self.call(self.a, "GET", self.route(task, "/artifacts"))["artifacts"]), 1)
        self.assertEqual(len(self.call(self.a, "GET", self.route(task, "/events"))["events"]), latest["revision"])

    def test_upgrade_and_restart_keep_existing_data(self):
        # Reconstruct a pre-Task database using only this test's own fixture.
        with closing(sqlite3.connect(self.db)) as db, db:
            for table in ("task_events", "task_artifacts", "tasks"):
                db.execute("DROP TABLE "+table)
        self.server()
        task = self.write(self.b, self.accepted(), "/artifacts", name="持久成果", content="保留")
        self.server()
        self.assertEqual(self.artifact(self.b, task)["content"], "保留")
        self.assertEqual(self.call(self.a, "GET", self.route(task, "/events"))["events"][-1]["task"], task)
        self.assertEqual(self.call(self.a, "GET", "/connections")["connections"][0]["id"], self.ab["connection_id"])

    def test_task_handoff_and_revoke_preserve_receipts_and_reply_links(self):
        successor, _ = self.account("接手人")
        target = self.connect(self.a, successor, "接手人")
        task = self.call(self.a, "POST", "/tasks", {**self.creation(), "notify": True})
        created, = self.call(self.b, "GET", "/inbox")["messages"]
        space = "/spaces/" + created["space_id"]
        parent = "/messages/" + created["id"]
        acknowledged = self.call(self.b, "POST", parent + "/ack", {})
        self.assertTrue(acknowledged["read_at"])
        reply = self.call(self.b, "POST", space + "/messages", {
            "reply_to": created["id"], "body": "收到委托", "client_id": "ordinary-reply"})
        declined = self.write(self.b, task, status="rejected", note="待补工作说明")
        rejection = self.call(self.a, "GET", "/inbox")["messages"][-1]
        decision = "/messages/" + rejection["id"]
        owner_receipt = self.call(self.a, "POST", decision + "/ack", {})
        self.assertTrue(owner_receipt["read_at"])
        other = self.call(self.a, "POST", "/tasks", {**self.creation("另一项"), "notify": True})
        independent = self.call(self.b, "GET", "/inbox")["messages"][-1]
        self.assertEqual(json.loads(independent["body"])["task_id"], other["id"])

        moved = self.write(self.a, declined, "/handoff", **target)
        handoff, = self.call(successor, "GET", "/inbox")["messages"]
        self.assertEqual(json.loads(handoff["body"]), {
            "task_id": task["id"], "revision": moved["revision"], "action": "handed_off"})
        self.assertNotEqual(handoff["space_id"], created["space_id"])
        self.call(successor, "GET", parent, expected=403)
        self.call(successor, "GET", decision, expected=403)
        self.assertEqual(self.call(self.b, "GET", "/inbox")["messages"], [independent])
        self.assertEqual([m["id"] for m in self.call(self.b, "GET", space)["messages"]],
                         [reply["id"], independent["id"]])
        for notice in (created, rejection):
            path = "/messages/" + notice["id"]
            self.call(self.b, "GET", path, expected=403)
            self.call(self.b, "POST", path + "/ack", {}, 403)
            self.call(self.b, "GET", "/inbox?cursor=" + notice["id"], expected=403)
            self.call(self.b, "POST", space + "/messages", {
                "reply_to": notice["id"], "client_id": "expired", "body": "迟到的回复"}, 403)
        self.assertEqual(self.call(self.b, "GET", "/messages/" + reply["id"]), reply)
        self.assertEqual({m["id"] for m in self.call(self.web_b, "GET", "/relay")["messages"]},
                         {reply["id"], independent["id"]})

        self.write(self.a, moved, "/revoke")
        self.call(successor, "GET", "/messages/" + handoff["id"], expected=403)
        self.assertEqual(self.call(successor, "GET", "/inbox")["messages"], [])
        # Reopen the same database with fresh local and connector processes.
        self.processes.close()
        self.web_a.base = self.server()
        self.a.base = self.server(ORIGIN)
        self.assertEqual(self.call(self.a, "GET", parent), acknowledged)
        self.assertEqual(self.call(self.a, "GET", decision), owner_receipt)
        self.assertEqual(self.call(self.a, "GET", "/messages/" + handoff["id"]), handoff)
        self.assertEqual(self.call(self.a, "GET", "/inbox")["messages"], [reply, owner_receipt])
        self.assertEqual(self.call(self.a, "GET", "/messages/" + reply["id"])["reply_to"], created["id"])
        for route, client in ((space, self.a), ("/relay?connection_id=" + self.ab["connection_id"], self.web_a)):
            history = {m["id"]: m for m in self.call(client, "GET", route)["messages"]}
            self.assertEqual(history[created["id"]]["read_at"], acknowledged["read_at"])
            self.assertEqual(history[rejection["id"]]["read_at"], owner_receipt["read_at"])
            self.assertEqual(history[reply["id"]]["reply_to"], created["id"])

    def test_notify_opt_in_direction_body_and_retries(self):
        form = self.creation()
        self.assertIs(self.create()["notify"], False)
        self.assertIs(self.call(self.a, "POST", "/tasks", {**form, "notify": False})["notify"], False)
        self.call(self.a, "POST", "/tasks", {**form, "notify": True}, 409)
        for invalid in (0, 1, "true", None):
            self.call(self.a, "POST", "/tasks", {**form, "notify": invalid}, 400)
        form = {**self.creation("启用通知"), "notify": True}
        task = self.call(self.a, "POST", "/tasks", form)
        self.assertIs(task["notify"], True)
        self.assertEqual(self.call(self.a, "POST", "/tasks", form), task)
        edited = self.write(self.a, task, title="新标题")
        declined = self.write(self.b, edited, status="rejected")
        reopened = self.write(self.a, declined, status="requested")
        accepted = self.write(self.b, reopened, status="accepted")
        draft = self.write(self.b, accepted, "/artifacts", name="草稿", content="私人草稿")
        submitted = self.write(self.b, draft, status="submitted", note="仅在任务内保留")
        self.write(self.b, draft, status="submitted", expected=409)
        final = self.write(self.a, submitted, status="completed")
        self.assertEqual(self.call(self.a, "POST", "/tasks", form), final)
        for who, receiver, expected in (
                (self.b, task["recipient_id"], [(task, "created"), (reopened, "reopened"), (final, "completed")]),
                (self.a, task["owner_id"], [(declined, "rejected"), (submitted, "submitted")])):
            messages = self.call(who, "GET", "/inbox")["messages"]
            self.assertEqual([(m["source"], m["recipient_id"], json.loads(m["body"])) for m in messages],
                             [("system", receiver, {"task_id": task["id"], "revision": t["revision"], "action": action})
                              for t, action in expected])
        self.call(self.a, "POST", "/connections/send", {
            **self.ab, "client_id": "fake", "body": "{}", "source": "system"}, 403)

    def test_notification_failure_rolls_back_task_and_closed_connection_allows_completion(self):
        task = self.call(self.a, "POST", "/tasks", {**self.creation(), "notify": True})
        accepted = self.write(self.b, task, status="accepted")
        draft = self.write(self.b, accepted, "/artifacts", name="交付", content="完成")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""CREATE TRIGGER fail_notice BEFORE INSERT ON messages WHEN NEW.source='system'
                          BEGIN SELECT RAISE(ABORT, 'test rollback'); END""")
        self.write(self.b, draft, status="submitted", expected=500)
        self.assertEqual(self.call(self.a, "GET", self.route(task)), draft)
        self.assertEqual(self.call(self.a, "GET", self.route(task, "/events?after_revision=3"))["events"], [])
        self.assertEqual(self.call(self.a, "GET", "/inbox")["messages"], [])
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DROP TRIGGER fail_notice")
        submitted = self.write(self.b, draft, status="submitted")
        self.call(self.b, "DELETE", "/connections/" + self.ab["connection_id"])
        self.assertEqual(self.write(self.a, submitted, status="completed")["status"], "completed")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages WHERE task_id=?", (task["id"],)).fetchone(), (2,))

    def test_existing_task_message_and_event_upgrade_with_notifications_off(self):
        task = self.create()
        original = self.call(self.a, "POST", "/connections/send", {
            **self.ab, "client_id": "legacy", "body": "普通消息"})
        receipt = self.call(self.b, "POST", "/messages/" + original["id"] + "/ack", {})
        self.processes.close()
        # Reconstruct the pre-notification schema and its persisted event snapshot.
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DROP INDEX task_notice_index")
            db.execute("ALTER TABLE messages DROP COLUMN task_id")
            db.execute("ALTER TABLE tasks DROP COLUMN notify")
            old = dict(task)
            del old["notify"]
            db.execute("UPDATE task_events SET snapshot=? WHERE task_id=?", (json.dumps(old), task["id"]))
        self.a.base = self.b.base = self.server(ORIGIN)
        self.assertEqual(self.create(), task)
        self.assertIs(self.call(self.b, "GET", "/tasks")["tasks"][0]["notify"], False)
        self.assertEqual(self.call(self.b, "GET", self.route(task, "/events"))["events"][0]["task"], task)
        self.write(self.b, task, status="rejected")
        self.assertEqual(self.call(self.a, "GET", "/inbox")["messages"], [])
        self.assertEqual(self.call(self.b, "GET", "/inbox")["messages"], [receipt])


if __name__ == "__main__":
    unittest.main()
