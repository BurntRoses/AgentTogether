#!/usr/bin/env python3
"""在本人审批页确认一次，为当前 Codex 安装协作插件。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import secrets
from datetime import datetime
from http.client import HTTPException
import subprocess
import sys
import time
import webbrowser
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "clients"))
from agent import NoRedirect, server_address
from mcp_stdio import credential
import plugin_platform as platform_files


def api(opener, owner_url, action, data):
    request = Request(owner_url + "/api/plugin-connect/" + action, data=json.dumps(data).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with opener.open(request, timeout=10) as response:
            if response.headers.get_content_type() != "application/json":
                raise ValueError("管理服务返回了无法识别的配对响应。")
            return json.load(response)
    except HTTPError as exc:
        with exc:
            if exc.code == 404:
                raise ValueError("未找到配对入口或本人账号，请核对私有管理地址和账号。") from None
            if exc.code == 403:
                raise Ended("配对已失效或已被拒绝。请在本人管理入口重新配对。") from None
            if exc.code == 409 and action == "retire":
                raise ValueError("本机凭据与这项有效安装不符，请在本人管理页核对。") from None
            raise ValueError(f"管理服务拒绝了配对请求（HTTP {exc.code}），请核对服务地址及配置。") from None


def save(path, value):
    platform_files.write_private(path, value.encode("utf-8"))


class Ended(ValueError):
    """The server has no live grant for this terminal."""


def transport(url):
    return build_opener(NoRedirect(), ProxyHandler({}) if server_address(url)[1] else ProxyHandler())


def pending_data(row):
    return {k: row[k] for k in ("pairing", "secret")}


def receipt(row, action):
    url = row["owner_url"]
    return api(transport(url), url, action, {"pairing": row["pairing"], "token": row["token"]})


def close_grant(row):
    # Cancel first. The transaction races safely with an in-flight exchange. Then retire
    # exactly the precommitted credential if the exchange won, even if its response was lost.
    url = row["owner_url"]
    api(transport(url), url, "cancel", pending_data(row))
    receipt(row, "retire")


def abandon(state, row):
    close_grant(row)
    (state / "credential").unlink(missing_ok=True)
    binding = state / "binding.json"
    if binding.exists() and read_record(binding)["installation_id"] == row["pairing"]:
        binding.unlink()
    (state / "pending.json").unlink(missing_ok=True)


def read_record(path):
    if path.name in ("binding.json", "pending.json"):
        return json.loads(platform_files.read_private(path, 16384))
    return json.loads(path.read_text(encoding="utf-8"))


def obtain(args, state, owner_url, server, config):
    opener = transport(owner_url)
    pending = state / "pending.json"
    settings = dict(account=args.account, owner_url=owner_url, codex_home=str(config), with_hooks=args.with_hooks)
    if pending.exists():
        row = read_record(pending)
        if any(settings[k] != row[k] for k in settings) or (server and server != row["server"]):
            raise ValueError("已有待完成的配对，请用原命令重试，或用 --cancel 结束。")
    else:
        token = "at_install_" + secrets.token_urlsafe(32)
        data = dict(account=args.account, platform=platform_files.platform_name(), with_hooks=args.with_hooks,
                    credential_hash=hashlib.sha256(token.encode()).hexdigest())
        if server:
            data["server"] = server
        result = api(opener, owner_url, "start", data)
        trusted = server_address(result["server"])[0]
        if ((server and server != trusted) or not re.fullmatch("[a-f0-9]{32}", result["pairing"])
                or not re.fullmatch("[0-9]{8}", result["check"])):
            raise ValueError("管理服务返回的配对信息不匹配。")
        row = dict(settings, **{k: result[k] for k in ("pairing", "check", "secret", "expires_at")},
                   server=trusted, token=token)
        save(pending, json.dumps(row))
    url = owner_url + "/plugin-connect.html#" + row["pairing"]
    print(f"本人审批页面：{url}\n终端确认码：{row['check']}\n请核对权限并确认。", flush=True)
    try:
        if args.open_browser:
            webbrowser.open(url, new=2)
        if row.get("device_id"):
            active = receipt(row, "receipt")
        else:
            active = {"active": False}
        if not active["active"]:
            expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00")).timestamp()
            while time.time() < expires:
                ready = api(opener, owner_url, "ready", pending_data(row))
                if ready.get("approved"):
                    break
                time.sleep(2)
            else:
                raise Ended("配对已过期，请重新运行命令。")
            row.update(owner_id=ready["owner_id"], device_id=ready["device_id"])
            save(pending, json.dumps(row))
            # Installing a host may fail. Give the generator a private path first; the
            # token stays inactive at the broker until the host installation succeeds.
            save(state / "credential", row["token"] + "\n")
            install_plugin(args, state, config, owner_url, row["server"])
            try:
                api(opener, owner_url, "exchange", pending_data(row))
            except (URLError, OSError, HTTPException, Ended, json.JSONDecodeError):
                # Response loss is ambiguous. Only an authenticated receipt proves commit.
                pass
            active = receipt(row, "receipt")
            if not active["active"]:
                raise ValueError("兑换尚未完成，请用原命令重试或 --cancel。")
        if any(row[k] != active[k] for k in ("owner_id", "device_id")):
            raise ValueError("安装收据与审批不符。")
        binding = dict(settings, server=row["server"], device_id=row["device_id"], owner_id=row["owner_id"],
                       installation_id=row["pairing"], agent_id=active["agent_id"])
        save(state / "credential", row["token"] + "\n")
        save(state / "binding.json", json.dumps(binding, ensure_ascii=False))
        pending.unlink()
        return binding
    except (KeyboardInterrupt, Ended):
        abandon(state, row)
        raise


def verify(binding, token):
    server = binding["server"]
    request = Request(server + "/api/whoami?scope=native", headers={"Authorization": "Bearer " + credential(token)})
    try:
        with transport(server).open(request, timeout=10) as response:
            identity = json.load(response)
    except HTTPError as exc:
        with exc:
            raise ValueError(f"协作服务未接受本次安装凭据（HTTP {exc.code}），请核对服务和授权。") from None
    if any(identity.get(key) != binding[key] for key in ("agent_id", "owner_id")):
        raise ValueError("协作服务返回的身份与本次审批不符。")


def install_plugin(args, state, config, owner_url, server):
    command = [sys.executable, "-B", str(ROOT / "scripts/prepare_desktop_plugin.py"),
               "--token-file", str(state / "credential"), "--owner-url", owner_url, "--server", server,
               "--output", str(state / "market"), "--install"]
    if args.with_hooks:
        command.append("--with-hooks")
    subprocess.run(command, env=dict(os.environ, CODEX_HOME=str(config)), check=True)


def connect(args, state, config):
    owner_url = server_address(args.owner_url)[0]
    if urlsplit(owner_url).path:
        raise ValueError("本人管理地址须为独立基址，请去掉路径。")
    server = server_address(args.server)[0] if args.server else None
    token = state / "credential"
    binding_file = state / "binding.json"
    if binding_file.exists() and not (state / "pending.json").exists():
        binding = read_record(binding_file)
        if (binding["account"] != args.account or binding["owner_url"] != owner_url or binding["with_hooks"] != args.with_hooks
                or binding["codex_home"] != str(config) or (server and binding["server"] != server)):
            raise ValueError("此目录已有安装，请使用原账号、地址、Codex 目录和提醒设置重试。")
        verify(binding, token)
        install_plugin(args, state, config, owner_url, binding["server"])
    else:
        binding = obtain(args, state, owner_url, server, config)
        verify(binding, token)
    print(f"插件配置目录：{config}")


def host_plugin(config, *args):
    proc = subprocess.run([*codex_command(), "plugin", *args, "--json"], env=dict(os.environ, CODEX_HOME=str(config)),
                          capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    if proc.returncode:
        raise ValueError("Codex 未完成插件管理操作，请核对当前配置后重试。")
    return json.loads(proc.stdout)


def codex_command():
    command = platform_files.codex_command()
    if not shutil.which(command[0]):
        raise ValueError("请先安装支持 plugin 命令的 Codex CLI。")
    return command


def manage(action, state, config):
    from prepare_desktop_plugin import BUNDLE, PLUGIN_ID, MARKET
    pending = state / "pending.json"
    binding_file = state / "binding.json"
    token = state / "credential"
    binding = read_record(binding_file) if binding_file.exists() else {}
    row = read_record(pending) if pending.exists() else {}
    if any(item and item["codex_home"] != str(config) for item in (row, binding)):
        raise ValueError("请指定原安装的 Codex 配置目录。")
    if action == "cancel":
        if row:
            abandon(state, row)
            print("已取消配对。")
        elif binding:
            print("此安装已取得授权。要撤权并移除插件，请用 --uninstall。")
        else:
            print("没有待取消的配对。")
        return
    if action == "uninstall":
        # Revoke even if the host CLI has gone away. Keep the binding until local cleanup succeeds.
        if row:
            abandon(state, row)
        if binding and binding_file.exists():
            if not token.is_file():
                raise ValueError("缺少本机凭据，无法确认远端撤权。请在本人管理页核对并撤销该安装。")
            receipt(dict(binding, pairing=binding["installation_id"], token=credential(token)), "retire")
    market = state / "market"
    listed = host_plugin(config, "list")["installed"]
    own = next((p for p in listed if p["pluginId"] == PLUGIN_ID and
                (p.get("source") or {}).get("source") == "local" and
                Path(p["source"]["path"]).resolve() == market / BUNDLE), None)
    entries = host_plugin(config, "marketplace", "list")["marketplaces"]
    registered = any(e["name"] == MARKET and Path(e["root"]).resolve() == market and
                     (e.get("marketplaceSource") or {}).get("sourceType") == "local" and
                     Path(e["marketplaceSource"]["source"]).resolve() == market for e in entries)
    if action == "diagnose":
        result = dict(pairing="等待完成" if row else "无待办", credential="已保存" if token.exists() else "未领取",
                      marketplace=registered, installed=bool(own), enabled=bool(own and own["enabled"]))
        if binding:
            try:
                verify(binding, token)
                result["identity"] = "已核对"
            except (OSError, ValueError, HTTPException):
                result["identity"] = "未核对，请检查网络或授权"
        print(json.dumps(result, ensure_ascii=False))
        return
    if own:
        host_plugin(config, "remove", PLUGIN_ID)
    shared = any(p["pluginId"] != PLUGIN_ID and p["pluginId"].endswith("@" + MARKET) for p in listed)
    if registered and not shared:
        host_plugin(config, "marketplace", "remove", MARKET)
    # Only remove files created by this installer. Other contents in a chosen directory survive.
    if not shared and market.exists() and (market / ".agents/plugins/marketplace.json").is_file():
        manifest = market / BUNDLE / ".codex-plugin/plugin.json"
        if manifest.is_file() and read_record(manifest).get("name") == BUNDLE.name:
            from prepare_desktop_plugin import ASSETS, CATALOG
            ours = [BUNDLE / x for x in (*ASSETS, "clients/codex_turn_return.py", ".mcp.json",
                                          ".codex-plugin/plugin.json", "hooks/hooks.json")] + [CATALOG]
            for file in ours:
                target = market / file
                if target.resolve().is_relative_to(market) and not target.is_symlink():
                    target.unlink(missing_ok=True)
            for directory in sorted({p for file in ours for p in (market / file).parents
                                     if p.is_relative_to(market)}, key=lambda p: -len(p.parts)):
                if directory.is_dir() and not directory.is_symlink() and not any(directory.iterdir()):
                    directory.rmdir()
    binding_file.unlink(missing_ok=True)
    token.unlink(missing_ok=True)
    print("此安装已撤权并卸载。")


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", help="本人在指定 Broker 注册的用户名")
    parser.add_argument("--owner-url", default="http://127.0.0.1:8765", help="私有管理服务的基址")
    parser.add_argument("--server", help="预期的 MCP 基址，默认读取管理服务的配置")
    parser.add_argument("--codex-home", type=Path, help="目标 Codex 配置，默认使用当前 CODEX_HOME 或 ~/.codex")
    parser.add_argument("--state-dir", type=Path, help="保存此安装凭据和私有市场的专用目录")
    parser.add_argument("--open-browser", action="store_true", help="另外打开系统默认浏览器")
    parser.add_argument("--with-hooks", action="store_true", help="安装时启用生成器支持的协作钩子")
    modes = parser.add_mutually_exclusive_group()
    for name, help_text in (("diagnose", "查看脱敏安装诊断"), ("cancel", "终止待完成的配对"),
                            ("uninstall", "撤销本次安装的服务授权，并移除本插件及市场登记")):
        modes.add_argument("--" + name, dest="mode", action="store_const", const=name, help=help_text)
    args = parser.parse_args()
    try:
        if not args.mode:
            args.account = (args.account or input("本人账号：")).strip().lower()
            if not args.account:
                raise ValueError("请输入本人账号。")
            codex_command()
        config = (args.codex_home or Path(os.environ.get("CODEX_HOME") or "~/.codex")).expanduser().resolve()
        key = hashlib.sha256(os.fsencode(config)).hexdigest()[:20]
        requested_state = (args.state_dir or platform_files.state_root() / key).expanduser().absolute()
        platform_files.check_market_path(requested_state)
        state = requested_state.resolve()
        protected = [ROOT, config, Path.home() / ".codex"]
        if os.environ.get("CODEX_HOME"):
            protected.append(Path(os.environ["CODEX_HOME"]).expanduser())
        if any(state.is_relative_to(p.resolve()) or p.resolve().is_relative_to(state) for p in protected):
            raise ValueError("请选择源码和现用 Codex 配置以外的专用目录。")
        signal.signal(signal.SIGTERM, interrupted)
        os.umask(0o077)
        if args.mode and not (state / ".agenttogether-plugin-v1").is_file():
            print("当前目录没有本工具管理的安装。")
            return
        platform_files.ensure_private_dir(state)
        with platform_files.directory_lock(state):
            marker = state / ".agenttogether-plugin-v1"
            if not marker.exists():
                if any(state.iterdir()):
                    raise ValueError("请选择空的专用目录。")
                save(marker, "")
            if args.mode:
                manage(args.mode, state, config)
            else:
                connect(args, state, config)
    except BlockingIOError:
        pending = state / "pending.json"
        if args.mode == "cancel" and pending.is_file():
            row = read_record(pending)
            if row["codex_home"] != str(config):
                parser.exit(1, "请指定原安装的 Codex 配置目录。\n")
            try:
                close_grant(row)
            except (OSError, ValueError, HTTPException):
                parser.exit(1, "取消尚未确认，请在网络恢复后重试。\n")
            print("已取消本次配对。")
            return
        parser.exit(1, "此目录正在使用，请返回原终端。\n")
    except subprocess.CalledProcessError:
        parser.exit(1, "安装器未完成。修复后重新运行原命令；首次安装须在本次授权有效期内完成。\n")
    except (KeyboardInterrupt, EOFError):
        parser.exit(1, "配对已中止。\n")
    except (URLError, TimeoutError, HTTPException):
        parser.exit(1, "服务未响应，请核对管理、协作地址及网络。\n")
    except (KeyError, TypeError, json.JSONDecodeError):
        parser.exit(1, "配对数据格式无效，请核对管理入口和安装目录。\n")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
