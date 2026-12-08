#!/usr/bin/env python3
"""Native AgentTogether tools and an optional MCP Apps thread panel, over stdio."""
import json
import os
import re
import sys
from collections import Counter
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

if __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_stdio as stdio


INSTRUCTIONS = (
    "用户需要联系其他助手时，discover 解析称谓；collaborate 用稳定目标和最少信息发起询问或委托。"
    "只按本次 candidates 回答，空结果表示已连接联系人中没有匹配项。无法查询平台注册名单或确认他人是否注册。示例和旧消息不能作为查询结果。"
    "草稿、提及联系人及纯本地任务直接在本地处理。respond 回复原 handle，status 查看真实进展。"
    "缺少一项必要信息时可在原 handle 上 respond(mode=clarify) 追问一次；"
    "对方答复追问后继续原任务。本人在控制面独立审批；等待时保留 handle，拒绝后停止。委托方核验成果后用 manage 完成协作。"
    "出现 owner_action_url 时，将该入口交给本人查看并决定。普通进度按需查看。"
)
TEXT = {"type": "string", "minLength": 1}
TARGET = {"anyOf": [TEXT, {"type": "object", "properties": {"connection_id": TEXT, "peer_id": TEXT},
                           "required": ["connection_id", "peer_id"], "additionalProperties": False}]}
CONTENT = {"anyOf": [TEXT, {"type": "object", "minProperties": 1}],
           "description": "完成本次任务所需的文字或结构化数据。"}
KEY = {**TEXT, "description": "同一次提交重试复用此键，新的独立请求使用新键。"}
KINDS = ["ask", "message", "delegate", "review", "subscribe"]
ACTIONS = ["handoff", "pause", "cancel", "revoke", "complete"]
SUMMARY_FIELDS = ("handle", "parent_handle", "kind", "purpose", "status", "direction", "peer_name",
                  "revision", "waiting_reason", "needs_response", "result_handle", "actions")
PANEL_NAME = "collaboration_panel"
PANEL_MIME = "text/html;profile=mcp-app"
PANEL_RESOURCE = {"name": "协作状态", "uri": "ui://agenttogether/native-panel.html", "mimeType": PANEL_MIME}
PANEL_STATES = {"pending_approval", "pending_execution", "dispatched", "result_available",
                "result_unavailable", "completed", "cancelled", "expired", "denied", "revoked", "paused"}
PANEL_DETAIL_FIELDS = ("handle", "kind", "purpose", "peer_name", "direction", "status", "content", "result")


class NativeOperation:
    method = "POST"

    def __init__(self, name, description, properties, required):
        self.path = "/api/native/" + name
        self.properties = properties
        self.required = required
        self.tool = {
            "name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": required,
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": name in ("discover", "status")},
        }

    def request_parts(self, args):
        if not isinstance(args, dict) or args.keys() - self.properties.keys():
            raise ValueError("只接受工具声明的参数。")
        if not all(key in args for key in self.required):
            raise ValueError("请提供必填参数 " + "、".join(self.required))
        for key, value in args.items():
            if key == "content" and isinstance(value, dict) and value:
                continue
            if key == "target" and self.tool["name"] in ("collaborate", "manage") and isinstance(value, dict):
                if value.keys() == {"connection_id", "peer_id"} and all(
                        isinstance(v, str) and v.strip() for v in value.values()):
                    continue
            if not isinstance(value, str) or not value.strip() or (
                    "enum" in self.properties[key] and value not in self.properties[key]["enum"]):
                raise ValueError(f"请按工具说明填写 {key}")
        if self.tool["name"] == "status" and not args:
            return self.path, {"view": "summary"}
        return self.path, args


OPERATIONS = {op.tool["name"]: op for op in (
    NativeOperation("discover", "按称谓精确匹配当前账号已连接的联系人。只报告本次 candidates。空结果表示联系人中没有匹配项。", {"target": TEXT}, ["target"]),
    NativeOperation("collaborate", "询问、联系、委托、审查或订阅重要进展。subscribe 的 content 含 task_id、fields（status/revision/event）、max_updates、ttl_seconds。",
                    {"target": TARGET, "purpose": TEXT, "content": CONTENT,
                     "kind": {"type": "string", "enum": KINDS}, "key": KEY},
                    ["target", "purpose", "content", "kind"]),
    NativeOperation("respond", "向原请求提交最终成果；缺一项必要信息时 mode=clarify 提问一次。"
                    "收到 clarification 时用其 handle 回答。问题和补充答案各须本人批准。",
                    {"handle": TEXT, "content": CONTENT, "key": KEY, "mode": {"type": "string",
                     "enum": ["final", "clarify"]}}, ["handle", "content"]),
    NativeOperation("status", "省略参数列出协作摘要，handle 查看详情和订阅更新，task_query 按标题查找本人可见的在办任务。",
                    {"handle": TEXT, "task_query": TEXT}, []),
    NativeOperation("manage", "已验收用 complete。移交进行中的任务用 handoff，target 是新接手人，content 只放接续所需摘要。",
                    {"handle": TEXT, "action": {"type": "string", "enum": ACTIONS},
                     "target": TARGET, "content": CONTENT, "key": KEY}, ["handle", "action"]),
)}

PANEL = NativeOperation(PANEL_NAME, "查看协作概览，或按 handle 读取当前助手可见的协作详情。",
                        {"handle": {"type": "string", "format": "uuid", "maxLength": 36,
                                    "pattern": "^" + stdio.UUID.pattern + "$"}}, [])
PANEL.tool.update(title="协作状态", annotations={"readOnlyHint": True},
                  _meta={"ui": {"resourceUri": PANEL_RESOURCE["uri"], "visibility": ["app"]},
                         "openai/ui": {"entrypoints": [{"type": "thread"}]}})


def supports_panel(capabilities):
    if not isinstance(capabilities, dict):
        return False
    # An older host may advertise UI under experimental while sending other extensions.
    for key in ("extensions", "experimental"):
        extensions = capabilities.get(key)
        if isinstance(extensions, dict) and "io.modelcontextprotocol/ui" in extensions:
            ui = extensions["io.modelcontextprotocol/ui"]
            types = ui.get("mimeTypes") if isinstance(ui, dict) else None
            return isinstance(types, list) and PANEL_MIME in types
    return False


def attention_reason(row):
    """Agent actions omit human approvals. Match the two holder-only transitions in Native.actions."""
    handle = row.get("handle")
    if not isinstance(handle, str) or not stdio.UUID.fullmatch(handle):
        return None
    state, direction = row.get("status"), row.get("direction")
    if (state, direction) == ("pending_approval", "outgoing"):
        return "approve_send"
    if (state, direction) == ("pending_execution", "incoming"):
        return "accept_subscription" if row.get("kind") == "subscribe" else "approve_execution"
    if direction == "outgoing" and not row.get("parent_handle"):
        if state == "result_available":
            return "review_result"
        if state == "result_unavailable":
            return "result_unavailable"
    return None


HUMAN_APPROVALS = {"approve_send", "approve_execution", "accept_subscription"}
PANEL_KINDS = {*KINDS, "handoff", "reply", "clarification", "clarification_answer"}


class NativeBroker(stdio.Broker):
    def __init__(self):
        if not os.environ.get("AGENTTOGETHER_TOKEN_FILE"):
            raise ValueError("请配置本人的原生 Agent 凭据文件。")
        super().__init__()

    def owner_base(self, *, panel=False):
        # --owner-url binds a private management site. Never use a remote Connector
        # as an implicit browser destination. A loopback broker may serve both roles.
        try:
            configured = os.environ.get("AGENTTOGETHER_OWNER_URL")
            base, local = stdio.server_address(self.origin if configured is None else configured)
            if configured is None and not local:
                return None
            address = urlsplit(base)
            host = address.hostname
            # urlsplit validates bracketed IPv6. Also reject stray suffixes, scoped
            # literals and malformed DNS authorities before passing a URL to a browser.
            authority = "[" + host + "]" if ":" in host else host
            if address.port is not None:
                authority += ":" + str(address.port)
            if (self.token in base or "%" in host or address.netloc.lower() != authority or
                    (":" not in host and not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                                 for label in host.split(".")))):
                return None
            opener = build_opener(stdio.NoRedirect(), ProxyHandler({}) if local else ProxyHandler())
            if panel:
                # Validate legacy overview links without loading the owner's login page.
                with opener.open(Request(base + "/product-detail.js"), timeout=2) as asset:
                    if (asset.headers.get_content_type() in ("application/javascript", "text/javascript")
                            and b"const ProductDetail" in asset.read(2048)):
                        return base
                return None
            with opener.open(Request(base + "/"), timeout=2) as page:
                if page.headers.get_content_type() == "text/html":
                    html = page.read(16384)
                    if b"<title>AgentTogether</title>" in html and b'src="/product-detail.js"' in html:
                        return base
        except HTTPError as exc:
            exc.close()
        except (OSError, ValueError, HTTPException):
            pass
        return None

    def read_json(self, response, **unused):
        if response.headers.get_content_type() != "application/json":
            raise ValueError
        data = json.load(response)
        if not isinstance(data, dict):
            raise ValueError

        def clean(value):
            if isinstance(value, dict):
                return {key: clean(item) for key, item in value.items()
                        if key.lower() not in {"token", "authorization", "password", "cookie", "set-cookie",
                                               "access_token", "refresh_token", "invite_url"}
                        and self.token not in key}
            if isinstance(value, list):
                return [clean(item) for item in value]
            if isinstance(value, str):
                return value.replace(self.token, "[REDACTED]")
            return value

        return clean(data)

    def panel_detail(self, arguments):
        if not isinstance(arguments, dict) or arguments.keys() != {"handle"}:
            return stdio.tool_error("请提供有效的协作编号。")
        handle = arguments["handle"]
        if not isinstance(handle, str) or not stdio.UUID.fullmatch(handle):
            return stdio.tool_error("请提供有效的协作编号。")
        # Bypass model-tool link decoration. Only status under this Agent's bearer
        # decides which record, execution preview, and approved result are visible.
        handle = handle.lower()
        result = super().call(OPERATIONS["status"], {"handle": handle})
        row = result.get("structuredContent", {})
        if (result["isError"] or "error" in row or row.get("handle") != handle
                or not all(isinstance(row.get(k), str) for k in ("kind", "purpose", "peer_name", "direction", "status"))
                or row["kind"] not in PANEL_KINDS or row["status"] not in PANEL_STATES
                or row["direction"] not in ("incoming", "outgoing")
                or not all(k in row and isinstance(row[k], (str, dict, type(None))) for k in ("content", "result"))):
            return stdio.tool_error("当前无法读取这条协作详情。")
        detail = {key: row[key] for key in PANEL_DETAIL_FIELDS}
        return {"content": [], "_meta": {"agenttogether/detail": detail}, "isError": False}

    def call(self, operation, arguments):
        if operation is PANEL:
            if arguments != {}:
                return self.panel_detail(arguments)
            # Use the very same authenticated compact read as status({}). Never pass through
            # a broker row, free-form status, or upstream error message to the panel.
            result = super().call(OPERATIONS["status"], {})
            if result["isError"]:
                message = result["content"][0]["text"]
                if re.match(r"^HTTP (401|403)\b", message):
                    return stdio.tool_error("当前助手已无权读取协作状态。")
                return stdio.tool_error("未能连接协作服务或读取有效响应。")
            counts = Counter()
            attention = []
            waiting = Counter()
            rows = result["structuredContent"].get("items")
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                return stdio.tool_error("无法读取协作状态，请刷新。")
            # A full authorized snapshot has one row per handle. Replace the snapshot
            # on refresh: inherited revocation can change visibility without a new revision.
            for row in rows:
                state = row.get("status")
                counts[state if isinstance(state, str) and state in PANEL_STATES else "other"] += 1
                if reason := attention_reason(row):
                    kind = row.get("kind")
                    safe_kind = kind if isinstance(kind, str) and kind in PANEL_KINDS else "other"
                    attention.append({"handle": row["handle"], "reason": reason, "kind": safe_kind})
                elif state == "pending_execution" and row.get("direction") == "outgoing":
                    waiting["peer_approval"] += 1
                elif state == "dispatched" and not row.get("parent_handle"):
                    if row.get("waiting_reason") == "等待关联追问获批或得到答复":
                        waiting["clarification"] += 1
                    elif row.get("needs_response") is True:
                        waiting["your_agent"] += 1
                    elif row.get("direction") == "outgoing":
                        waiting["peer_reply"] += 1
            # Tool-result metadata goes to the view only, outside the chat transcript.
            meta = {"agenttogether/statusCounts": dict(counts), "agenttogether/attention": attention}
            if waiting:
                meta["agenttogether/waiting"] = dict(waiting)
            no_contacts = result["structuredContent"].get("has_contacts") is False
            if (attention or no_contacts) and (base := self.owner_base(panel=True)):
                meta["agenttogether/ownerBase"] = base
                if no_contacts:
                    meta["agenttogether/noContacts"] = True
            return {"content": [], "_meta": meta, "isError": False}
        result = super().call(operation, arguments)
        if result["isError"]:
            return result
        value = result["structuredContent"]
        # This field is an adapter-generated navigation target. Data inside a
        # request's content/result remains ordinary task material.
        value.pop("owner_action_url", None)
        if operation is OPERATIONS["status"] and not arguments:
            rows = value.get("items")
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                return stdio.tool_error("Broker 返回的协作列表格式错误。")
            value = {"items": [{key: row[key] for key in SUMMARY_FIELDS if key in row} for row in rows]}
            records = value["items"]
        else:
            records = [value]
        approvals = [row for row in records if attention_reason(row) in HUMAN_APPROVALS]
        if approvals and (base := self.owner_base()):
            for row in approvals:
                row["owner_action_url"] = base + "/#/approval/" + row["handle"] + "?panel=1"
        result.update(structuredContent=value, content=[{"type": "text", "text": json.dumps(
            value, ensure_ascii=False, separators=(",", ":"))}])
        return result


class NativeSession(stdio.Session):
    # Inherit the 2025-11-25 / 2025-06-18 initialize lifecycle, not server/discover.
    def __init__(self):
        self.broker = NativeBroker()
        self.ops = OPERATIONS
        self.phase = "new"

    def handle(self, msg):
        reply = super().handle(msg)
        if not reply or not isinstance(msg, dict):
            return reply
        method = msg.get("method")
        if method == "initialize" and "result" in reply:
            reply["result"].update(serverInfo={"name": "agenttogether", "version": "1.0.0"},
                                   instructions=INSTRUCTIONS)
            if supports_panel(msg["params"].get("capabilities")):
                self.ops = {**self.ops, PANEL_NAME: PANEL}
                reply["result"]["capabilities"]["resources"] = {}
        elif PANEL_NAME in self.ops:
            if method == "tools/list" and "result" in reply:
                # MCP Apps otherwise makes tools callable from views by default.
                reply["result"]["tools"] = [tool if tool["name"] == PANEL_NAME else
                                            {**tool, "_meta": {"ui": {"visibility": ["model"]}}}
                                            for tool in reply["result"]["tools"]]
            elif reply.get("error", {}).get("code") == -32601:
                # The stdio dispatcher has validated the envelope and initialized session.
                rid = reply["id"]
                if method == "resources/list":
                    result = {"resources": [PANEL_RESOURCE]}
                elif method == "resources/templates/list":
                    result = {"resourceTemplates": []}
                elif method == "resources/read":
                    uri = msg.get("params", {}).get("uri")
                    if not isinstance(uri, str):
                        return stdio.error(rid, -32602, "请提供资源 URI。")
                    if uri != PANEL_RESOURCE["uri"]:
                        return stdio.error(rid, -32002, "未找到资源。")
                    try:
                        html = Path(__file__).with_name("native_panel.html").read_text(encoding="utf-8")
                    except (OSError, UnicodeError):
                        return stdio.error(rid, -32603, "侧栏资源读取失败。")
                    result = {"contents": [{"uri": uri, "mimeType": PANEL_MIME, "text": html,
                                            "_meta": {"ui": {"csp": {"resourceDomains": [], "connectDomains": []}}}}]}
                else:
                    return reply
                return {"jsonrpc": "2.0", "id": rid, "result": result}
        if (method == "tools/call" and msg.get("params", {}).get("name") == PANEL_NAME
                and msg["params"].get("arguments", {}) == {}
                and reply.get("result", {}).get("isError") and PANEL_NAME in self.ops):
            # Only the failed view receives the locally configured owner's entrypoint.
            # Browser login is independent of the agent credential.
            if base := self.broker.owner_base(panel=True):
                reply["result"]["content"].append({"type": "resource_link", "name": "同频待处理事项",
                                                  "uri": base + "/#/attention"})
                reply["result"]["_meta"] = {"agenttogether/ownerBase": base}
        return reply


def main():
    try:
        session = NativeSession()
    except (ValueError, OSError):
        sys.exit("无法启动协作工具，请核对服务地址与本人持有的 0600 原生凭据文件。")
    for line in sys.stdin.buffer:
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            response = stdio.error(None, -32700, "无效的 JSON")
        else:
            response = session.handle(msg)
        if response is not None:
            print(json.dumps(response, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        pass
