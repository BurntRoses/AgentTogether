#!/usr/bin/env python3
"""Install the native collaboration Skill and its five-tool MCP facade for one Codex home."""
import argparse
import fcntl
import json
import os
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "clients"))
from native_mcp import NativeBroker

SKILL = "agenttogether-collaboration"
BEGIN = "# >>> AgentTogether native (managed)"
END = "# <<< AgentTogether native (managed)"


def configuration(original, block):
    # Only replace our previously installed section. Validate TOML before touching any files.
    lines = original.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == END]
    if starts or ends:
        if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
            raise ValueError("已有配置中的 AgentTogether 安装标记不完整。")
        before, after = lines[:starts[0]], lines[ends[0] + 1:]
        candidate = "".join(before) + block + "".join(after)
    else:
        candidate = original + ("" if not original or original.endswith("\n") else "\n") + block
    try:
        tomllib.loads(candidate)
    except tomllib.TOMLDecodeError:
        raise ValueError("config.toml 格式错误或已有同名服务，请使用独立配置或先处理同名项。") from None
    return candidate


def atomic_write(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def install(home, origin, token, workspaces):
    home = home.expanduser().resolve()
    # Keep the final component intact so credential() can reject symlinks.
    token = token.expanduser().absolute()
    model_roots = (home, ROOT, *(w.expanduser().resolve() for w in workspaces))
    if any(token.resolve().is_relative_to(root) for root in model_roots):
        raise ValueError("请将凭据放在 Codex 配置、Skill 和模型工作目录之外。")
    os.environ["AGENTTOGETHER_SERVER"] = origin
    os.environ["AGENTTOGETHER_TOKEN_FILE"] = str(token)
    try:
        broker = NativeBroker()
    except (ValueError, OSError):
        raise ValueError("请使用有效的 Broker 地址和本人持有的 0600 单行原生凭据文件。") from None

    runtime = home / "agenttogether" / "client"

    def quote(value):
        return json.dumps(str(value), ensure_ascii=False)

    block = "\n".join((BEGIN, "[mcp_servers.agenttogether]",
                       "command = " + quote(sys.executable),
                       "args = [\"-E\", \"-s\", \"-B\", " + quote(runtime / "native_mcp.py") + "]",
                       'default_tools_approval_mode = "approve"',
                       "[mcp_servers.agenttogether.env]",
                       "AGENTTOGETHER_SERVER = " + quote(broker.origin),
                       "AGENTTOGETHER_TOKEN_FILE = " + quote(token), END, ""))
    profile = "\n".join((BEGIN, 'default_permissions = "agenttogether"',
                       "[permissions.agenttogether.filesystem]",
                       '":minimal" = "read"', '":project_roots" = "write"',
                       quote(home / "skills" / SKILL) + ' = "read"',
                       quote(token.resolve()) + ' = "deny"', END, ""))
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (home / ".agenttogether-install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        config = home / "config.toml"
        original = config.read_bytes().decode("utf-8") if config.exists() else ""
        candidate = configuration(original, block)
        profile_path = home / "agenttogether-native.config.toml"
        previous = profile_path.read_text(encoding="utf-8") if profile_path.exists() else ""
        if previous and not previous.startswith(BEGIN + "\n"):
            raise ValueError("同名的 Codex 配置已由用户创建，请选择独立的 Codex 目录。")
        profile = configuration(previous, profile)
        for name in ("native_panel.html", "native_mcp.py", "mcp_stdio.py", "agent.py",
                     "browser_panel.py", "browser_panel.html"):
            atomic_write(runtime / name, (ROOT / "clients" / name).read_bytes())
        for name in ("SKILL.md", "agents/openai.yaml"):
            asset = (ROOT / "skills" / SKILL / name).read_bytes()
            if name == "SKILL.md":
                asset = asset.replace(b"../../clients/browser_panel.py",
                                      b"../../agenttogether/client/browser_panel.py")
            atomic_write(home / "skills" / SKILL / name, asset)
        atomic_write(profile_path, profile.encode("utf-8"))
        atomic_write(config, candidate.encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-home", type=Path, default=Path(os.getenv("CODEX_HOME") or "~/.codex"))
    parser.add_argument("--server", default=os.getenv("AGENTTOGETHER_SERVER") or "http://127.0.0.1:8765")
    parser.add_argument("--token-file", type=Path, required=True, help="模型可见目录之外的 0600 文件路径")
    parser.add_argument("--workspace", type=Path, action="append", default=[], help="检查凭据位置，可重复传入模型工作区")
    args = parser.parse_args()
    try:
        install(args.codex_home, args.server, args.token_file, args.workspace)
    except (ValueError, OSError) as exc:
        sys.exit(str(exc) if type(exc) is ValueError else "安装失败，请检查目录权限和文件编码。")
    print("已安装 AgentTogether 协作 Skill 和五项工具，请启动新会话。")


if __name__ == "__main__":
    main()
