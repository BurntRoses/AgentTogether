#!/usr/bin/env python3
"""AgentTogether desktop bridge: one JSON request on stdin, one UTF-8 JSON response on stdout."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "clients"))
from sync_config import Problem
from sync_engine import Engine


def default_state():
    if sys.platform == "darwin":
        root = Path.home() / "Library/Application Support"
    elif os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    else:
        root = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    return root / "AgentTogether/sync"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["discover", "plan", "confirm", "apply", "verify", "status",
                                             "reconcile", "rollback", "uninstall", "cancel", "begin-bind", "finish-bind"])
    parser.add_argument("--state-dir", type=Path, default=default_state())
    parser.add_argument("--codex-home", type=Path, action="append", help="Selected Codex profile; repeatable")
    parser.add_argument("--workspace", type=Path, action="append", default=[], help="Selected WorkBuddy project")
    parser.add_argument("--device-id", help="Paired device ID from the desktop main process")
    parser.add_argument("--server", default="http://127.0.0.1:8765")
    parser.add_argument("--credential-dir", type=Path, help="Explicit POSIX per-installation credential directory")
    args = parser.parse_args()
    try:
        wire = sys.stdin.buffer.read(65537) if not sys.stdin.isatty() else b""
        if len(wire) > 65536:
            raise Problem("invalid_request", "请求过大。")
        request = json.loads(wire or b"{}")
        if not isinstance(request, dict) or request.keys() - {"plan_id", "installation_ids", "mode", "explicit", "ticket", "stored"}:
            raise Problem("invalid_request", "请仅传入该操作需要的计划或选择。")
        if "plan_id" in request and not isinstance(request["plan_id"], str):
            raise Problem("invalid_request", "计划编号格式错误。")
        homes = args.codex_home or [Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")]
        engine = Engine(args.state_dir, homes, args.workspace, args.server, args.credential_dir, args.device_id)
        reply = {"ok": True, **engine.operate(args.operation, request)}
    except Problem as exc:
        reply = {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
    except (ValueError, TypeError, OSError, RecursionError):
        reply = {"ok": False, "error": {"code": "invalid_or_inaccessible", "message": "请核对 JSON 请求、服务地址与目录权限。"}}
    sys.stdout.buffer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0 if reply["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
