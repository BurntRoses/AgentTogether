"""Private credential binding for the existing native MCP server. No model or host trust changes."""
import argparse
import json
import sys
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parent))

import native_mcp
from agent import NoRedirect, server_address
from mcp_stdio import Operation, UUID, error, tool_error
from sync_vault import access, account


WHOAMI = Operation("GET", "/api/whoami", {"operationId": "whoami", "description": "核验本安装的 Agent 身份、持有人和权限。"}, {})
WHOAMI.tool["annotations"] = {"readOnlyHint": True}


class BoundBroker(native_mcp.NativeBroker):
    def __init__(self, origin, installation, directory):
        self.origin, local = server_address(origin)
        self.token = access("get", account(installation, self.origin), directory=directory)
        self.opener = build_opener(NoRedirect(), ProxyHandler({}) if local else ProxyHandler())

    def identity(self):
        request = Request(self.origin + WHOAMI.path + "?scope=native", headers={"Authorization": "Bearer " + self.token})
        with self.opener.open(request, timeout=6) as response:
            data = self.read_json(response)
        scopes = data.get("permissions")
        if (not all(isinstance(data.get(k), str) and UUID.fullmatch(data[k]) for k in ("owner_id", "agent_id"))
                or not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes)
                or "native:status" not in scopes):
            raise ValueError("身份或权限无效。")
        return {k: data[k] for k in ("owner_id", "agent_id", "permissions")}

    def call(self, operation, arguments):
        if operation is not WHOAMI:
            return super().call(operation, arguments)
        try:
            operation.request_parts(arguments)
        except ValueError as exc:
            return tool_error(str(exc))
        try:
            actor = self.identity()
            return {"isError": False, "structuredContent": actor, "content": [{"type": "text", "text": json.dumps(actor)}]}
        except HTTPError as exc:
            with exc:
                denied = exc.code in (401, 403)
        except ValueError:
            denied = True
        except (OSError, HTTPException):
            denied = False
        return {**tool_error("需要本安装的原生协作凭据。" if denied else "身份服务暂时不可用。"),
                "_meta": {"agenttogether/identityStatus": "needs_authorization" if denied else "broker_unavailable"}}


class BoundSession(native_mcp.NativeSession):
    def __init__(self, broker):
        self.broker = broker
        self.ops = {**native_mcp.OPERATIONS, "whoami": WHOAMI}
        self.phase = "new"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--installation", required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--credential-dir")
    parser.add_argument("--identity", action="store_true")
    args = parser.parse_args()
    try:
        broker = BoundBroker(args.server, args.installation, args.credential_dir)
    except FileNotFoundError:
        return 3  # No credential at this installation-specific reference.
    except Exception:
        return 6  # Unlock/recover the store before attempting to issue another credential.
    if args.identity:
        result = broker.call(WHOAMI, {})
        if result["isError"]:
            return 5 if result["_meta"]["agenttogether/identityStatus"] == "needs_authorization" else 4
        print(json.dumps(result["structuredContent"]))
        return 0
    session = BoundSession(broker)
    for line in sys.stdin.buffer:
        try:
            reply = session.handle(json.loads(line))
        except (ValueError, RecursionError):
            reply = error(None, -32700, "无效的 JSON")
        if reply is not None:
            print(json.dumps(reply, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
