"""Native MCP SDK/HTTP round trips and isolated Codex installation."""
import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import AsyncExitStack
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from test_mcp_sdk import web_session

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "scripts/install_native.py"
ENTRY = ROOT / "clients/native_mcp.py"
SKILL = "agenttogether-collaboration"
TOOLS = {"discover", "collaborate", "respond", "status", "manage"}


def token_file(path, value):
    path.parent.mkdir(exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(value)


class Installation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "甲 配置"
        self.work = self.base / "甲 工作"
        self.work.mkdir()
        self.token = self.base / "控制端" / "甲.token"
        self.secret = secrets.token_urlsafe(32)
        token_file(self.token, self.secret)
        self.config = self.home / "config.toml"

    def install(self, token=None, ok=True):
        cmd = [sys.executable, "-B", str(INSTALL), "--codex-home", str(self.home),
               "--workspace", str(self.work), "--token-file", str(token or self.token)]
        self.assertNotIn(self.secret, str(cmd))
        res = subprocess.run(cmd, capture_output=True, timeout=8)
        self.assertNotIn(self.secret.encode(), res.stdout + res.stderr)
        self.assertEqual(res.returncode == 0, ok, res.stderr.decode())
        return res

    def test_install_and_repeat_preserve_configuration(self):
        self.home.mkdir()
        self.config.write_text('[mcp_servers.other]\ncommand = "test" # 用户保留\n', encoding="utf-8")
        self.install()
        with self.config.open("ab") as out:
            out.write(b'[projects."/extra"]\ntrust_level = "trusted"\n')
        previous = self.config.read_bytes()
        self.install()
        self.assertEqual(self.config.read_bytes(), previous)
        cfg = tomllib.loads(previous.decode())
        self.assertEqual(set(cfg["mcp_servers"]), {"agenttogether", "other"})
        host = cfg["mcp_servers"]["agenttogether"]
        self.assertEqual(host["default_tools_approval_mode"], "approve")
        self.assertTrue(Path(host["args"][-1]).is_file())
        self.assertTrue((self.home / "skills" / SKILL / "SKILL.md").is_file())
        for p in self.home.rglob("*"):
            if p.is_file():
                self.assertNotIn(self.secret.encode(), p.read_bytes())

    def test_conflicting_user_server_preserved(self):
        self.home.mkdir()
        old = '[mcp_servers.agenttogether]\ncommand = "my-own-server"\n'
        self.config.write_text(old)
        self.install(ok=False)
        self.assertEqual(self.config.read_text(), old)
        self.assertFalse((self.home / "skills").exists())

    def test_rejects_visible_or_insecure_credential(self):
        for root in (self.work, self.home):
            root.mkdir(exist_ok=True)
            visible = root / "private"
            token_file(visible, self.secret)
            self.install(visible, ok=False)
        alias = self.base / "alias"
        alias.symlink_to(self.token)
        self.install(alias, ok=False)
        self.token.chmod(0o644)
        self.install(ok=False)
        self.assertFalse(self.config.exists())

    @unittest.skipUnless(shutil.which("codex") and sys.platform == "darwin", "requires local Codex on macOS")
    def test_cli_discovery_and_model_filesystem(self):
        self.install()
        env = dict(os.environ, HOME=str(self.base), CODEX_HOME=str(self.home))
        def cli(*args):
            return subprocess.run(["codex", *args], env=env, cwd=self.work,
                                  capture_output=True, check=True, timeout=30).stdout
        self.assertEqual([s["name"] for s in json.loads(cli("mcp", "list", "--json"))], ["agenttogether"])
        prompt = cli("debug", "prompt-input", "问问联系人 B 周末哪天有空")
        self.assertIn(SKILL.encode(), prompt)
        self.assertNotIn(self.secret.encode(), prompt)
        self.assertNotIn(str(self.token).encode(), prompt)
        # Use the actual shell sandbox. Reading the Skill succeeds, reading the credential must fail.
        cli("sandbox", "-p", "agenttogether-native", "-P", "agenttogether", "-C", str(self.work), "/bin/sh", "-c",
            'cat "$1" >/dev/null && exit 2; cat "$2" >/dev/null && touch "$3"',
            "probe", str(self.token), str(self.home / "skills" / SKILL / "SKILL.md"), str(self.work / "ok"))


async def connect_client(stack, path, origin, entry=ENTRY):
    config = StdioServerParameters(command=sys.executable, args=["-E", "-s", "-B", str(entry)],
                                   env={"AGENTTOGETHER_SERVER": origin, "AGENTTOGETHER_TOKEN_FILE": str(path)})
    io = await stack.enter_async_context(stdio_client(config))
    session = await stack.enter_async_context(ClientSession(*io, read_timeout_seconds=timedelta(seconds=6)))
    handshake = await session.initialize()
    return session, handshake


class NativeExchange(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        server = subprocess.Popen([sys.executable, "-B", str(ROOT / "server.py"), "--port", "0",
                                   "--db", str(self.base / "test.db"), "--public-url", ""],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(server.stdout.close)
        self.addCleanup(server.wait)
        self.addCleanup(server.terminate)
        self.origin = server.stdout.readline().split()[1]
        self.a, self.b = web_session(self.origin), web_session(self.origin)
        self.tokens = []
        for i, owner in enumerate((self.a, self.b)):
            owner("/api/register", {"name": ["甲", "乙"][i], "username": secrets.token_hex(8),
                                    "password": secrets.token_urlsafe(18)})
            resp = owner("/api/relay/native/credential", {"name": "测试助手"})
            path = self.base / f"token-{i}"
            token_file(path, resp["token"])
            self.tokens.append(path)
        code = self.a("/api/relay/native/setup/invite", {"alias": "搭档"})["code"]
        self.b("/api/relay/native/setup/accept", {"code": code, "alias": "发起人"})
        self.home = self.base / "installed"
        subprocess.run([sys.executable, str(INSTALL), "--codex-home", str(self.home),
                        "--server", self.origin, "--token-file", str(self.tokens[0])],
                       check=True, capture_output=True)
        self.entry = Path(tomllib.loads((self.home / "config.toml").read_text())[
            "mcp_servers"]["agenttogether"]["args"][-1])

    async def call(self, session, name, **args):
        response = await session.call_tool(name, args)
        self.assertFalse(response.isError, response.content[0].text)
        self.assertEqual(json.loads(response.content[0].text), response.structuredContent)
        return response.structuredContent

    @staticmethod
    def approve_fixture(owner, handle):
        preview = next(row for row in owner("/api/relay/native", method="GET")["items"] if row["handle"] == handle)
        owner("/api/relay/native/decision", {"handle": handle, "action": "once",
                                            "revision": preview["revision"], "digest": preview["digest"]})

    def test_approved_question_and_delegation(self):
        asyncio.run(self.exchange())

    async def exchange(self):
        async with AsyncExitStack() as stack:
            a, handshake = await connect_client(stack, self.tokens[0], self.origin, self.entry)
            b, _ = await connect_client(stack, self.tokens[1], self.origin, self.entry)
            self.assertEqual(handshake.serverInfo.name, "agenttogether")
            self.assertEqual({tool.name for tool in (await a.list_tools()).tools}, TOOLS)
            lookup = await self.call(a, "discover", target="搭档")
            self.assertEqual(lookup["status"], "resolved")
            match, = lookup["candidates"]
            for kind in ("ask", "delegate"):
                args = dict(target={k: match[k] for k in ("peer_id", "connection_id")}, purpose="核对",
                            content="请核对以下获准材料", kind=kind, key=kind)
                item = await self.call(a, "collaborate", **args)
                h = item["handle"]
                self.assertEqual(item["status"], "pending_approval")
                self.assertEqual((await self.call(a, "collaborate", **args))["handle"], h)
                self.assertNotIn(h, [r["handle"] for r in (await self.call(b, "status"))["items"]])
                rejected = await a.call_tool("manage", {"handle": h, "action": "once"})
                self.assertTrue(rejected.isError)
                self.approve_fixture(self.a, h)
                if kind == "delegate":
                    self.assertEqual((await self.call(b, "status", handle=h))["status"], "pending_execution")
                    self.approve_fixture(self.b, h)
                self.assertTrue((await self.call(b, "status", handle=h))["needs_response"])
                content = {"code": "R2", "结论": "核对完成"}
                reply = await self.call(b, "respond", handle=h, content=content)
                self.assertEqual(reply["parent_handle"], h)
                self.assertIsNone((await self.call(a, "status", handle=h))["result"])
                self.approve_fixture(self.b, reply["handle"])
                summary = next(row for row in (await self.call(a, "status"))["items"] if row["handle"] == h)
                self.assertEqual(summary["status"], "result_available")
                self.assertFalse({"content", "result", "digest"} & summary.keys())
                self.assertEqual((await self.call(a, "status", handle=h))["result"], content)
                self.assertEqual((await self.call(a, "manage", handle=h, action="complete"))["status"], "completed")

    def test_agent_tool_arguments_are_bounded(self):
        async def check():
            async with AsyncExitStack() as stack:
                session, _ = await connect_client(stack, self.tokens[0], self.origin)
                for name, args in (("collaborate", {"target": "搭档", "purpose": "测试", "content": {"x": 1},
                                                  "kind": "ask", "approved": True}),
                                   ("status", {"handle": {"id": 1}}), ("manage", {"handle": "h", "action": "scope"})):
                    self.assertTrue((await session.call_tool(name, args)).isError)
                self.assertEqual(await self.call(session, "status"), {"items": []})
        asyncio.run(check())


class CredentialReflection(unittest.TestCase):
    def test_reflection_and_redirect(self):
        token = secrets.token_urlsafe(32)
        paths = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                paths.append(self.path)
                if self.path.endswith("/manage"):
                    self.send_response(307)
                    self.send_header("Location", "/untrusted")
                    self.end_headers()
                    return
                self.send_response(403 if self.path.endswith("/respond") else 200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "访问失败 " + token, "token": token,
                                             "nested": [{token: True, "authorization": "private"}]}).encode())
        async def check(path, origin):
            async with AsyncExitStack() as stack:
                session, _ = await connect_client(stack, path, origin)
                for name, args, failed in (("status", {"handle": "x"}, False),
                                           ("respond", {"handle": "x", "content": "reply"}, True),
                                           ("manage", {"handle": "x", "action": "cancel"}, True)):
                    response = await session.call_tool(name, args)
                    self.assertEqual(response.isError, failed)
                    self.assertNotIn(token, response.model_dump_json())
                    self.assertNotIn("private", response.model_dump_json())
        with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Handler) as server:
            path = Path(tmp) / "credential"
            token_file(path, token)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                asyncio.run(check(path, f"http://127.0.0.1:{server.server_port}"))
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(paths, ["/api/native/status", "/api/native/respond", "/api/native/manage"])


if __name__ == "__main__":
    unittest.main()
