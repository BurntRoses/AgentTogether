#!/usr/bin/env python3
"""生成本机私有协作插件，可直接安装到当前 Codex CLI。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "clients"))
from agent import server_address
import plugin_platform as platform

MARKET = "agenttogether-private"
PLUGIN = "agenttogether-collaboration"
MCP = "agenttogether-panel"
PLUGIN_ID = f"{PLUGIN}@{MARKET}"
CATALOG = Path(".agents/plugins/marketplace.json")
BUNDLE = Path("plugins") / PLUGIN
ASSETS = (
    "clients/agent.py", "clients/plugin_platform.py", "clients/plugin_windows.py", "clients/mcp_stdio.py", "clients/native_mcp.py", "clients/native_panel.html", "clients/browser_panel.py", "clients/browser_panel.html",
    f"skills/{PLUGIN}/SKILL.md", f"skills/{PLUGIN}/agents/openai.yaml",
)


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def runner_connection(config):
    config = config.expanduser().absolute()
    platform.check_market_path(config)
    config = config.resolve()
    data = json.loads(config.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k].strip()
                                            for k in ("server", "agent_token_file")):
        raise ValueError("请选择包含 server 和 agent_token_file 的本人 runner.json。")
    return data["server"], config.parent / data["agent_token_file"], data.get("owner_url")


def installed_connection():
    home = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser()
    with (home / "config.toml").open("rb") as source:
        config = tomllib.load(source)
    env = config.get("mcp_servers", {}).get("agenttogether", {}).get("env", {})
    server, token = env.get("AGENTTOGETHER_SERVER"), env.get("AGENTTOGETHER_TOKEN_FILE")
    if not isinstance(server, str) or not isinstance(token, str) or not Path(token).is_absolute():
        raise ValueError("此 Codex 配置没有已安装的原生协作连接，可选用 --runner-config 或 --token-file。")
    return server, Path(token), env.get("AGENTTOGETHER_OWNER_URL")


def prepare(output, server, token_file, owner_url=None, with_hooks=False):
    try:
        server, local = server_address(server)
        if owner_url is not None:
            owner_url, _ = server_address(owner_url)
        elif local:
            owner_url = server
    except (ValueError, TypeError, AttributeError):
        raise ValueError("服务和审批入口须使用 HTTPS 或本机回环 HTTP 基址。") from None
    # Check ownership without copying or reading the credential.
    token = token_file.expanduser().absolute()
    if os.name != "nt":
        token = token.parent.resolve() / token.name
    platform.check_private_file(token)
    output = output.expanduser().absolute()
    if output.is_symlink():
        raise ValueError("请选择实际输出目录。")
    if os.name == "nt":
        platform.check_market_path(output)
    output = output.resolve()
    if token.is_relative_to(output) or token.is_relative_to(ROOT):
        raise ValueError("请将凭据放在源码、交接包和输出目录之外。")

    files = {}
    hook_client = "clients/codex_turn_return.py"
    for name in ASSETS + ((hook_client,) if with_hooks else ()):
        src = ROOT / name
        if not src.is_file() or src != src.resolve():
            raise ValueError(f"缺少原始文件 {name}，请使用包含侧栏的完整交接包。")
        files[BUNDLE / name] = src.read_bytes()
    # A previously installed standalone "agenttogether" server takes precedence in Codex.
    # Point the bundled Skill at the plugin's own server while preserving the original rules.
    dependency = BUNDLE / f"skills/{PLUGIN}/agents/openai.yaml"
    original = b'      value: "agenttogether"'
    lines = files[dependency].splitlines(keepends=True)
    matches = [i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == original]
    if len(matches) != 1:
        raise ValueError("Skill 中的原生 MCP 服务声明与本插件不匹配。")
    index, = matches
    lines[index] = lines[index].replace(original, f'      value: "{MCP}"'.encode())
    files[dependency] = b"".join(lines)
    env = {"AGENTTOGETHER_SERVER": server, "AGENTTOGETHER_TOKEN_FILE": str(token)}
    if owner_url is not None:
        env["AGENTTOGETHER_OWNER_URL"] = owner_url
    mcp_args = ["-E", "-s", "-B", "clients/native_mcp.py"]
    if with_hooks:
        from codex_turn_return import hook_manifest
        files[BUNDLE / "hooks/hooks.json"] = json_bytes(hook_manifest(sys.executable))
        mcp_args = ["-I", "-B", hook_client, "--mcp"]
    files[BUNDLE / ".mcp.json"] = json_bytes({"mcpServers": {MCP: {
        "command": sys.executable, "args": mcp_args, "cwd": "./",
        "env": env,
    }}})
    # Codex caches by plugin version. A different runtime, panel or binding needs a new cache key.
    digest = hashlib.sha256()
    for path, data in sorted(files.items()):
        digest.update(path.as_posix().encode() + b"\0" + hashlib.sha256(data).digest())
    version = "1.0.0-local." + digest.hexdigest()[:16]
    files[BUNDLE / ".codex-plugin/plugin.json"] = json_bytes({
        "name": PLUGIN, "version": version, "description": "与已连接的助手协作，在当前聊天侧栏查看协作状态。",
        "skills": "./skills/", "mcpServers": "./.mcp.json",
        "interface": {"displayName": "同频协作", "shortDescription": "查看协作进展并联系已连接的助手。",
                      "developerName": "AgentTogether", "category": "Productivity"},
    })
    files[CATALOG] = json_bytes({
        "name": MARKET, "interface": {"displayName": "同频 · 本机私有插件"},
        "plugins": [{"name": PLUGIN, "source": {"source": "local", "path": "./" + BUNDLE.as_posix()},
                     "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                     "category": "Productivity"}],
    })

    if output.exists():
        # Publish only into an empty destination. An identical tree is a read-only repeat.
        conflict = "目标已有其他内容，请用 --output 选择新的空目录。"
        if not output.is_dir():
            raise ValueError(conflict)
        if any(output.iterdir()):
            if not (output / CATALOG).is_file():
                raise ValueError(conflict)
            expected_dirs = {p for name in files for p in name.parents}
            found = set()
            for child in output.rglob("*"):
                name = child.relative_to(output)
                if os.name == "nt":
                    platform.check_market_path(child)
                if child.is_dir() and not child.is_symlink() and name in expected_dirs:
                    continue
                if (name not in files or child.is_symlink() or not child.is_file()
                        or child.read_bytes() != files[name]):
                    raise ValueError(conflict)
                found.add(name)
            if found != files.keys():
                raise ValueError(conflict)
            if os.name == "nt":
                platform.check_private_file(output / BUNDLE / ".mcp.json")
            return output
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        pending = Path(staging) / "market"
        platform.ensure_private_dir(pending)
        for path, data in files.items():
            dest = pending / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            if path == BUNDLE / ".mcp.json":
                if os.name == "nt":
                    platform.write_private(dest, data)
                else:
                    dest.write_bytes(data)
                    dest.chmod(0o600)
            else:
                dest.write_bytes(data)
        # POSIX rename cannot clobber a non-empty directory, even if another writer won the race.
        if os.name == "nt" and output.exists():
            output.rmdir()  # Windows cannot rename over even an empty directory.
        pending.rename(output)
    return output


def codex_plugin(*args):
    try:
        result = subprocess.run([*platform.codex_command(), "plugin", *args, "--json"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=60, **({} if os.name == "nt" else {"umask": 0o077}))
    except FileNotFoundError:
        raise ValueError("请先安装支持 plugin 命令的 Codex CLI。") from None
    except subprocess.TimeoutExpired:
        raise ValueError("Codex CLI 超时。可用同一命令重试。") from None
    if result.returncode:
        # CLI diagnostics can quote private source paths, config lines or remote URLs.
        action = " ".join(args[:2] if args[0] == "marketplace" else args[:1])
        raise ValueError(f"Codex plugin {action} 失败（退出码 {result.returncode}）。请检查目标配置。")
    return json.loads(result.stdout)


def install(market):
    # Inspect all installed sources, including same-name plugins from a different marketplace.
    listed = codex_plugin("list")["installed"]
    existing = None
    for row in listed:
        if row["name"] == PLUGIN:
            source = row.get("source") or {}
            if (row["pluginId"] != PLUGIN_ID or source.get("source") != "local"
                    or Path(source.get("path", "")).resolve() != market / BUNDLE):
                raise ValueError("同名插件已从其他来源安装。请使用原安装来源。")
            existing = row
    entries = codex_plugin("marketplace", "list")["marketplaces"]
    registered = False
    for entry in entries:
        if entry["name"] == MARKET:
            source = entry.get("marketplaceSource") or {}
            if (source.get("sourceType") != "local" or Path(source.get("source", "")).resolve() != market
                    or Path(entry["root"]).resolve() != market):
                raise ValueError("同名市场已登记至其他来源。请使用原市场目录。")
            registered = True
    manifest = json.loads((market / BUNDLE / ".codex-plugin/plugin.json").read_bytes())
    if existing:
        if not registered:
            raise ValueError("已安装插件的来源无法核实。请检查原市场登记。")
        if not existing["enabled"]:
            return "同频协作已安装，当前已停用。"
        if existing["version"] == manifest["version"]:
            return "同频协作已安装且版本相同。"
    if not registered:
        added = codex_plugin("marketplace", "add", str(market))
        if added["marketplaceName"] != MARKET or Path(added["installedRoot"]).resolve() != market:
            raise ValueError("Codex 登记的市场与生成目录不一致。")
    result = codex_plugin("add", PLUGIN_ID)
    if result["pluginId"] != PLUGIN_ID or result["version"] != manifest["version"]:
        raise ValueError("Codex 返回的安装版本与生成目录不一致。")
    return "同频协作已安装并启用。"


def main():
    if os.name == "nt":
        for stream in (sys.stdout, sys.stderr):
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--runner-config", "--config", type=Path, help="本人已有的 runner.json")
    group.add_argument("--current-a", action="store_true", help="使用本机当前合成试验的 A 配置")
    group.add_argument("--installed", action="store_true", help="从当前 Codex 的已安装原生 MCP 读取连接配置")
    group.add_argument("--token-file", type=Path, help="本人私有凭据文件")
    parser.add_argument("--server", help="与 --token-file 合用，默认 http://127.0.0.1:8765")
    parser.add_argument("--owner-url", help="持有人审批入口的基址。本机服务默认沿用 --server")
    parser.add_argument("--install", action="store_true", help="生成后安装到当前 CODEX_HOME")
    parser.add_argument("--with-hooks", action="store_true", help="附带原会话回复提醒 hooks")
    parser.add_argument("--output", type=Path, default=ROOT / ".data" / "desktop-plugin",
                        help="新目录或空目录，默认位于本项目 .data/desktop-plugin")
    args = parser.parse_args()
    if args.server and not args.token_file:
        parser.error("--server 仅与 --token-file 合用。")
    try:
        if args.current_a:
            pointer = ROOT / ".data/native-human-current"
            trial = Path(pointer.read_text(encoding="utf-8").strip())
            server, token, owner_url = runner_connection(ROOT / trial / "A/runner.json")
            if not server_address(server)[1]:
                raise ValueError("当前合成 A 配置须指向本机 Broker。")
        elif args.runner_config:
            server, token, owner_url = runner_connection(args.runner_config)
        elif args.installed:
            server, token, owner_url = installed_connection()
        else:
            server, token, owner_url = args.server or "http://127.0.0.1:8765", args.token_file, None
        market = prepare(args.output, server, token, args.owner_url if args.owner_url is not None else owner_url,
                         args.with_hooks)
        if args.install:
            print(install(market))
        elif os.name == "nt":
            print(f"私有插件目录\n{market}\n在原命令末尾加 --install 即可安装。")
        else:
            print(f"私有插件目录\n{market}\n本机安装命令\n"
                  + shlex.join(["codex", "plugin", "marketplace", "add", str(market)]) + " && "
                  + shlex.join(["codex", "plugin", "add", PLUGIN_ID]))
    except OSError as exc:
        parser.exit(1, f"无法访问所需的本机文件（{exc.strerror}）。\n")
    except (KeyError, TypeError, json.JSONDecodeError, tomllib.TOMLDecodeError):
        parser.exit(1, "连接配置或 Codex CLI 返回的数据格式不匹配。\n")
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
