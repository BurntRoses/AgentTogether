"""End-to-end checkpoint reads against a disposable broker and its stdio adapter."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

from connector_scope import ORIGIN, start
from http_acceptance import Transport

ROOT = Path(__file__).resolve().parents[1]


class CheckpointTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.database = Path(work.name) / "checkpoint.sqlite"
        self.processes = ExitStack()
        self.addCleanup(self.processes.close)
        self.restart()
        self.owner = self.account("委托方")
        self.worker = self.account("原执行者")
        self.address = self.connect(self.worker, "执行者")

    def restart(self):
        # Stop all old processes before reopening the same file with fresh ones.
        self.processes.close()
        self.local = f"http://127.0.0.1:{start(self.processes, self.database, '--public-url', '')}"
        self.connector = f"http://127.0.0.1:{start(self.processes, self.database, '--public-url', ORIGIN)}"

    def call(self, token, method, path, data=None, expected=200):
        status, result = Transport(self.connector, token).request(method, "/api" + path, data, False)
        self.assertEqual(status, expected, (method, path, result.get("error")))
        if expected >= 400:
            self.assertEqual(set(result), {"error"})
        return result

    def account(self, name):
        web = Transport(self.local)
        form = {"username": secrets.token_hex(8), "password": secrets.token_hex(16), "name": name}
        status, _ = web.request("POST", "/api/register", form, False)
        self.assertEqual(status, 200)
        status, agent = web.request("POST", "/api/agent", {"name": name}, False)
        self.assertEqual(status, 200)
        return agent["token"]

    def connect(self, token, alias):
        invite = self.call(self.owner, "POST", "/connections/invites", {"alias": alias})
        peer = self.call(token, "POST", "/connections/accept", {"code": invite["code"]})
        return {"connection_id": peer["id"], "expected_recipient_id": self.call(token, "GET", "/whoami")["owner_id"]}

    def create(self, key="主任务"):
        return self.call(self.owner, "POST", "/tasks", {**self.address, "client_id": key,
                         "title": key, "description": "核对三行观测", "acceptance_criteria": "逐行汇总"})

    def checkpoint(self, who, task):
        return self.call(who, "GET", f"/tasks/{task['id']}/checkpoint")

    def write(self, who, task, suffix="", expected=200, **data):
        return self.call(who, "POST" if suffix else "PATCH", f"/tasks/{task['id']}{suffix}",
                         {"revision": task["revision"], **data}, expected)

    def test_restart_handoff_and_revisioned_delivery(self):
        task = self.create()
        fresh = self.checkpoint(self.worker, task)
        self.assertEqual(fresh, {"task": task, "revision": 1, "next_action": "accept_or_reject",
                                 "latest_handoff": None, "latest_note": None, "artifacts": []})
        accepted = self.write(self.worker, task, status="accepted", note="先整理前两行")
        draft = self.write(self.worker, accepted, "/artifacts", name="前两行.csv", content="1,2\n3,4\n")
        successor = self.account("接手者")
        dest = self.connect(successor, "复核员")
        moved = self.write(self.owner, draft, "/handoff", **dest, note="补第三行再汇总")
        handoff = {"revision": moved["revision"], "kind": "handed_off", "note": "补第三行再汇总"}
        saved = self.checkpoint(successor, moved)
        self.restart()
        self.assertEqual(self.checkpoint(successor, task), saved)
        self.assertEqual(self.checkpoint(self.owner, task), saved)
        self.assertEqual((saved["task"], saved["revision"], saved["latest_note"], saved["latest_handoff"]),
                         (moved, moved["revision"], handoff, handoff))
        meta, = saved["artifacts"]
        self.assertNotIn("content", meta)
        path = f"/tasks/{task['id']}"
        artifact = self.call(successor, "GET", path + "/artifacts/" + meta["id"])
        self.assertEqual(artifact.pop("content"), "1,2\n3,4\n")
        self.assertEqual(artifact, meta)
        self.call(self.worker, "GET", path + "/checkpoint", expected=403)
        self.call(self.worker, "GET", path + "/events", expected=403)
        self.call(self.worker, "GET", path + "/artifacts/" + meta["id"], expected=403)
        events = self.call(successor, "GET", path + "/events")["events"]
        self.assertEqual(events[1]["note"], "先整理前两行")
        self.write(self.worker, moved, "/artifacts", name="迟到", content="旧", expected=403)
        ongoing = self.write(successor, saved["task"], status="accepted", note="已接手")
        self.write(successor, saved["task"], "/artifacts", name="过期", content="旧", expected=409)
        midway = self.checkpoint(successor, task)
        self.assertEqual(midway["next_action"], "work_on_delivery")
        self.assertEqual(midway["latest_handoff"], handoff)
        self.assertEqual(midway["latest_note"], {"revision": ongoing["revision"], "kind": "accepted", "note": "已接手"})
        delivered = self.write(successor, ongoing, "/artifacts", name="完整结果", content="合计完成")
        submitted = self.write(successor, delivered, status="submitted", note="请验收")
        self.assertEqual(self.checkpoint(self.owner, task)["next_action"], "review_delivery")
        finished = self.write(self.owner, submitted, status="completed")
        final = self.checkpoint(successor, task)
        self.assertEqual((final["revision"], final["task"], final["next_action"]), (finished["revision"], finished, None))
        self.assertEqual([v["id"] for v in final["artifacts"]], [meta["id"], delivered["latest_artifact_id"]])

    def test_revocation_is_scoped_and_history_follows_current_grant(self):
        main = self.create()
        other = self.create("独立任务")
        stranger = self.account("未授权者")
        path = f"/tasks/{main['id']}"
        self.call(None, "GET", path + "/checkpoint", expected=401)
        self.call(stranger, "GET", path + "/checkpoint", expected=403)
        declined = self.write(self.worker, main, status="rejected", note="需说明单位")
        self.assertEqual(self.checkpoint(self.owner, main)["next_action"], "review_rejection")
        revoked = self.write(self.owner, declined, "/revoke", note="撤回本单")
        self.restart()
        self.call(self.worker, "GET", path + "/checkpoint", expected=403)
        self.call(self.worker, "GET", path + "/events", expected=403)
        owner_view = self.checkpoint(self.owner, main)
        self.assertEqual((owner_view["task"], owner_view["next_action"]), (revoked, None))
        self.assertEqual(self.checkpoint(self.worker, other)["latest_note"], None)
        self.write(self.worker, other, status="accepted")
        regranted = self.write(self.owner, revoked, "/handoff", **self.address)
        returned = self.checkpoint(self.worker, main)
        self.assertEqual(returned["latest_handoff"], {"revision": regranted["revision"], "kind": "handed_off", "note": ""})
        self.assertEqual(returned["latest_note"]["revision"], revoked["revision"])
        self.call(self.owner, "DELETE", "/connections/" + self.address["connection_id"])
        self.call(self.worker, "GET", path + "/checkpoint", expected=403)
        self.connect(self.worker, "执行者")
        self.call(self.worker, "GET", path + "/checkpoint", expected=403)
        self.assertEqual(self.checkpoint(self.owner, main)["task"], regranted)

    def mcp(self, token, task_id):
        messages = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "getTaskCheckpoint", "arguments": {"id": task_id}}},
        ]
        env = dict(os.environ, AGENTTOGETHER_SERVER=self.connector, AGENTTOGETHER_TOKEN=token)
        env.pop("AGENTTOGETHER_TOKEN_FILE", None)
        run = subprocess.run([sys.executable, "-B", str(ROOT / "clients/mcp_stdio.py")],
                             input="".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages),
                             capture_output=True, text=True, env=env, timeout=10, check=True)
        replies = {r["id"]: r["result"] for r in map(json.loads, run.stdout.splitlines())}
        tool = next(tool for tool in replies[2]["tools"] if tool["name"] == "getTaskCheckpoint")
        return tool, replies[3]

    def test_stdio_schema_result_and_revocation(self):
        task = self.create()
        tool, result = self.mcp(self.worker, task["id"])
        self.assertEqual(tool["inputSchema"]["required"], ["id"])
        self.assertEqual(tool["inputSchema"]["properties"]["id"]["format"], "uuid")
        self.assertNotIn("$ref", json.dumps(tool["outputSchema"]))
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"], self.checkpoint(self.worker, task))
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        self.assertEqual(set(tool["outputSchema"]["required"]), set(result["structuredContent"]))
        self.write(self.owner, task, "/revoke")
        _, error = self.mcp(self.worker, task["id"])
        self.assertTrue(error["isError"])
        self.assertIn("403", error["content"][0]["text"])
        self.assertNotIn("structuredContent", error)


if __name__ == "__main__":
    unittest.main()
