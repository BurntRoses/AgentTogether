"""First use with a real Codex CLI. Only a new synthetic owner's confirmation is simulated."""
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from http_acceptance import Transport


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "agenttogether-collaboration@agenttogether-private"
LOCAL_URL = r"http://127\.0\.0\.1:\d+"


class Terminal:
    def __init__(self, args, root, env):
        self.log = tempfile.NamedTemporaryFile(dir=root, delete=False)
        self.proc = subprocess.Popen(
            [sys.executable, *args], cwd=root, env=env, stdin=subprocess.PIPE,
            stdout=self.log, stderr=subprocess.STDOUT, start_new_session=os.name == "posix",
        )

    def expect(self, pattern, timeout=45):
        deadline = time.monotonic() + timeout
        while True:
            # Open a separate reader so inspecting output never moves the child's write position.
            output = Path(self.log.name).read_bytes()
            match = re.search(pattern, output.decode("utf-8", errors="replace"))
            if match:
                return match
            if self.proc.poll() is not None or time.monotonic() >= deadline:
                raise AssertionError(f"未看到 {pattern!r}，进程退出码 {self.proc.poll()}")
            time.sleep(0.05)

    def stop(self):
        if self.log.closed:
            return
        try:
            if os.name == "posix":
                try:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            elif self.proc.poll() is None:
                self.proc.terminate()
            self.proc.wait(timeout=10)
        finally:
            self.proc.stdin.close()
            self.log.close()


@unittest.skipUnless(shutil.which("codex"), "requires the Codex CLI with plugin support")
class FirstUse(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory(prefix="agenttogether-first-use-")
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()
        home, self.config, self.data = (self.root / name for name in ("home", "codex", "data"))
        for folder in (home, self.config, self.data):
            folder.mkdir(mode=0o700)
        self.env = {key: os.environ[key] for key in (
            "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG",
        ) if key in os.environ}
        self.env.update(HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(self.config),
                        APPDATA=str(home / "Roaming"), LOCALAPPDATA=str(home / "Local"),
                        TMPDIR=str(self.root), TMP=str(self.root), TEMP=str(self.root),
                        PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.account = "synthetic_" + secrets.token_hex(8)

    def launch(self, team=None):
        target = ["--team", team] if team else ["--data-dir", str(self.data)]
        terminal = Terminal([str(ROOT / "start.py"), "--no-browser", *target],
                            self.root, self.env)
        self.addCleanup(terminal.stop)
        return terminal

    def api(self, owner, path, data=None, expected=200):
        status, result = owner.request("GET" if data is None else "POST", "/api/" + path, data, False)
        self.assertEqual(status, expected, path)
        return result

    def plugin(self):
        proc = subprocess.run(["codex", "plugin", "list", "--json"], cwd=self.root, env=self.env,
                              capture_output=True, check=True, timeout=45, stdin=subprocess.DEVNULL)
        return [p for p in json.loads(proc.stdout)["installed"] if p["pluginId"] == PLUGIN]

    def confirm_as_synthetic_owner(self, terminal, base):
        owner = Transport(base)
        owner.headers["Origin"] = base
        registered = self.api(owner, "register", dict(name="合成验收账号", username=self.account,
                                                       password=secrets.token_urlsafe(24)))
        self.assertEqual(registered["username"], self.account)
        terminal.proc.stdin.write((self.account + "\n").encode())
        terminal.proc.stdin.flush()
        page = terminal.expect(re.escape(base) + r"/plugin-connect\.html#([a-f0-9]{32})")
        pairing = page[1]
        check = terminal.expect(r"确认码[^\n0-9]*([0-9]{8})")[1]
        with owner.opener.open(page[0], timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), "text/html")
        details = self.api(owner, "plugin-connect/review", {"pairing": pairing})
        self.assertEqual(details["account"], self.account)
        self.assertEqual(details["server"], base)
        self.assertFalse(self.plugin())
        self.assertFalse(self.api(owner, "product/agents")["agents"])
        # Simulated owner action using only this run's registration cookie and terminal code.
        result = self.api(owner, "plugin-connect/approve", dict(pairing=pairing, check=check))
        self.assertTrue(result["approved"])
        terminal.expect("已连接")
        return owner, pairing

    def verify_installation(self, owner, pairing):
        plugin, = self.plugin()
        self.assertTrue(plugin["enabled"])
        self.assertTrue(Path(plugin["source"]["path"]).resolve().is_relative_to(self.root))
        actor, = self.api(owner, "product/agents")["agents"]
        installation, = actor["installations"]
        self.assertTrue(actor["active"])
        self.assertEqual(installation["installation_id"], pairing)
        self.assertIsNone(installation["revoked_at"])
        self.assertTrue(installation["first_success_at"])
        identity = (actor["id"], installation["device_id"], plugin["version"], installation["first_success_at"])
        return identity, installation["last_seen"]

    def test_local_registration_install_and_reconnect(self):
        first = self.launch()
        base = first.expect("(" + LOCAL_URL + r")/#/register")[1]
        self.assertEqual(base, "http://127.0.0.1:" + (self.data / "port").read_text().strip())
        owner, pairing = self.confirm_as_synthetic_owner(first, base)
        original, last_seen = self.verify_installation(owner, pairing)
        self.assertIsNone(first.proc.poll())
        duplicate = self.launch()
        duplicate.expect("工作区正在使用")
        self.assertNotEqual(duplicate.proc.wait(timeout=10), 0)
        self.assertIsNone(first.proc.poll())
        self.assertEqual(self.api(owner, "me")["username"], self.account)
        # Stop just the launcher as the user would. It must release the service and saved port itself.
        first.proc.terminate()
        first.proc.wait(timeout=10)

        restarted = self.launch()
        restarted.expect("已连接")
        reconnected, refreshed = self.verify_installation(owner, pairing)
        self.assertEqual(reconnected, original)
        self.assertGreater(refreshed, last_seen)
        self.assertIsNone(restarted.proc.poll())

    def test_existing_team_service(self):
        broker = Terminal([str(ROOT / "server.py"), "--port", "0", "--db", str(self.root / "team.sqlite3")],
                          self.root, self.env)
        self.addCleanup(broker.stop)
        base = broker.expect(LOCAL_URL)[0]
        terminal = self.launch(team=base)
        terminal.expect(re.escape(base) + r"/#/register")
        owner, pairing = self.confirm_as_synthetic_owner(terminal, base)
        self.verify_installation(owner, pairing)
        self.assertEqual(terminal.proc.wait(timeout=10), 0)
        self.assertIsNone(broker.proc.poll())
