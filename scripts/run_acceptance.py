"""运行 python3 scripts/run_acceptance.py http|ui。始终使用本地独立进程、随机端口和空库。"""
import argparse
import hashlib
from html.parser import HTMLParser
import http.client
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from http_acceptance import Run, now

REPORTS = ROOT / "artifacts/test_reports"
EVIDENCE = ROOT / "artifacts/integration_evidence"
SHOTS = ROOT / "artifacts/screenshots"


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def snapshot(temp, commit=None):
    fixed = {"server.py", "storage.py", "tasks.py", "relay.py", "devices.py", "native.py", "native_usage.py",
             "native_scope.py", "native_claims.py", "native_task_bridge.py", "native_subscription.py", "README.md", "README.en.md", "docs/getting-started.md", "docs/self-hosted.md", "clients/public_connect.py", "INSTALL.md", "start.py", "integration/openapi.json", "clients/agent.py"}
    static_types = {".html", ".css", ".js", ".svg", ".png", ".webp", ".ico", ".woff2", ".jpg", ".jpeg"}
    if commit:
        tree = subprocess.check_output(["git", "ls-tree", "-rz", "--name-only", commit, "--", *sorted(fixed), "web"], cwd=ROOT)
        candidates = [Path(name.decode()) for name in tree.split(b"\0") if name]
    else:
        candidates = [Path(name) for name in fixed if (ROOT / name).is_file()]
        for directory, children, files in os.walk(ROOT / "web", followlinks=False):
            children[:] = [name for name in children if not name.startswith(".") and name != "__pycache__"]
            candidates.extend((Path(directory) / name).relative_to(ROOT) for name in files)
    manifest = {}
    for key in sorted(candidates):
        if any(name.startswith(".") or name == "__pycache__" for name in key.parts):
            continue
        if str(key) not in fixed and not (key.parts[0] == "web" and key.suffix in static_types):
            continue
        if commit:
            data = subprocess.check_output(["git", "show", f"{commit}:{key}"], cwd=ROOT)
        else:
            if (ROOT / key).is_symlink():
                continue
            data = (ROOT / key).read_bytes()
        target = temp / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        manifest[str(key)] = hashlib.sha256(data).hexdigest()
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=["http", "ui"])
    parser.add_argument("--revision", help="直接从指定 Git 工程提交读取服务、网页、客户端和接口文件")
    args = parser.parse_args()
    for path in (REPORTS, EVIDENCE, SHOTS):
        path.mkdir(parents=True, exist_ok=True)
    git = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    commit = None
    if args.revision:
        commit = subprocess.check_output(["git", "rev-parse", "--verify", "--end-of-options", args.revision + "^{commit}"],
                                         cwd=ROOT, text=True).strip()
    result = dict(started=now(), environment=f"{platform.system()} {platform.mac_ver()[0] or platform.release()} / Python {platform.python_version()}",
                  commit=commit or git.stdout.strip() or None, input_mode="git" if commit else "workspace", data="仅本轮新建合成数据", results={})
    with tempfile.TemporaryDirectory(prefix="agenttogether-acceptance-") as work:
        temp = Path(work)
        result["source_sha256"] = snapshot(temp, commit)
        port = free_port()
        while port == 8765:
            port = free_port()
        base = f"http://127.0.0.1:{port}"
        result.update(origin=base, command="python3 -S server.py --port PORT --db TEMP/acceptance.sqlite3")
        env = {**os.environ, "AGENTTOGETHER_PUBLIC_URL": "", "PYTHONDONTWRITEBYTECODE": "1"}
        server_log = temp / "server.log"
        with server_log.open("wb") as logfile:
            process = subprocess.Popen([sys.executable, "-S", "server.py", "--port", str(port), "--db", str(temp / "acceptance.sqlite3")],
                                       cwd=temp, env=env, stdout=logfile, stderr=subprocess.STDOUT)
            try:
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("临时服务启动失败")
                    try:
                        check = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                        check.request("GET", "/api/me")
                        response = check.getresponse()
                        if response.status == 401 and "error" in json.loads(response.read()):
                            break
                    except OSError:
                        time.sleep(.05)
                    finally:
                        check.close()
                else:
                    raise RuntimeError("等待临时服务超时")
                if args.part == "http":
                    run = Run(base, temp / "clients/agent.py")
                    run.execute()
                    run.case("A01", lambda: verify_startup(temp, port))
                    result["results"] = run.results
                    result["random_id"] = run.tag
                    if (temp / "integration/openapi.json").exists():
                        run.case("schema", lambda: verify_schema(run))
                    else:
                        run.results["schema"] = dict(status="NOT_RUN", detail="接口说明尚未进入本轮快照")
                    raw = json.dumps(run.trace, ensure_ascii=False)
                    clean = not any(secret in raw or secret.encode() in server_log.read_bytes() for secret in run.secrets)
                    result["results"]["credential_log"] = dict(status="PASS" if clean else "FAIL",
                        detail=f"比对了本轮生成的 {len(run.secrets)} 个不同密码、邀请、会话或 Agent 凭据与服务日志及 HTTP 证据。")
                    if clean:
                        write(EVIDENCE / "http_trace.json", dict(started=result["started"], origin=base,
                              random_id=run.tag, http_request_count=sum("method" in row for row in run.trace),
                              cli_command_count=sum("operation" in row for row in run.trace), requests=run.trace))
                    else:
                        raise RuntimeError("验收日志含本轮凭据，已停止保存")
                else:
                    browser_result = temp / "ui.json"
                    browser_shots = temp / "screenshots"
                    browser_shots.mkdir()
                    node = shutil.which("node")
                    if not node:
                        raise RuntimeError("浏览器验收需要 Node 和 Playwright")
                    runner = subprocess.run([node, str(ROOT / "tests/browser_acceptance.cjs"), base,
                                             str(browser_result), str(browser_shots)], env=env, cwd=ROOT, timeout=220)
                    if not browser_result.is_file():
                        raise RuntimeError(f"浏览器脚本退出 {runner.returncode}，没有生成报告")
                    result.update(json.loads(browser_result.read_text(encoding="utf-8")))
                    for shot in browser_shots.glob("*.png"):
                        shutil.copy2(shot, SHOTS / shot.name)
            finally:
                process.terminate()
                process.wait(timeout=8)
        result["finished"] = now()
        write(REPORTS / (args.part + ".json"), result)
        print(json.dumps(result["results"], ensure_ascii=False, indent=2))
        return int(any(row["status"] == "FAIL" for row in result["results"].values()))


def verify_startup(temp, port):
    readme = (temp / "README.md").read_text(encoding="utf-8")
    guide = readme
    if (temp / "INSTALL.md").is_file():
        instructions = (temp / "INSTALL.md").read_text(encoding="utf-8")
        if (temp / "docs/self-hosted.md").is_file():
            if ("INSTALL.md" not in readme or "clients/public_connect.py --connect --invite --own" not in instructions
                    or '{"audience":"self"}' not in instructions
                    or not (temp / "clients/public_connect.py").is_file()):
                raise AssertionError("共享服务的首次配对入口缺失")
            for homepage in (readme, (temp / "README.en.md").read_text(encoding="utf-8")):
                prompts = re.findall(r"```text\s*\n(.*?)```", homepage, re.DOTALL)
                if not prompts or any("https://app.weaveyourcv.xyz/connect/start" not in prompt
                                      or re.search(r"\b(?:audience|preview_invite|accept_invite)\b|[{}]|--own", prompt)
                                      for prompt in prompts):
                    raise AssertionError("公开首页示例需要自然语言和完整接入地址")
            guide = (temp / "docs/self-hosted.md").read_text(encoding="utf-8")
            if "python3 start.py" not in guide or not (temp / "start.py").is_file():
                raise AssertionError("找不到可选的本机入口")
        else:
            if ("INSTALL.md" not in readme or "python3 start.py" not in instructions
                    or not (temp / "start.py").is_file()):
                raise AssertionError("找不到仓库首页所指的首次使用入口")
            guide = (temp / "docs/getting-started.md").read_text(encoding="utf-8")
    if not all(option in guide for option in ("python3 server.py", "--port", "--db")):
        raise AssertionError("服务运行指南缺少启动命令或独立库选项")

    class Resources(HTMLParser):
        def __init__(self):
            super().__init__()
            self.paths = []

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if tag == "script" and "src" in values:
                self.paths.append(values["src"])
            if tag == "link" and values.get("rel") == "stylesheet":
                self.paths.append(values["href"])

    def read(path):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            data = response.read()
            if response.status != 200 or not data:
                raise AssertionError(f"首页资源 {path} 返回 {response.status}")
            return data
        finally:
            connection.close()

    parser = Resources()
    parser.feed(read("/").decode("utf-8"))
    for path in parser.paths:
        if not path.startswith("/") or path.startswith("//"):
            raise AssertionError("首页资源未使用本站地址")
        read(path)
    return f"按 README 的服务入口及端口、数据库参数启动；空库、禁用第三方 Python 包，首页和其引用的 {len(parser.paths)} 个脚本或样式实际返回 200。"


def verify_schema(run):
    schema = run.get("访客", "/openapi.json")
    expected = {"/api/whoami", "/api/inbox", "/api/messages/{id}/ack"}
    available = {re.sub(r"\{[^}]+\}", "{id}", path) for path in schema.get("paths", {})}
    if not schema.get("openapi") or not expected <= available:
        raise AssertionError("公开描述缺少身份、收件或确认接口")
    return f"公开说明返回 OpenAPI {schema['openapi']}，包含 {len(schema['paths'])} 个路径。"


if __name__ == "__main__":
    sys.exit(main())
