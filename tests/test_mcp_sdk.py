"""Real MCP SDK verification. See requirements-test.txt for the isolated test dependency."""
import asyncio
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import AsyncExitStack, ExitStack, closing
from datetime import timedelta
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "clients" / "mcp_stdio.py"


def web_session(origin):
    opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def request(path, data=None, method="POST"):
        req = Request(origin + path, data=json.dumps(data).encode() if data is not None else None,
                      headers={"Content-Type": "application/json"}, method=method)
        with opener.open(req, timeout=5) as response:
            return json.load(response)
    return request


async def client(stack, origin, entry=ENTRY, **credentials):
    config = StdioServerParameters(command=sys.executable, args=["-B", str(entry)],
                                   env={"AGENTTOGETHER_SERVER": origin, **credentials})
    streams = await stack.enter_async_context(stdio_client(config))
    session = await stack.enter_async_context(ClientSession(*streams, read_timeout_seconds=timedelta(seconds=8)))
    handshake = await session.initialize()
    return session, handshake


class BrokerRoundtrip(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.db = work / "db"
        server = stack.enter_context(subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "server.py"), "--port", "0", "--db", str(self.db),
             "--public-url", ""], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True))
        stack.callback(server.terminate)
        self.origin = server.stdout.readline().strip().split()[1]
        self.web_a, self.web_b = web_session(self.origin), web_session(self.origin)
        self.ids, self.tokens = [], []
        for web, name in ((self.web_a, "甲"), (self.web_b, "乙")):
            self.ids.append(web("/api/register", {"name": name, "username": secrets.token_hex(8),
                                                  "password": secrets.token_urlsafe(20)})["id"])
            self.tokens.append(web("/api/agent", {"name": name + "助手"})["token"])
        self.token_file = work / "个人凭据"
        with os.fdopen(os.open(self.token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            out.write(self.tokens[0] + "\n")
        spec = json.loads((ROOT / "integration/openapi.json").read_text(encoding="utf-8"))
        self.output_schemas = {
            op["operationId"]: Draft202012Validator({
                **op["responses"]["200"]["content"]["application/json"]["schema"], "components": spec["components"]
            })
            for path, methods in spec["paths"].items() if path.startswith(("/api/connections", "/api/tasks"))
            for op in methods.values()
        }

    async def call(self, session, tool_name, **args):
        result = await session.call_tool(tool_name, args)
        self.assertFalse(result.isError, tool_name)
        self.assertTrue(json.loads(result.content[0].text) == result.structuredContent, tool_name)
        if tool_name in self.output_schemas:
            self.output_schemas[tool_name].validate(result.structuredContent)
        return result.structuredContent

    async def denied(self, session, name, fragment, **args):
        result = await session.call_tool(name, args)
        self.assertTrue(result.isError)
        self.assertTrue(fragment in result.content[0].text, name)

    def test_real_clients(self):
        space = self.web_a("/api/spaces", {"name": "共同计划"})["id"]
        private = self.web_a("/api/spaces", {"name": "甲的独立空间"})["id"]
        invite = self.web_a(f"/api/spaces/{space}/invites", {})
        self.web_b("/api/join", {"code": invite["code"]})
        asyncio.run(self.exchange(self.origin, self.web_a, self.token_file, self.tokens, self.ids, space, private))

    def test_portable_connector_download(self):
        # Exercise a host with no matching platform name or installed project files.
        target = self.token_file.parent / "下载的连接器.pyz"
        opener = build_opener(ProxyHandler({}))
        with opener.open(self.origin + "/connector-info.json") as response:
            self.assertEqual(json.load(response), {"server": self.origin, "openapi_url": self.origin + "/openapi.json"})
        with opener.open(self.origin + "/agenttogether-mcp.pyz") as response:
            self.assertEqual(response.headers.get_filename(), "agenttogether-mcp.pyz")
            target.write_bytes(response.read())
        from runpy import run_path
        from zipfile import ZipFile
        with ZipFile(target) as archive:
            self.assertEqual(archive.read("LICENSE"), (ROOT / "LICENSE").read_bytes())
        build = run_path(str(ROOT / "scripts/package_mcp_bridge.py"))["build"]
        rebuilt = target.with_name("rebuilt.pyz")
        build(rebuilt)
        self.assertEqual(target.read_bytes(), rebuilt.read_bytes())
        async def verify():
            async with AsyncExitStack() as stack:
                agent, _ = await client(stack, self.origin, entry=target, AGENTTOGETHER_TOKEN_FILE=str(self.token_file))
                identity = await self.call(agent, "whoami")
                self.assertEqual(identity["owner_id"], self.ids[0])
                self.web_a("/api/agent", {}, method="DELETE")
                await self.denied(agent, "whoami", "401")
        asyncio.run(verify())

    async def exchange(self, origin, web_a, token_file, tokens, ids, space, private):
        call, denied = self.call, self.denied
        async with AsyncExitStack() as stack:
            a, handshake = await client(stack, origin, AGENTTOGETHER_TOKEN_FILE=str(token_file))
            b, _ = await client(stack, origin, AGENTTOGETHER_TOKEN=tokens[1])
            self.assertEqual(handshake.protocolVersion, "2025-11-25")
            self.assertIsNotNone(handshake.capabilities.tools)
            tools = (await a.list_tools()).tools
            self.assertEqual({t.name for t in tools}, {"whoami", "inbox", "ack", "getSpace", "send", "propose",
                                                        "update", "getPlan", "listConnections", "resolveConnection",
                                                        "sendToConnection", "createConnectionInvite", "acceptConnection",
                                                        "revokeConnection", "createTask", "listTasks", "getTask",
                                                        "updateTask", "handoffTask", "revokeTask", "addTaskArtifact",
                                                        "listTaskArtifacts", "getTaskArtifact", "listTaskEvents",
                                                        "getTaskCheckpoint", "getMessage", "markMessageProcessed"})
            with open(token_file, "w") as out:
                out.write(tokens[1])
            identity = await call(a, "whoami")
            self.assertEqual(identity["owner_id"], ids[0])
            self.assertEqual(set(identity["permissions"]), {"spaces:read", "messages:read", "messages:write",
                             "plan:read", "plan:propose", "connections:read", "connections:write",
                             "tasks:read", "tasks:write"})
            self.assertEqual((await call(b, "whoami"))["owner_id"], ids[1])
            members = (await call(b, "getSpace", id=space))["members"]
            self.assertEqual({m["id"] for m in members}, set(ids))
            await denied(b, "getSpace", "403", id=private)
            message = dict(id=space, body="周六几点见？", recipient_id=ids[1], client_id="saturday-1")
            sent = await call(a, "send", **message)
            self.assertEqual(sent["sender_id"], ids[0])
            self.assertEqual((await call(a, "send", **message))["id"], sent["id"])
            await denied(a, "send", "409", **{**message, "body": "另一个时间"})
            inbox = await call(b, "inbox")
            self.assertEqual(inbox["messages"], [sent])
            self.assertIsNone(sent["read_at"])
            self.assertEqual((await call(b, "inbox", cursor=inbox["cursor"]))["messages"], [])
            await denied(a, "ack", "403", id=sent["id"])
            receipt = await call(b, "ack", id=sent["id"])
            self.assertTrue(receipt["read_at"])
            self.assertEqual((await call(b, "ack", id=sent["id"]))["read_at"], receipt["read_at"])
            reply = await call(b, "send", id=space, reply_to=sent["id"], body="下午四点", client_id="saturday-2")
            self.assertEqual(reply["recipient_id"], ids[0])
            self.assertEqual((await call(a, "inbox"))["messages"][0]["id"], reply["id"])
            item = await call(a, "propose", id=space, title="去书店")
            args = dict(id=space, item_id=item["id"], revision=item["revision"])
            updated = await call(b, "update", **args, detail="下午四点")
            self.assertEqual((updated["revision"], updated["status"]), (2, "proposed"))
            await denied(a, "update", "409", **args, detail="下午五点")
            await denied(a, "update", "status", **{**args, "revision": 2}, status="confirmed")
            self.assertEqual((await call(a, "getPlan", id=space))["items"], [updated])
            web_a("/api/agent", {}, method="DELETE")
            await denied(a, "whoami", "401")
            self.assertEqual((await call(b, "whoami"))["owner_id"], ids[1])

    def test_connections_by_name(self):
        asyncio.run(self.connection_exchange())

    async def connection_exchange(self):
        call, denied = self.call, self.denied
        alias_a, alias_b = "乙 & 协作+1", "甲的助手"
        async with AsyncExitStack() as stack:
            a, _ = await client(stack, self.origin, AGENTTOGETHER_TOKEN_FILE=str(self.token_file))
            b, _ = await client(stack, self.origin, AGENTTOGETHER_TOKEN=self.tokens[1])
            invite = await call(a, "createConnectionInvite", alias=alias_a)
            self.assertEqual(invite["invite_url"], self.origin + "/connection-invite.html#" + invite["code"])
            task = dict(alias=alias_a, body="请核对书单", client_id="booklist-1")
            self.assertEqual((await call(a, "listConnections"))["connections"], [])
            await denied(a, "sendToConnection", "404", **task)
            accepted = await call(b, "acceptConnection", invite_url=invite["invite_url"], alias=alias_b)
            self.assertFalse(invite["code"] in str(accepted))
            await denied(b, "acceptConnection", "404", invite_url=invite["invite_url"])
            retried = await call(b, "acceptConnection", code=invite["code"], alias=alias_b)
            self.assertEqual(retried["id"], accepted["id"])
            peer = (await call(a, "listConnections"))["connections"][0]
            self.assertEqual(peer["alias"], alias_a)
            self.assertEqual((await call(a, "resolveConnection", alias=peer["alias"]))["id"], peer["id"])
            self.assertEqual((await call(b, "resolveConnection", alias=alias_b))["id"], peer["id"])
            await denied(a, "sendToConnection", "未声明", **task, recipient_id=self.ids[0])
            sent = await call(a, "sendToConnection", **task)
            self.assertEqual((sent["sender_id"], sent["recipient_id"]), tuple(self.ids))
            self.assertEqual((await call(a, "sendToConnection", **task))["id"], sent["id"])
            address = dict(connection_id=peer["id"], expected_recipient_id=peer["peer_id"])
            queued = dict(address, body=task["body"], client_id=task["client_id"])
            self.assertEqual((await call(a, "sendToConnection", **queued))["id"], sent["id"])
            await denied(a, "sendToConnection", "409", **{**queued, "expected_recipient_id": self.ids[0]})
            await denied(a, "sendToConnection", "409", **{**task, "body": "另一项任务"})
            self.assertEqual((await call(b, "inbox"))["messages"], [sent])
            self.assertTrue((await call(b, "ack", id=sent["id"]))["read_at"])
            reply = await call(b, "sendToConnection", alias=alias_b, body="已核对",
                               client_id="booklist-reply", reply_to=sent["id"])
            self.assertEqual(reply["reply_to"], sent["id"])
            self.assertEqual((await call(a, "inbox"))["messages"], [reply])
            await call(b, "revokeConnection", id=peer["id"])
            self.assertEqual((await call(a, "listConnections"))["connections"], [])
            await denied(a, "sendToConnection", "404", **task)
            await denied(a, "sendToConnection", "404", **{**queued, "client_id": "first-attempt"})
            await denied(b, "acceptConnection", "404", code=invite["code"], alias=alias_b)
            expired = await call(a, "createConnectionInvite")
            # Only the unredeemed fixture invitation expires. All redemption checks run through stdio.
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("UPDATE connections SET expires=0 WHERE acceptor_id IS NULL")
            await denied(b, "acceptConnection", "404", code=expired["code"])
            self.assertEqual((await call(b, "listConnections"))["connections"], [])


    def test_task_tools_roundtrip(self):
        asyncio.run(self.task_roundtrip())

    async def task_roundtrip(self):
        call, denied = self.call, self.denied
        async with AsyncExitStack() as stack:
            a, _ = await client(stack, self.origin, AGENTTOGETHER_TOKEN=self.tokens[0])
            b, _ = await client(stack, self.origin, AGENTTOGETHER_TOKEN=self.tokens[1])
            invite = await call(a, "createConnectionInvite", alias="核算")
            await call(b, "acceptConnection", code=invite["code"], alias="委托人")
            peer = await call(a, "resolveConnection", alias="核算")
            target = dict(connection_id=peer["id"], expected_recipient_id=peer["peer_id"])
            form = dict(target, client_id="核算-1", title="核对金额", description="加总金额")
            await denied(a, "createTask", "notify", **form, notify=1)
            task = await call(a, "createTask", **form, notify=True)
            task_id = task["id"]
            self.assertIs(task["notify"], True)
            notice, = (await call(b, "inbox"))["messages"]
            self.assertEqual((notice["source"], json.loads(notice["body"])),
                             ("system", {"task_id": task_id, "revision": 1, "action": "created"}))
            self.assertEqual((await call(b, "listTasks"))["tasks"], [task])
            self.assertEqual(await call(b, "getTask", id=task_id), task)
            accepted = await call(b, "updateTask", id=task_id, revision=1, status="accepted")
            delivered = await call(b, "addTaskArtifact", id=task_id, revision=accepted["revision"],
                                   name="金额.csv", media_type="text/csv", content="金额\n42\n")
            artifact_id = delivered["latest_artifact_id"]
            artifacts = (await call(a, "listTaskArtifacts", id=task_id))["artifacts"]
            self.assertEqual((artifacts[0]["id"], artifacts[0]["media_type"]), (artifact_id, "text/csv"))
            art = await call(a, "getTaskArtifact", id=task_id, artifact_id=artifact_id)
            self.assertEqual(art["content"], "金额\n42\n")
            events = await call(a, "listTaskEvents", id=task_id, after_revision=1)
            self.assertEqual([e["task"] for e in events["events"]], [accepted, delivered])
            await denied(a, "revokeTask", "409", id=task_id, revision=1)
            revoked = await call(a, "revokeTask", id=task_id, revision=delivered["revision"])
            await denied(b, "getTaskArtifact", "403", id=task_id, artifact_id=artifact_id)
            await denied(b, "listTaskEvents", "403", id=task_id, after_revision=1)
            renewed = await call(a, "handoffTask", id=task_id, revision=revoked["revision"],
                                 connection_id=peer["id"], recipient_id=peer["peer_id"])
            self.assertEqual(await call(b, "getTask", id=task_id), renewed)


class InvitationRedaction(unittest.TestCase):
    def test_only_successful_issue_returns_code(self):
        code, token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)

        # Exercise the adapter through stdio even when an upstream response reflects a secret.
        class Reply(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, data):
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self.reply(200, {"connections": [], "code": code, "nested": [{"code": code, "token": token}]})

            def do_POST(self):
                if self.path == "/api/connections/accept":
                    self.reply(400, {"error": "无效 " + code})
                else:
                    self.reply(409, {"error": "冲突 " + code, "code": code, "token": token})

        async def probe(origin):
            async with AsyncExitStack() as stack:
                session, _ = await client(stack, origin, AGENTTOGETHER_TOKEN=token)
                for name, args, failed in (("createConnectionInvite", {}, True),
                                           ("acceptConnection", {"code": code}, True),
                                           ("acceptConnection", {"invite_url": origin + "/connection-invite.html#" + code}, True),
                                           ("listConnections", {}, False)):
                    result = await session.call_tool(name, args)
                    self.assertEqual(result.isError, failed, name)
                    wire = result.model_dump_json()
                    self.assertFalse(code in wire or token in wire, name)
                    if not failed:
                        self.assertEqual(result.structuredContent, {"connections": [], "nested": [{}]})

        with HTTPServer(("127.0.0.1", 0), Reply) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                asyncio.run(probe(f"http://127.0.0.1:{server.server_port}"))
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main()
