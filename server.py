#!/usr/bin/env python3
"""AgentTogether local preview. A reverse proxy may terminate HTTPS for a private pilot."""
import argparse
import json
import mimetypes
import os
import re
import sys
import threading
import time
from collections import defaultdict, deque
from contextlib import closing
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import devices
import native_claims
import native_usage
import relay
from native import Native
from storage import Problem, Service, connect, digest, init_db, now, uid
from tasks import Tasks

ROOT = Path(__file__).resolve().parent
MAX_BODY = 32_768
UUID_PATH = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
CONNECTION_ROUTE = re.compile(rf"/api/connections(?:/(invites|accept|resolve|send|{UUID_PATH}))?")
TASK_ROUTE = re.compile(rf"/api/tasks(?:/({UUID_PATH})(?:/(actions|budget|handoff|revoke|events|checkpoint|artifacts(?:/{UUID_PATH})?))?)?")
INVITE_CARD = "/connection-invite.html"
NATIVE_ROUTE = re.compile(r"/api/native/(discover|collaborate|respond|status|manage|result-probe)")


class Limiter:
    def __init__(self):
        self.entries = defaultdict(deque)
        self.lock = threading.Lock()
        self.sweep_at = 0.0

    def check(self, key, limit):
        now = time.monotonic()
        with self.lock:
            if now >= self.sweep_at:
                self.entries = defaultdict(deque, {k: v for k, v in self.entries.items() if v and v[-1] > now - 60})
                self.sweep_at = now + 60
            queue = self.entries[key]
            while queue and queue[0] <= now - 60:
                queue.popleft()
            if len(queue) >= limit:
                raise Problem(429, "请求过于频繁，请稍后再试")
            queue.append(now)


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentTogether/0.1"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, fmt, *args):
        # Request paths may contain invitation codes. Only status and method are logged.
        pass

    def reply(self, status, body, content_type="application/json; charset=utf-8", *, cookie=None, request_id=None, attachment=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        if request_id:
            self.send_header("X-AgentTogether-Request-Id", request_id)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        print(f"{self.command} {status}", file=sys.stderr, flush=True)

    def body(self):
        if self.headers.get("Transfer-Encoding"):
            raise Problem(400, "请按 JSON 长度发送请求")
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            raise Problem(400, "请求长度无效") from None
        if size < 0 or size > MAX_BODY:
            raise Problem(413, "请求内容过大")
        if self.headers.get("Origin"):
            origin = self.headers["Origin"]
            rejected = (origin != self.server.public_url if self.server.management else
                        origin != self.server.public_url and origin not in self.server.local_origins)
            if rejected:
                raise Problem(403, "请从本服务页面提交")
        if size and self.headers.get_content_type() != "application/json":
            raise Problem(415, "请使用 JSON 提交")
        if not size:
            return {}
        try:
            data = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, RecursionError):
            raise Problem(400, "JSON 内容无效") from None
        if not isinstance(data, dict):
            raise Problem(400, "请求应为 JSON 对象")
        try:
            json.dumps(data, ensure_ascii=False).encode()
        except UnicodeEncodeError:
            raise Problem(400, "文字编码无效") from None
        return data

    def session_key(self, name="at_session"):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        return jar[name].value if name in jar else None

    def dispatch(self, s, path, query, data):
        method = self.command
        for action in ("register", "login", "demo"):
            if path == f"/api/{action}" and method == "POST":
                if action == "demo" and self.server.management:
                    raise Problem(404, "此服务未启用示例账号")
                if self.headers.get("Authorization"):
                    raise Problem(403, "请在网页使用个人账号")
                self.server.limiter.check((self.client_address[0], action), 20)
                return s.demo() if action == "demo" else getattr(s, action)(data)
        invite = re.fullmatch(r"/api/invites/([\w-]+)", path)
        if invite and method == "GET":
            row = s.invite_row(invite[1])
            return {k: row[k] for k in ("name", "kind", "inviter")}
        header = self.headers.get("Authorization")
        bearer = None
        if header is not None:
            scheme, _, token = header.partition(" ")
            if scheme.lower() != "bearer" or not token or len(token) > 256:
                raise Problem(401, "请检查接入凭据")
            bearer = token
        if path.startswith("/api/device/"):
            if path == "/api/device/redeem":
                self.server.limiter.check((self.client_address[0], "pair"), 30)
            return devices.device_request(s, method, path, bearer, query, data)
        if path.startswith("/api/plugin-connect/"):
            if method != "POST":
                raise Problem(405, "请用 POST 提交配对操作")
            action = path.removeprefix("/api/plugin-connect/")
            if bearer is not None:
                raise Problem(403, "插件配对需要独立的本人确认")
            if action in ("start", "ready", "exchange", "cancel", "receipt", "retire"):
                if self.headers.get("Origin") or self.headers.get("Cookie"):
                    raise Problem(403, "请在启动配对的终端完成此操作")
                if action in ("receipt", "retire"):
                    return devices.plugin_receipt(s, data, retire=action == "retire")
                if action != "start":
                    return devices.exchange_plugin_pairing(s, data, action)
                self.server.limiter.check((self.client_address[0], "plugin-start"), 20)
                server = self.server.plugin_connector_url or self.server.public_url or "http://" + self.headers["Host"]
                return devices.start_plugin_pairing(s, data, server)
            if action == "login":
                self.server.limiter.check((self.client_address[0], "login"), 20)
                return devices.plugin_login(s, data)
            if action in ("review", "approve", "deny"):
                pairing = data.get("pairing")
                if not isinstance(pairing, str) or not re.fullmatch(r"[0-9a-f]{32}", pairing):
                    raise Problem(400, "配对链接格式无效")
                devices.plugin_reviewer(s, pairing, self.session_key("at_plugin_" + pairing), self.session_key())
                if action == "approve":
                    self.server.limiter.check((s.owner, "plugin-approve"), 20)
                return devices.review_plugin_pairing(s, action, data)
            raise Problem(404, "未知配对操作")
        session = self.session_key()
        s.authenticate(bearer, session)
        if path == "/api/product/attention" and method == "GET":
            return relay.attention(s)
        if path == "/api/product/agents" and method == "GET":
            s.human()
            return devices.agents(s)
        if path == "/api/devices" or path.startswith("/api/devices/"):
            s.human()
            installation = re.fullmatch(rf"/api/devices/({UUID_PATH})/installations", path)
            if installation and method == "POST":
                return devices.authorize_installation(s, installation[1], data)
            revoke_install = re.fullmatch(rf"/api/devices/({UUID_PATH})/installations/([0-9a-fA-F]{{32}})/revoke", path)
            if revoke_install and method == "POST":
                return devices.revoke_installation(s, revoke_install[1], revoke_install[2], data)
            if path == "/api/devices" and method == "GET":
                return {"devices": s.all(f"SELECT {devices.FIELDS} FROM product_devices WHERE owner=? ORDER BY paired_at", s.owner)}
            if path == "/api/devices/pair" and method == "POST":
                return devices.issue(s, data)
            if method == "DELETE" and re.fullmatch(rf"/api/devices/{UUID_PATH}", path):
                return devices.revoke(s, path.rsplit("/", 1)[1])
            raise Problem(404, "未知设备设置")
        if path in ("/api/native/claim", "/api/native/release"):
            if not s.native:
                raise Problem(403, "需要原生协作身份")
            if method != "POST":
                raise Problem(405, "请用 POST 提交")
            operation = native_claims.claim if path.endswith("claim") else native_claims.release
            return operation(Native(s), data)
        if path == "/api/native/usage":
            if method != "POST":
                raise Problem(405, "请用 POST 提交用量")
            return native_usage.report(s, data)
        if path == "/api/relay/native/activity":
            if method != "GET":
                raise Problem(405, "请用 GET 查看本人记录")
            return native_usage.activity(s, query)
        native_route = NATIVE_ROUTE.fullmatch(path)
        if native_route:
            if not s.native:
                raise Problem(403, "此入口需要原生协作专用凭据")
            if method != "POST":
                raise Problem(405, "请用 POST 提交协作请求")
            return getattr(Native(s), native_route[1].replace("-", "_"))(data)
        if s.native:
            if path == "/api/whoami" and method == "GET":
                return dict(agent_id=s.agent["id"], owner_id=s.owner, name=s.agent["name"],
                            permissions=devices.NATIVE_PERMISSIONS)
            raise Problem(403, "此凭据仅可使用原生协作入口")
        if path == "/api/relay/native" and method == "GET":
            s.human()
            return Native(s).overview()
        approval = re.fullmatch(rf"/api/relay/native/items/({UUID_PATH})", path)
        if approval:
            s.human()
            if method != "GET":
                raise Problem(405, "请用 GET 查看审批详情")
            return Native(s).item_detail(approval[1].lower())
        if path == "/api/relay/native/decision" and method == "POST":
            s.human()
            return Native(s).decision(data)
        if path == "/api/relay/native/credential" and method in ("POST", "DELETE"):
            return s.native_credential(data, revoke=method == "DELETE")
        if path == "/api/relay" and method == "GET":
            return relay.overview(s, query.get("connection_id", [None])[0])
        if path == "/api/relay/send" and method == "POST":
            return relay.send(s, data)
        human_action = re.fullmatch(rf"/api/relay/tasks/({UUID_PATH})/actions", path)
        if human_action and method == "POST":
            return relay.apply_owner_action(s, human_action[1], data)
        view_task = re.fullmatch(rf"/api/relay/tasks/({UUID_PATH})(?:/artifacts/({UUID_PATH}))?", path)
        if view_task and method == "GET":
            if view_task[2]:
                return relay.read_artifact(s, view_task[1], view_task[2])
            return relay.task_detail(s, view_task[1])
        if path.startswith("/api/relay/native/setup/"):
            s.human()
            setup = path.removeprefix("/api/relay/native/setup/")
            if setup == "profile" and method == "GET":
                actor = s.one("SELECT id,name,hash IS NOT NULL AS active FROM native_credentials WHERE owner=?", s.owner)
                return {"agent": dict(actor) if actor else None, **s.connections()}
            if setup == "invite" and method == "POST":
                return s.connection_invite(data)
            if setup == "preview" and method == "POST":
                code = data.get("code")
                if not isinstance(code, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", code):
                    raise Problem(400, "请填写完整的联系人邀请码")
                row = s.one("""SELECT u.name,u.username FROM connections c JOIN users u ON u.id=c.inviter_id
                               WHERE c.invite_hash=? AND c.expires>? AND c.acceptor_id IS NULL
                               AND c.inviter_id!=?""", digest(code), time.time(), s.owner)
                if not row:
                    raise Problem(404, "邀请已失效或属于自己")
                return dict(row)
            if setup == "accept" and method == "POST":
                return s.accept_connection(data)
            if setup == "disconnect" and method == "POST":
                return s.revoke_connection(data.get("connection_id", ""))
            raise Problem(404, "找不到这项连接设置")
        if path == "/api/me" and method == "GET":
            s.human()
            return s.me()
        if path == "/api/logout" and method == "POST":
            s.human()
            s.run("DELETE FROM sessions WHERE hash=?", digest(session))
            s.clear_session = True
            return {"ok": True}
        if path == "/api/account" and method == "DELETE":
            return s.delete_account(data)
        if path == "/api/agent":
            s.human()
            if method == "POST":
                return s.set_agent(data)
            if method == "DELETE":
                s.run("UPDATE agents SET hash=NULL,revoked_at=? WHERE owner=? AND hash IS NOT NULL", now(), s.owner)
                return {"ok": True}
        if path == "/api/whoami" and method == "GET":
            if query.get("scope") == ["native"]:
                raise Problem(403, "此验证需要原生协作凭据")
            if not s.agent:
                raise Problem(403, "请用独立的 Agent 凭据验证身份")
            return dict(agent_id=s.agent["id"], owner_id=s.owner, name=s.agent["name"], spaces=s.spaces(),
                        permissions=["spaces:read", "messages:read", "messages:write", "plan:read", "plan:propose",
                                     "connections:read", "connections:write", "tasks:read", "tasks:write"])
        task = TASK_ROUTE.fullmatch(path)
        if task:
            tasks = Tasks(s)
            task_id, action = task.groups()
            if task_id is None:
                if method == "GET":
                    return tasks.list()
                if method == "POST":
                    return tasks.create(data)
            elif action is None:
                if method == "GET":
                    return tasks.get(task_id)
                if method == "PATCH":
                    return tasks.update(task_id, data)
            elif action == "events" and method == "GET":
                return tasks.events(task_id, query)
            elif action == "checkpoint" and method == "GET":
                return tasks.checkpoint(task_id, parse_qs(urlsplit(self.path).query, keep_blank_values=True))
            elif action == "actions" and method == "POST":
                return tasks.owner_action(task_id, data)
            elif action == "budget" and method == "POST":
                return tasks.claim_budget(task_id, data)
            elif action == "handoff" and method == "POST":
                return tasks.handoff(task_id, data)
            elif action == "revoke" and method == "POST":
                return tasks.revoke(task_id, data)
            elif action == "artifacts":
                if method == "GET":
                    return tasks.artifacts(task_id)
                if method == "POST":
                    return tasks.add_artifact(task_id, data)
            elif action.startswith("artifacts/") and method == "GET":
                return tasks.artifact(task_id, action.split("/")[1])
            raise Problem(405, "此 Task 接口不支持该请求方法")
        connection = CONNECTION_ROUTE.fullmatch(path)
        if connection:
            if not s.agent:
                raise Problem(403, "请使用独立的 Agent 凭据操作连接")
            action = connection[1]
            if method == "GET" and action is None:
                return s.connections()
            if method == "GET" and action == "resolve":
                aliases = query.get("alias", [])
                if len(aliases) != 1:
                    raise Problem(400, "请提供一个连接别名")
                return s.resolve_connection({"alias": aliases[0]})
            if method == "POST" and action == "invites":
                invite = s.connection_invite(data)
                base = self.server.public_base or "http://" + self.headers["Host"]
                return dict(invite, invite_url=base + INVITE_CARD + "#" + invite["code"])
            if method == "POST" and action == "accept":
                if "invite_url" in data:
                    base = self.server.public_base or "http://" + self.headers["Host"]
                    url = data["invite_url"]
                    prefix = base + INVITE_CARD + "#"
                    if ("code" in data or not isinstance(url, str) or not url.startswith(prefix)
                            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", url[len(prefix):])):
                        raise Problem(400, "请单独提供当前服务的完整连接邀请链接")
                    return s.accept_connection(dict(data, code=url[len(prefix):]), allow_retry=False)
                return s.accept_connection(data)
            if method == "POST" and action == "send":
                return s.send_connection(data)
            if method == "DELETE" and action and re.fullmatch(UUID_PATH, action):
                return s.revoke_connection(action.lower())
            raise Problem(405, "此连接接口不支持该请求方法")
        if path == "/api/inbox" and method == "GET":
            return s.inbox(query.get("cursor", [None])[0])
        message = re.fullmatch(rf"/api/messages/({UUID_PATH})", path)
        if message and method == "GET":
            return s.message(message[1])
        ack = re.fullmatch(r"/api/messages/([\w-]+)/(ack|processed)", path)
        if ack and method == "POST":
            return s.ack(ack[1], processed=ack[2] == "processed")
        if path == "/api/join" and method == "POST":
            return s.join(data)
        if path == "/api/spaces":
            if method == "GET":
                return {"spaces": s.spaces()}
            if method == "POST":
                return s.create_space(data)
        match = re.fullmatch(r"/api/spaces/([\w-]+)(?:/(invites|leave|messages|plan)(?:/([\w-]+))?)?", path)
        if match:
            space_id, action, item_id = match.groups()
            s.space(space_id)
            if not action and method == "GET":
                return s.detail(space_id)
            if action == "invites" and not item_id:
                s.human()
                s.space(space_id, admin=True)
                if method == "POST":
                    return s.invite(space_id)
                if method == "DELETE":
                    s.run("DELETE FROM invites WHERE space=?", space_id)
                    return {"ok": True}
            if (action, method, item_id) == ("leave", "POST", None):
                return s.leave(space_id)
            if (action, method, item_id) == ("messages", "POST", None):
                return s.send(space_id, data)
            if action == "plan":
                if not item_id and method == "GET":
                    return {"items": s.items(space_id)}
                if (not item_id and method == "POST") or (item_id and method == "PATCH"):
                    return s.plan(space_id, data, item_id)
        raise Problem(404, "找不到这个操作")

    def static(self, path):
        if path == "/connector-info.json":
            base = self.server.plugin_connector_url or self.server.public_base or "http://" + self.headers["Host"]
            return self.reply(200, {"server": base, "openapi_url": base + "/openapi.json"})
        if path == "/agenttogether-mcp.pyz":
            name = "agenttogether-mcp.pyz"
            return self.reply(200, (ROOT / "web" / name).read_bytes(), "application/octet-stream", attachment=name)
        if path == "/robots.txt":
            return self.reply(200, b"User-agent: *\nDisallow: /api/invites/\nAllow: /openapi.json\n", "text/plain; charset=utf-8")
        if path == "/openapi.json":
            schema = json.loads((ROOT / "integration" / "openapi.json").read_text())
            schema["servers"] = [{"url": self.server.public_base or "/"}]
            return self.reply(200, schema)
        root = ROOT / "web"
        target = (root / (unquote(path).lstrip("/") or "index.html")).resolve()
        if not target.is_relative_to(root) or not target.is_file() or target.suffix.lower() not in {
                ".html", ".css", ".js", ".svg", ".png", ".webp", ".ico", ".woff2", ".jpg", ".jpeg"}:
            raise Problem(404, "页面不存在")
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if mime.startswith("text/") or mime == "application/javascript":
            mime += "; charset=utf-8"
        return self.reply(200, target.read_bytes(), mime)

    def handle_request(self):
        try:
            if self.headers.get("Host", "").lower() not in self.server.allowed_hosts:
                raise Problem(403, "服务地址不匹配")
            url = urlsplit(self.path)
            if self.server.public_url and not self.server.management:
                discovery = url.path in ("/openapi.json", "/robots.txt", INVITE_CARD, "/connection-invite.js") and self.command in ("GET", "HEAD")
                agent_route = url.path in ("/api/native/usage", "/api/native/claim", "/api/native/release") or NATIVE_ROUTE.fullmatch(url.path) or TASK_ROUTE.fullmatch(url.path) or CONNECTION_ROUTE.fullmatch(url.path) or re.fullmatch(
                    r"/api/(?:whoami|inbox|spaces(?:/[\w-]+(?:/messages|/plan(?:/[\w-]+)?)?)?|messages/[\w-]+(?:/(?:ack|processed))?)", url.path)
                if not discovery and not agent_route:
                    raise Problem(404, "此入口仅提供 Connector 接口")
                if agent_route and not self.headers.get("Authorization"):
                    raise Problem(401, "请提供个人 Agent 凭据")
            if not url.path.startswith("/api/"):
                if self.command not in ("GET", "HEAD"):
                    raise Problem(405, "此地址仅供读取")
                return self.static(url.path)
            self.server.limiter.check((self.client_address[0], "api"), 500)
            data = self.body() if self.command not in ("GET", "HEAD") else {}
            with closing(connect(self.server.db)) as con, con:
                con.execute("BEGIN IMMEDIATE")
                service = Service(con)
                # Only a known task operation can be stored. Omit invitation
                # codes, account routes, query strings, headers and arguments.
                if TASK_ROUTE.fullmatch(url.path) or re.fullmatch(
                        rf"/api/relay(?:/tasks/{UUID_PATH}(?:/actions|/artifacts/{UUID_PATH})?)?", url.path):
                    operation = re.sub(UUID_PATH, "{id}", url.path)
                    service.request_ref = (uid(), f"{self.command} {operation}")
                result = self.dispatch(service, url.path, parse_qs(url.query), data)
            if self.server.public_url and not self.server.management and service.agent:
                # Public pilot evidence contains operation metadata only.
                row = {"utc": now(), "agent_id": service.agent["id"], "method": self.command, "path": url.path}
                if isinstance(result, dict):
                    row.update({k: result[k] for k in ("id", "space_id", "reply_to", "revision") if k in result})
                print(json.dumps(row), file=sys.stderr, flush=True)
            cookie = None
            if service.new_session or service.clear_session:
                max_age = 0 if service.clear_session else 86400 * (1 if service.user["demo_group"] else 7)
                cookie = f"at_session={service.new_session or ''}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax"
                if url.path == "/api/plugin-connect/login":
                    cookie = (f"at_plugin_{data['pairing']}={service.new_session}; Path=/api/plugin-connect/; "
                              f"Max-Age={devices.PAIR_TTL}; HttpOnly; SameSite=Strict")
                if self.server.public_url:
                    cookie += "; Secure"
            self.reply(200, result, cookie=cookie, request_id=service.request_ref[0] if service.request_ref else None)
        except Problem as exc:
            self.reply(exc.status, {"error": str(exc)})
        except (TimeoutError, BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            print(f"internal error: {type(exc).__name__}", file=sys.stderr, flush=True)
            self.reply(500, {"error": "服务暂时无法完成请求"})

    do_GET = do_POST = do_PATCH = do_DELETE = do_HEAD = handle_request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", type=Path, default=ROOT / ".data/agenttogether.sqlite3")
    parser.add_argument("--public-url", default=os.getenv("AGENTTOGETHER_PUBLIC_URL", ""),
                        help="HTTPS origin of an authorized reverse proxy")
    parser.add_argument("--public-prefix", default="",
                        help="Public path stripped by the reverse proxy, such as /agenttogether")
    parser.add_argument("--management-origin", default="", help="Private management HTTPS origin behind an authenticated network or restricted gateway")
    parser.add_argument("--plugin-connector-url", help="Trusted MCP base for installations paired on this private broker")
    args = parser.parse_args()
    if args.plugin_connector_url:
        if args.public_url:
            parser.error("--plugin-connector-url belongs on the private management listener")
        from clients.agent import server_address
        try:
            args.plugin_connector_url, _ = server_address(args.plugin_connector_url)
        except ValueError as exc:
            parser.error(str(exc))
    if args.management_origin and (args.public_url or args.public_prefix):
        parser.error("use a separate origin for private management and the public connector")
    origin = (args.management_origin or args.public_url).rstrip("/")
    if origin and (not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?", origin)):
        parser.error("--public-url requires an HTTPS origin without a path")
    if args.public_prefix and (not origin or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", args.public_prefix)):
        parser.error("--public-prefix requires an HTTPS origin and a slash-prefixed path")
    os.umask(0o077)
    args.db.parent.mkdir(parents=True, exist_ok=True)
    init_db(args.db)
    native_usage.initialize(args.db)
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    port = httpd.server_port
    httpd.db, httpd.public_url, httpd.limiter = args.db, origin, Limiter()
    httpd.management = bool(args.management_origin)
    httpd.plugin_connector_url = args.plugin_connector_url
    httpd.public_base = origin + args.public_prefix
    httpd.local_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
    httpd.allowed_hosts = {urlsplit(x).netloc.lower() for x in httpd.local_origins}
    if origin:
        httpd.allowed_hosts.add(urlsplit(origin).netloc.lower())
    print(f"AgentTogether http://127.0.0.1:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
