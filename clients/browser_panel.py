"""Open an on-demand, agent-bound reader for hosts with a regular browser pane."""
import argparse
import hmac
import json
import os
from pathlib import Path
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.request import Request

import native_mcp

HERE = Path(__file__).resolve().parent
ENV_KEYS = ("AGENTTOGETHER_SERVER", "AGENTTOGETHER_TOKEN_FILE", "AGENTTOGETHER_OWNER_URL")
FIELDS = ("handle", "purpose", "peer_name", "direction", "status", "waiting_reason", "kind", "parent_handle")
DETAIL_FIELDS = (*FIELDS, "content", "result", "revision", "expires_at")


class ItemUnavailable(Exception):
    pass


class Reader:
    """Use one paired Agent identity for both its display name and its status reads."""
    def __init__(self, config):
        self.config = config
        self.paired = self.binding()
        for key, value in self.paired.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        if not all(self.paired[key] for key in ENV_KEYS[:2]):
            raise ValueError("还没有配对")
        self.broker = native_mcp.NativeBroker()
        with self.broker.opener.open(Request(self.broker.origin + "/api/whoami",
                headers={"Authorization": "Bearer " + self.broker.token}), timeout=8) as response:
            identity = self.broker.read_json(response)
        self.name = identity["name"]
        self.identity_hint = identity["agent_id"][-8:]

    def binding(self):
        env = json.loads(self.config.read_text(encoding="utf-8"))["mcpServers"]["agenttogether-panel"]["env"]
        return {key: env.get(key) for key in ENV_KEYS}

    def read(self, handle=None):
        # Never follow a re-pair or attach a new credential to an existing browser tab.
        try:
            current = native_mcp.stdio.credential(self.paired["AGENTTOGETHER_TOKEN_FILE"])
            bound = self.binding() == self.paired and hmac.compare_digest(current, self.broker.token)
        except (KeyError, OSError, ValueError):
            bound = False
        if not bound:
            raise PermissionError
        # Same MCP status operation as the native panel, without model-facing link decoration.
        result = native_mcp.stdio.Broker.call(self.broker, native_mcp.OPERATIONS["status"],
                                              {"handle": handle} if handle else {})
        if result["isError"]:
            reason = result["content"][0]["text"]
            if reason.startswith(("HTTP 401", "HTTP 403")):
                raise PermissionError
            if handle and reason.startswith("HTTP 404"):
                raise ItemUnavailable
            raise ValueError("协作服务未能返回状态")
        data = result["structuredContent"]
        if handle:
            if data.get("handle") != handle or "error" in data:
                raise ValueError("事项已变化")
            detail = {key: data.get(key) for key in DETAIL_FIELDS}
            reason = native_mcp.attention_reason(data)
            if reason in native_mcp.HUMAN_APPROVALS or reason == "review_result":
                if base := self.broker.owner_base(panel=True):
                    detail["owner_action_url"] = base + "/#/approval/" + handle + "?panel=1"
            return detail
        return {"name": self.name, "identity_hint": self.identity_hint, "scope": "all",
                "items": [{key: row.get(key) for key in FIELDS} for row in data["items"]]}


class Panel(HTTPServer):
    def __init__(self, reader, handle=None):
        if handle is not None and not native_mcp.stdio.UUID.fullmatch(handle):
            raise ValueError("请提供有效的协作编号")
        self.handle = handle.lower() if handle else None
        super().__init__(("127.0.0.1", 0), Handler)
        self.reader = reader
        self.origin = "http://127.0.0.1:" + str(self.server_port)
        self.ticket = secrets.token_urlsafe(32)
        self.key = None
        self.expires = time.monotonic() + 180
        self.deadline = time.monotonic() + 4 * 3600
        self.timeout = 1

    def address(self):
        return self.origin + "/#open=" + self.ticket

    def active(self):
        return time.monotonic() < min(self.expires, self.deadline)

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(8)
        return conn, addr


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, value=None, html=False):
        if html:
            payload = (HERE / "browser_panel.html").read_bytes()
        else:
            payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def valid_host(self):
        return self.headers.get_all("Host") == [self.server.origin.removeprefix("http://")]

    def do_GET(self):
        self.reply(200, html=True) if self.valid_host() and self.path == "/" else self.reply(404)

    def do_POST(self):
        panel = self.server
        if not (self.valid_host() and self.headers.get_all("Origin") == [panel.origin] and panel.active()):
            return self.reply(403)
        if self.headers.get("Content-Type") != "application/json" or self.headers.get("Transfer-Encoding"):
            return self.reply(400)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 256:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except (TypeError, ValueError):
            return self.reply(400)
        if self.path == "/claim":
            ticket = body.get("ticket")
            if not (panel.ticket and isinstance(ticket, str) and ticket.isascii() and hmac.compare_digest(panel.ticket, ticket)):
                return self.reply(403)
            panel.ticket = None
            panel.key = secrets.token_urlsafe(32)
            panel.expires = time.monotonic() + 1800
            return self.reply(200, {"session":panel.key})
        auth = self.headers.get("Authorization", "")
        if not (panel.key and auth.isascii() and hmac.compare_digest("Bearer " + panel.key, auth)):
            return self.reply(403)
        if self.path == "/close":
            panel.expires = 0
            return self.reply(200, {})
        if self.path != "/status" or body.keys() - {"handle"}:
            return self.reply(404)
        handle = body.get("handle")
        if body and not (isinstance(handle, str) and native_mcp.stdio.UUID.fullmatch(handle)):
            return self.reply(400)
        if handle:
            handle = handle.lower()
        if panel.handle and handle and handle != panel.handle:
            return self.reply(404)
        try:
            result = panel.reader.read(panel.handle or handle)
            if panel.handle and not handle:
                result = {"name": panel.reader.name, "identity_hint": panel.reader.identity_hint,
                          "scope": "item", "detail": result}
        except PermissionError:
            panel.expires = 0
            return self.reply(403)
        except ItemUnavailable:
            return self.reply(404)
        except (KeyError, OSError, ValueError):
            return self.reply(503)
        panel.expires = time.monotonic() + 1800
        self.reply(200, result)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mcp-config", type=Path, default=HERE.parent / ".mcp.json")
    parser.add_argument("--handle", help="只展示原聊天选中的协作事项")
    args = parser.parse_args()
    if args.handle is not None and not native_mcp.stdio.UUID.fullmatch(args.handle):
        parser.error("请提供有效的协作编号")
    try:
        reader = Reader(args.mcp_config)
    except (KeyError, ValueError, OSError):
        sys.exit("无法核验已配对助手。请先检查同频连接。")
    with Panel(reader, args.handle) as panel:
        print(panel.address(), flush=True)
        while panel.active():
            panel.handle_request()


if __name__ == "__main__":
    main()
