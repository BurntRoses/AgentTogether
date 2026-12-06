"""Exercise the opt-in connector-only entry point against synthetic users on loopback."""
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://pilot.invalid"


def start(stack, database, *options):
    process = subprocess.Popen(
        [sys.executable, "server.py", "--port", "0", "--db", str(database), *options],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    stack.callback(process.stdout.close)
    stack.callback(process.wait)
    stack.callback(process.terminate)
    return int(process.stdout.readline().strip().rsplit(":", 1)[1])


def probe():
    checks = []

    def request(label, expected, port, method, path, headers=None, payload=None):
        with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
            conn.request(method, path, json.dumps(payload) if payload is not None else None,
                         {"Content-Type": "application/json", **(headers or {})})
            response = conn.getresponse()
            raw = response.read()
            checks.append({"check": label, "http": response.status, "expected": expected, "pass": response.status == expected})
            assert response.status == expected, checks[-1]
            value = json.loads(raw) if response.getheader("Content-Type").startswith("application/json") else raw
            return dict(response.getheaders()), value

    with tempfile.TemporaryDirectory() as work, ExitStack() as stack:
        database = Path(work) / "pilot.sqlite"
        local = start(stack, database)
        pilot = start(stack, database, "--public-url", ORIGIN)
        host = {"Host": "pilot.invalid"}
        headers, user = request("本地试验账号", 200, local, "POST", "/api/register",
                                payload={"username": "qa-pilot", "name": "试验", "password": secrets.token_hex(16)})
        cookie = {"Cookie": headers["Set-Cookie"].split(";")[0]}
        _, agent = request("本地授权助手", 200, local, "POST", "/api/agent", cookie, {"name": "试验助手"})
        bearer = {"Authorization": "Bearer " + agent["token"], **host}
        _, schema = request("说明声明指定 HTTPS 地址", 200, pilot, "GET", "/openapi.json", host)
        assert schema["servers"] == [{"url": ORIGIN}]
        request("读取 robots 规则", 200, pilot, "GET", "/robots.txt", host)
        request("拒绝未知主机名", 403, pilot, "GET", "/openapi.json", {"Host": "wrong.invalid"})
        request("Connector 入口关闭网页注册", 404, pilot, "POST", "/api/register", host, {})
        request("Connector 入口关闭凭据管理", 404, pilot, "POST", "/api/agent", bearer, {})
        request("仅有网页会话时拒绝访问", 401, pilot, "GET", "/api/whoami", {**cookie, **host})
        _, identity = request("两个进程读到同一身份", 200, pilot, "GET", "/api/whoami", bearer)
        assert (identity["owner_id"], identity["agent_id"]) == (user["id"], agent["id"])
        request("本地撤销助手", 200, local, "DELETE", "/api/agent", cookie, {})
        request("另一个进程立即拒绝旧凭据", 401, pilot, "GET", "/api/whoami", bearer)
    return checks


if __name__ == "__main__":
    result = {"run": datetime.now(timezone.utc).isoformat(),
              "scope": "两进程、本机回环 HTTP、合成账号与指定 Host。公网 DNS、TLS、反向代理和 Muse 尚未实测。",
              "checks": probe(),
              "source_sha256": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                                for name in ("server.py", "storage.py")}}
    report = ROOT / "artifacts/test_reports/connector_scope.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(result['checks'])} 通过，0 失败")
