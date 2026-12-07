"""Start a personal workspace or pair this computer with an existing team service."""
import argparse
from contextlib import contextmanager, nullcontext
import hashlib
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from urllib.parse import urlsplit
import webbrowser

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
import connect_codex_plugin as pairing
from prepare_desktop_plugin import BUNDLE, PLUGIN_ID

files = pairing.platform_files


@contextmanager
def personal_service(data):
    files.ensure_private_dir(data)
    with files.directory_lock(data):
        saved = data / "port"
        port = int(files.read_private(saved, 6)) if saved.exists() else 0
        if saved.exists() and not 1 <= port <= 65535:
            raise ValueError("保存的本机工作区地址无效。")
        command = [sys.executable, "-B", str(ROOT / "server.py"), "--port", str(port),
                   "--db", str(data / "workspace.sqlite3"), "--public-url", ""]
        process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            line = process.stdout.readline().strip()
            match = re.fullmatch(r"AgentTogether (http://127\.0\.0\.1:(\d+))", line)
            if not match:
                raise ValueError("工作区未能启动。请检查本机数据目录和已保存的端口是否可用。")
            if not port:
                files.write_private(saved, match[2].encode())
            yield match[1], process
        finally:
            process.terminate()
            process.wait()
            process.stdout.close()


def connect(args, origin, config, state):
    binding = None
    for name in ("binding.json", "pending.json"):
        if (state / name).is_file():
            binding = pairing.read_record(state / name)
            break
    if binding and binding["owner_url"] != origin:
        raise ValueError("这个助手已有其他工作区的连接。请使用原工作区，或使用独立的助手配置。")
    account = args.account or (binding and binding["account"])
    if not account:
        register = origin + "/#/register?next=/connections"
        print("在浏览器创建账号，已有账号可以直接登录。\n" + register, flush=True)
        if not args.no_browser:
            webbrowser.open(register)
        account = input("完成后输入你的用户名：").strip()
    if not account:
        raise ValueError("需要刚才注册或登录的用户名。")
    command = [sys.executable, "-u", str(ROOT / "scripts/connect_codex_plugin.py"),
               "--account", account, "--owner-url", origin, "--codex-home", str(config),
               "--state-dir", str(state)]
    if binding and binding.get("with_hooks"):
        command.append("--with-hooks")
    if not args.no_browser:
        command.append("--open-browser")
    # The existing installer owns exchange, rollback and authenticated identity checks.
    subprocess.run(command, check=True)
    installed = pairing.host_plugin(config, "list")["installed"]
    enabled = any(p.get("pluginId") == PLUGIN_ID and p.get("enabled")
                  and (p.get("source") or {}).get("source") == "local"
                  and Path(p["source"]["path"]).resolve() == state / "market" / BUNDLE
                  for p in installed)
    if not enabled:
        raise ValueError("协作插件尚未启用。请在助手中启用或确认信任后重试。")
    print("已连接。可以回到助手聊天使用同频协作。", flush=True)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", help="An existing team's private management origin")
    parser.add_argument("--account", help="Your registered username")
    parser.add_argument("--data-dir", type=Path, help="Persistent directory for a personal workspace")
    parser.add_argument("--no-browser", action="store_true", help="Print the owner links without opening a browser")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("本机接入需要 Python 3.11 或更新版本。")
    pairing.codex_command()
    os.umask(0o077)
    config = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser().resolve()
    key = hashlib.sha256(os.fsencode(config)).hexdigest()[:20]
    root = files.state_root()
    state = (root / key).resolve()
    if args.team:
        origin, _ = pairing.server_address(args.team)
        if urlsplit(origin).path or args.data_dir:
            parser.error("团队模式只需团队管理服务的基址。")
        service = nullcontext((origin, None))
    else:
        data = (args.data_dir or root.parent / "personal-workspace").expanduser().absolute()
        files.check_market_path(data)
        service = personal_service(data)
    with service as (origin, process):
        connect(args, origin, config, state)
        if process is not None:
            print("本机工作区运行中。下次重新启动会保留账号和协作记录。", flush=True)
            if process.wait():
                raise ValueError("本机服务已停止，可以重新启动以恢复。")


if __name__ == "__main__":
    def interrupt(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    try:
        run()
    except KeyboardInterrupt:
        sys.exit(130)
    except BlockingIOError:
        sys.exit("本机工作区正在使用，请回到已打开的工作区。")
    except subprocess.CalledProcessError:
        sys.exit("连接尚未完成。请按上面的提示处理，再重新尝试。")
    except (EOFError, OSError, ValueError) as exc:
        sys.exit(str(exc) or "连接尚未完成。")
