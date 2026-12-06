"""Owner-approved native request/reply over the broker's stable connections.

Owner cookie: POST /api/relay/native/credential {name}, GET /api/relay/native,
GET /api/relay/native/items/{handle},
POST /api/relay/native/decision {handle,action,revision,digest,max_uses?,ttl_seconds?}.
Approval or denial requires the exact item revision and digest. Grant controls
require the grant revision. A stale preview receives HTTP 409 without delivery.
Native bearer: POST /api/native/{discover,collaborate,respond,status,manage}.
status {} lists visible items. Incoming dispatched requests with needs_response=true
are actionable; an incoming reply is a result, never another request to answer.
Approval commits delivery immediately. Each reply has a separate outgoing consent
and parent_handle. The initiator can confirm the original handle with 'complete'.

Each original request allows one clarification before its final reply. The recipient
calls respond {handle: original, mode: 'clarify', content: question}. This creates
a 'clarification' child, which needs its sender's one-time approval. The initiator
calls respond on that child's handle. The resulting 'clarification_answer' needs
its own sender's one-time approval. Delivery makes clarification_answer available
on the original item, increments its revision, and reactivates needs_response.
Delegation/review requires the receiving owner to approve execution first. Approved delegations use
Task versions and a content-addressed result reference under the same consent gate.
"""
import json
import time
from datetime import datetime, timezone

import native_scope
import native_subscription as subscriptions
import native_task_bridge as task_bridge

from storage import Problem, digest, field, now, uid


REQUEST_TTL = 86400
SCOPE_TTL = 7 * 86400
KINDS = ("ask", "message", "delegate", "review", "subscribe")
INTERMEDIATE = ("clarification", "clarification_answer")
TERMINAL = ("denied", "revoked", "expired", "cancelled", "completed")
TEMPLATES = {
    "availability_query": ("period", ("weekend", "weekday")),
    "availability": ("slot", ("sat_am", "sat_pm", "sun_am", "sun_pm", "unavailable")),
}
WAITING = {
    "pending_approval": "等待发送方本人批准这份内容",
    "pending_execution": "等待接收方本人批准执行",
    "dispatched": "已送达，等待对方答复",
    "result_available": "已收到回复，等待发起方确认",
    "completed": "发起方已确认结果",
    "denied": "本人已拒绝",
    "revoked": "授权已撤销",
    "paused": "授权已暂停",
    "expired": "授权已过期",
    "cancelled": "发起方已取消",
}


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def only(data, *keys):
    if data.keys() - set(keys):
        raise Problem(400, "请求包含未声明的字段")


def canonical(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise Problem(400, "内容应为有效的 JSON") from None


def content_value(data):
    value = data.get("content")
    if not ((isinstance(value, str) and value.strip()) or (isinstance(value, dict) and value)):
        raise Problem(400, "content 应为非空文字或 JSON 对象")
    encoded = canonical(value)
    if len(encoded.encode()) > 28672:
        raise Problem(413, "单次内容上限为 28 KiB")
    return encoded


def template_for(content):
    if not isinstance(content, dict) or not isinstance(content.get("template"), str):
        return None
    name = content["template"]
    if name in TEMPLATES:
        key, choices = TEMPLATES[name]
        if set(content) == {"template", key} and content[key] in choices:
            return name
    return None


SCHEMA = """
CREATE TABLE IF NOT EXISTS native_credentials (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL UNIQUE REFERENCES users ON DELETE CASCADE,
    name TEXT NOT NULL, hash TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS native_grants (
    handle TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
    actor_id TEXT NOT NULL, peer_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
    connection_id TEXT NOT NULL REFERENCES connections ON DELETE CASCADE, kind TEXT NOT NULL,
    purpose TEXT NOT NULL, template TEXT NOT NULL, max_uses INTEGER NOT NULL, uses INTEGER NOT NULL,
    expires REAL NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS native_grant_owner ON native_grants(owner,connection_id,kind);
CREATE TABLE IF NOT EXISTS native_items (
    handle TEXT PRIMARY KEY, parent_handle TEXT REFERENCES native_items ON DELETE CASCADE,
    parent_revision INTEGER, owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
    peer_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
    connection_id TEXT NOT NULL REFERENCES connections ON DELETE CASCADE,
    actor_id TEXT NOT NULL, actor_name TEXT NOT NULL, purpose TEXT NOT NULL, kind TEXT NOT NULL,
    content TEXT NOT NULL, digest TEXT NOT NULL, request_key TEXT NOT NULL,
    status TEXT NOT NULL, revision INTEGER NOT NULL, created_at TEXT NOT NULL, expires REAL NOT NULL,
    delivered_at TEXT, paused_from TEXT, grant_handle TEXT REFERENCES native_grants,
    UNIQUE(owner,request_key)
);
CREATE TABLE IF NOT EXISTS native_handoffs (
    handle TEXT PRIMARY KEY REFERENCES native_items ON DELETE CASCADE,
    original TEXT NOT NULL REFERENCES native_items ON DELETE CASCADE,
    source_revision INTEGER NOT NULL, task_revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS native_tasks (
    handle TEXT PRIMARY KEY REFERENCES native_items ON DELETE CASCADE,
    task_id TEXT UNIQUE NOT NULL REFERENCES tasks ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS native_task_remove AFTER DELETE ON native_tasks
BEGIN
    DELETE FROM tasks WHERE id=OLD.task_id;
END;
CREATE INDEX IF NOT EXISTS native_incoming ON native_items(peer_id);
CREATE INDEX IF NOT EXISTS native_parent ON native_items(parent_handle);
CREATE UNIQUE INDEX IF NOT EXISTS native_clarification_once ON native_items(parent_handle,kind)
    WHERE kind IN ('clarification','clarification_answer');
CREATE TABLE IF NOT EXISTS native_request_keys (
    owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE, request_key TEXT NOT NULL,
    handle TEXT NOT NULL, PRIMARY KEY(owner,request_key)
);
INSERT OR IGNORE INTO native_request_keys(owner,request_key,handle)
    SELECT owner,request_key,handle FROM native_items;
CREATE TABLE IF NOT EXISTS native_decisions (
    id TEXT PRIMARY KEY, handle TEXT NOT NULL, revision INTEGER NOT NULL, digest TEXT NOT NULL,
    owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE, action TEXT NOT NULL, created_at TEXT NOT NULL,
    UNIQUE(handle,revision)
);
""" + subscriptions.SCHEMA + native_scope.SCHEMA


def payload_hash(row):
    # The owner approves an immutable envelope; action guards re-read every field
    # from SQLite under BEGIN IMMEDIATE. Mutable delivery status has its own CAS.
    return digest(canonical([row[k] for k in (
        "handle", "owner", "actor_id", "peer_id", "connection_id", "kind", "purpose",
        "parent_handle", "parent_revision", "content", "expires",
    )]))


def integer(data, key, default, maximum):
    value = data.get(key, default)
    if type(value) is not int or not 1 <= value <= maximum:
        raise Problem(400, f"{key} 须为 1 到 {maximum} 的整数")
    return value


class Native:
    def __init__(self, service):
        self.s = service
        self.clock = time.time()

    def discover(self, data):
        only(data, "target")
        target = self.s.alias_key(field(data, "target", 100))
        rows = self.s.all(self.s.connection_fields + """ AND c.revoked_at IS NULL
                          ORDER BY a.alias_key,c.id""", self.s.owner)
        candidates = []
        for row in rows:
            if target in (self.s.alias_key(row["alias"]), self.s.alias_key(row["peer_name"])):
                candidates.append(dict(connection_id=row["id"], peer_id=row["peer_id"],
                                       alias=row["alias"], peer_name=row["peer_name"]))
        state = "resolved" if len(candidates) == 1 else "needs_clarification" if candidates else "not_found"
        return {"status": state, "candidates": candidates}

    def address(self, target):
        if isinstance(target, dict):
            only(target, "connection_id", "peer_id")
            addr = self.s.bound_connection({"connection_id": target.get("connection_id"),
                                            "expected_recipient_id": target.get("peer_id")})
            return {"connection_id": addr["id"], "peer_id": addr["peer_id"]}
        found = self.discover({"target": target})
        if found["status"] != "resolved":
            return found
        return found["candidates"][0]

    def item(self, handle):
        row = self.s.one("SELECT * FROM native_items WHERE handle=? AND (owner=? OR peer_id=?)",
                         handle, self.s.owner, self.s.owner)
        if not row:
            raise Problem(404, "找不到可访问的协作")
        return dict(row)

    def grant(self, handle):
        return self.s.one("SELECT * FROM native_grants WHERE handle=?", handle)

    def connection_live(self, row):
        return self.s.one("""SELECT 1 FROM connections WHERE id=? AND revoked_at IS NULL
                          AND ((inviter_id=? AND acceptor_id=?) OR (inviter_id=? AND acceptor_id=?))""",
                          row["connection_id"], row["owner"], row["peer_id"], row["peer_id"], row["owner"])

    def grant_state(self, grant):
        if grant["status"] == "revoked" or not self.connection_live(grant):
            return "revoked"
        if grant["expires"] <= self.clock:
            return "expired"
        if grant["status"] == "paused":
            return "paused"
        return "exhausted" if grant["uses"] >= grant["max_uses"] else "active"

    def state(self, row):
        if row["status"] in ("revoked", "denied", "cancelled"):
            return row["status"]
        source = self.s.one("""SELECT src.epoch,i.epoch AS current_epoch,i.revoked_at,d.revoked_at AS device_revoked
            FROM native_install_sources src LEFT JOIN product_installations i
            ON i.device_id=src.device_id AND i.installation_id=src.installation_id
            LEFT JOIN product_devices d ON d.id=i.device_id WHERE src.handle=?""", row["handle"])
        if source and (not source["current_epoch"] or source["epoch"] != source["current_epoch"]
                       or source["revoked_at"] or source["device_revoked"]):
            return "revoked"
        if not self.connection_live(row):
            return "revoked"
        if row["expires"] <= self.clock:
            return "expired"
        if row["digest"] != payload_hash(row):
            return "revoked"
        if native_scope.decoder_task(row):
            stopped = native_scope.decoder_stop(self, row, native_scope.decoder_grants(self, row))
            if stopped:
                return stopped
        if row["kind"] == "handoff" and row["status"] in ("pending_approval", "pending_execution"):
            binding = self.s.one("SELECT * FROM native_handoffs WHERE handle=?", row["handle"])
            if binding:
                old = self.s.one("SELECT * FROM native_items WHERE handle=?", binding["original"])
                current = task_bridge.checkpoint(self.s, old["handle"], False)
                if (not current or current["revision"] != binding["task_revision"]
                        or old["revision"] != binding["source_revision"]
                        or self.state(old) not in ("dispatched", "result_available")):
                    return "revoked"
        if row["grant_handle"]:
            grant_status = self.grant_state(self.grant(row["grant_handle"]))
            if grant_status in ("revoked", "expired", "paused"):
                return grant_status
        if row["parent_handle"]:
            parent = self.item(row["parent_handle"])
            parent_state = self.state(parent)
            if parent_state in ("revoked", "expired", "paused", "cancelled", "denied"):
                return parent_state
            if not row["delivered_at"] and parent["revision"] != row["parent_revision"]:
                return "revoked"
        return row["status"]

    def child(self, handle, *, kind="reply", delivered=False):
        where = " AND delivered_at IS NOT NULL" if delivered else ""
        return self.s.one("SELECT * FROM native_items WHERE parent_handle=? AND kind=?" + where + " ORDER BY rowid DESC LIMIT 1",
                          handle, kind)

    def peer_name(self, peer_id):
        return self.s.one("SELECT name FROM users WHERE id=?", peer_id)["name"]

    def visible(self, row):
        if row["owner"] == self.s.owner:
            return True
        if not row["delivered_at"]:
            return False
        state = self.state(row)
        return state not in ("revoked", "expired", "paused", "cancelled") and not (
            state == "denied" and row["kind"] in INTERMEDIATE)

    def approved_clarification(self, question):
        answer = self.child(question["handle"], kind="clarification_answer", delivered=True)
        return answer if answer and self.state(answer) == "dispatched" else None

    def actions(self, row, state):
        outgoing = row["owner"] == self.s.owner
        if state == "pending_approval" and outgoing:
            if row["kind"] in INTERMEDIATE:
                return ["once", "deny"]
            return ["once", "scope", "deny"] if template_for(json.loads(row["content"])) else ["once", "deny"]
        if row["kind"] in INTERMEDIATE:
            if outgoing and state in ("dispatched", "completed"):
                return ["revoke"]
            if not outgoing and row["kind"] == "clarification" and state == "dispatched":
                return ["deny"]
            return []
        if state == "pending_execution" and not outgoing:
            return ["once", "deny"]
        if state == "paused" and outgoing and row["status"] == "paused" and self.connection_live(row):
            return ["resume", "revoke"]
        if outgoing and state in ("pending_execution", "dispatched", "result_available", "completed"):
            actions = ["revoke"]
            if state != "completed":
                actions.append("pause")
            if state == "result_available":
                actions.append("complete")
            return actions
        return []

    def approved_result(self, row, state):
        if state in ("result_available", "completed"):
            reply = self.child(row["handle"], delivered=True)
            if reply and self.visible(reply) and self.state(reply) == "dispatched":
                return reply
        return None

    def result_probe(self, data):
        only(data, "handle")
        row = self.item(field(data, "handle", 100))
        if (row["actor_id"] != self.s.agent["id"] or row["owner"] != self.s.owner
                or row["parent_handle"] is not None or row["kind"] not in ("ask", "delegate", "review")):
            raise Problem(404, "找不到可访问的协作")
        state = self.state(row)
        reply = self.approved_result(row, state)
        if state == "result_available" and not reply:
            state = "result_unavailable"
        # The broker checks the immutable approval digest locally. The hook receives
        # neither business content nor a checkpoint, even when the result is ready.
        return {"handle": row["handle"], "digest": row["digest"], "status": state,
                "revision": row["revision"], "direction": "outgoing",
                "result_available": reply is not None, "result_handle": reply["handle"] if reply else None}

    def view(self, row):
        if not self.visible(row):
            raise Problem(404, "找不到可访问的协作")
        state = self.state(row)
        outgoing = row["owner"] == self.s.owner
        peer = row["peer_id"] if outgoing else row["owner"]
        content = json.loads(row["content"])
        execution_preview = (self.s.native and not outgoing and row["kind"] in ("delegate", "review", "handoff", "subscribe")
                             and state in ("pending_execution", "denied"))
        if execution_preview:
            content = None
        reply = self.approved_result(row, state)
        result = None
        if reply:
            result = json.loads(reply["content"])
        elif state == "result_available":
            state = "result_unavailable"
        reason = WAITING.get(state, "回复授权已失效")
        answerable = not outgoing and state == "dispatched" and row["kind"] not in ("reply", "clarification_answer")
        child_kind = "clarification_answer" if row["kind"] == "clarification" else "reply"
        submitted = self.child(row["handle"], kind=child_kind) if answerable else None
        needs_response = answerable and not submitted
        clarification_answer = None
        if needs_response and row["kind"] not in INTERMEDIATE:
            question = self.child(row["handle"], kind="clarification")
            if question:
                answer = self.approved_clarification(question)
                if answer:
                    clarification_answer = json.loads(answer["content"])
                else:
                    needs_response = False
                    reason = "等待关联追问获批或得到答复"
        if submitted and state == "dispatched":
            child_state = self.state(submitted)
            reason = "回复等待本人批准" if child_state == "pending_approval" else WAITING.get(child_state, reason)
        elif state == "dispatched" and row["kind"] == "reply":
            reason = "回复已送达发起方"
        elif needs_response:
            reason = "等待你的助手答复"
        owner_actions = self.actions(row, state)
        actions = owner_actions if not self.s.agent else [a for a in owner_actions if a in ("revoke", "pause", "complete")]
        if self.s.agent and outgoing and state not in TERMINAL:
            actions.append("cancel")
        item = dict(handle=row["handle"], parent_handle=row["parent_handle"], kind=row["kind"],
                    purpose="受托工作" if execution_preview else row["purpose"], content=content,
                    direction="outgoing" if outgoing else "incoming",
                    connection_id=row["connection_id"], peer_id=peer, peer_name=self.peer_name(peer),
                    actor_id=row["actor_id"], actor_name=row["actor_name"], status=state, waiting_reason=reason,
                    revision=row["revision"], event_id=f"{row['handle']}:{row['revision']}", digest=row["digest"],
                    created_at=row["created_at"], expires_at=utc(row["expires"]), delivered_at=row["delivered_at"],
                    scope_template=None if row["kind"] in INTERMEDIATE else template_for(content),
                    grant_handle=row["grant_handle"] if outgoing else None,
                    needs_response=needs_response, actions=actions, result=result,
                    checkpoint=(task_bridge.checkpoint(self.s, row["handle"], result is not None)
                                if row["kind"] in ("delegate", "review", "handoff") and content is not None
                                and state in ("dispatched", "result_available", "completed") else None),
                    result_handle=reply["handle"] if result is not None else None)
        if clarification_answer is not None:
            item["clarification_answer"] = clarification_answer
        if native_scope.decoder_task(row) and not self.s.agent and "once" in actions:
            item["task_scope_preview"] = {"workflow": native_scope.DECODER,
                "source": "calibration" if outgoing else "site", "expires_at": utc(native_scope.decoder_deadline(row))}
        return subscriptions.present(self, row, item) if row["kind"] == "subscribe" else item

    def list_items(self):
        subscriptions.poll(self)
        rows = self.s.all("""SELECT * FROM native_items WHERE owner=? OR (peer_id=? AND delivered_at IS NOT NULL)
                          ORDER BY rowid DESC""", self.s.owner, self.s.owner)
        return [self.view(row) for row in rows if self.visible(row)]

    def item_detail(self, handle):
        subscriptions.poll(self, handle)
        return self.view(self.item(handle))

    def status(self, data):
        if data == {"view": "summary"}:
            # Pollers and tool listings need routing state only. A worker requests
            # the current item again, under its own identity, just before execution.
            keys = ("handle", "parent_handle", "kind", "purpose", "direction", "peer_name",
                    "status", "event_id", "revision", "waiting_reason", "needs_response",
                    "result_handle", "actions")
            # The panel needs only existence, including when a former contact has history.
            contact = self.s.one(self.s.connection_fields + " AND c.revoked_at IS NULL LIMIT 1", self.s.owner)
            return {"has_contacts": contact is not None,
                    "items": [{key: row[key] for key in keys if key in row} for row in self.list_items()]}
        if "task_query" in data:
            only(data, "task_query")
            return subscriptions.search(self, data)
        only(data, "handle")
        if "handle" in data:
            return self.item_detail(field(data, "handle", 100))
        return {"items": self.list_items()}

    def grant_view(self, row):
        state = self.grant_state(row)
        actions = {"active": ["pause", "revoke"], "paused": ["resume", "revoke"], "exhausted": ["revoke"]}.get(state, [])
        root = None
        if row["template"] in (native_scope.TEMPLATE, native_scope.DECODER_TEMPLATE):
            root = self.s.one("SELECT root_handle FROM native_task_scopes WHERE grant_handle=?", row["handle"])
            actions = [a for a in actions if a == "revoke"]
        result = dict(handle=row["handle"], task_handle=root["root_handle"] if root else None,
                    actor_id=row["actor_id"], peer_id=row["peer_id"],
                    peer_name=self.peer_name(row["peer_id"]), direction="outgoing", connection_id=row["connection_id"],
                    kind=row["kind"], purpose=row["purpose"], template=row["template"], max_uses=row["max_uses"],
                    uses=row["uses"], expires_at=utc(row["expires"]), status=state, revision=row["revision"], actions=actions)
        if row["template"] == native_scope.DECODER_TEMPLATE:
            source = self.s.one("SELECT source FROM native_decoder_sources WHERE grant_handle=?", row["handle"])
            result["source"] = json.loads(source["source"])
        return result

    def overview(self):
        self.s.human()
        rows = self.s.all("SELECT * FROM native_grants WHERE owner=? ORDER BY rowid DESC", self.s.owner)
        return {"items": self.list_items(), "grants": [self.grant_view(r) for r in rows]}

    def collaborate(self, data):
        only(data, "target", "purpose", "kind", "content", "key")
        kind = field(data, "kind", 40)
        if kind not in KINDS:
            return {"status": "unsupported", "reason": "此入口支持询问、消息、委托、审查与有界任务订阅"}
        purpose = field(data, "purpose", 240)
        content = canonical(subscriptions.plan(data.get("content"))) if kind == "subscribe" else content_value(data)
        body = json.loads(content)
        if (isinstance(body, dict) and body.get("workflow") == native_scope.DECODER
                and (kind != "delegate" or body != native_scope.DECODER_REQUEST)):
            raise Problem(400, "标定委托仅接受预定的工作流，来源值由双方在授权时填写")
        target = self.address(data.get("target"))
        if "status" in target:
            return target
        return self.propose(data, target, kind, purpose, content)

    def respond(self, data):
        only(data, "handle", "content", "key", "mode")
        parent = self.item(field(data, "handle", 100))
        if parent["peer_id"] != self.s.owner or parent["kind"] in ("reply", "subscribe", "clarification_answer") or not self.visible(parent):
            raise Problem(404, "找不到可答复的协作")
        mode = data.get("mode", "final")
        if mode not in ("clarify", "final"):
            raise Problem(400, "mode 须为 clarify 或 final")
        kind = "clarification_answer" if parent["kind"] == "clarification" else "reply"
        if mode == "clarify":
            if parent["kind"] == "clarification":
                raise Problem(409, "每单只允许一次关联追问")
            if not native_scope.decoder_task(parent) and not native_scope.structured("clarification", data.get("content")):
                field(data, "content", 1000)
            kind = "clarification"
        target = {"connection_id": parent["connection_id"], "peer_id": parent["owner"]}
        return self.propose(data, target, kind, parent["purpose"], content_value(data), parent)

    def propose(self, data, address, kind, purpose, content, parent=None):
        peer, conn = address["peer_id"], address["connection_id"]
        parent_id = parent["handle"] if parent else None
        key = ("client:" + field(data, "key", 160) if "key" in data else
               "auto:" + digest(canonical([data.get("target"), parent_id, kind, purpose, content])))
        # Keep aliases for coalesced pending requests and tombstones for deleted
        # recipients. An HTTP retry must never mint a second delivery.
        saved = self.s.one("SELECT handle FROM native_request_keys WHERE owner=? AND request_key=?", self.s.owner, key)
        identity = (conn, peer, kind, purpose, content, parent_id)
        if saved:
            previous = self.s.one("SELECT * FROM native_items WHERE handle=?", saved["handle"])
            if not previous:
                raise Problem(409, "此重试编号的原协作已失效")
            if tuple(previous[k] for k in ("connection_id","peer_id","kind","purpose","content","parent_handle")) != identity:
                raise Problem(409, "此重试编号已绑定其他内容或收件人")
            return self.view(previous)
        self.s.bound_connection({"connection_id": conn, "expected_recipient_id": peer})
        same = self.s.one("""SELECT * FROM native_items WHERE owner=? AND connection_id=? AND peer_id=?
                          AND kind=? AND purpose=? AND content=? AND parent_handle IS ? ORDER BY rowid DESC LIMIT 1""",
                          self.s.owner, *identity)
        if (same and (not parent or same["parent_revision"] == parent["revision"]) and
                self.state(same) in ("pending_approval", "denied", "revoked", "cancelled", "expired")):
            self.remember_key(key, same["handle"])
            return self.view(same)
        if parent:
            last = self.child(parent_id, kind=kind)
            if kind in INTERMEDIATE and last:
                raise Problem(409, "这单的追问或补充已经提交")
            if kind == "clarification" and (self.child(parent_id) or self.s.one("""
                    WITH RECURSIVE chain(h) AS (SELECT original FROM native_handoffs WHERE handle=?
                    UNION SELECT original FROM native_handoffs JOIN chain ON handle=chain.h)
                    SELECT 1 FROM native_items WHERE kind='clarification' AND parent_handle IN chain""", parent_id)):
                raise Problem(409, "此任务已追问或提交过成果")
            if kind == "reply":
                question = self.child(parent_id, kind="clarification")
                if question and not self.approved_clarification(question):
                    raise Problem(409, "请等待已批准的澄清答复")
            if (self.state(parent) != "dispatched" or
                    last and (last["delivered_at"] or self.state(last) not in ("denied", "cancelled", "revoked", "expired"))):
                raise Problem(409, "当前请求已答复或无法继续答复")
        row = dict(handle=uid(), parent_handle=parent_id, parent_revision=parent["revision"] if parent else None,
                   owner=self.s.owner, actor_id=self.s.agent["id"], actor_name=self.s.agent["name"],
                   peer_id=peer, connection_id=conn, kind=kind, purpose=purpose, content=content,
                   expires=min(self.clock + REQUEST_TTL, parent["expires"]) if parent else self.clock + REQUEST_TTL,
                   request_key=key, created_at=now(), status="pending_approval", revision=1)
        if kind == "subscribe":
            row["expires"] = self.clock + json.loads(content)["ttl_seconds"]
        row["digest"] = payload_hash(row)
        self.s.con.execute("INSERT INTO native_items(" + ",".join(row) + ") VALUES (" +
                           ",".join("?" for _ in row) + ")", tuple(row.values()))
        if "installation_id" in self.s.agent.keys():
            self.s.run("INSERT INTO native_install_sources VALUES(?,?,?,?)", row["handle"],
                       self.s.agent["device_id"], self.s.agent["installation_id"], self.s.agent["epoch"])
        if kind == "subscribe":
            subscriptions.register(self, row)
        self.remember_key(key, row["handle"])
        template = template_for(json.loads(content))
        decoder = native_scope.decoder_root(self, parent)
        scoped_grant = native_scope.approved(self, row) if not decoder and kind in INTERMEDIATE else None
        if decoder:
            self.dispatch(self.item(row["handle"]))
        elif scoped_grant:
            self.dispatch(self.item(row["handle"]), scoped_grant)
        elif template and kind not in INTERMEDIATE:
            grant = self.s.one("""SELECT * FROM native_grants WHERE owner=? AND actor_id=? AND connection_id=?
                               AND peer_id=? AND kind=? AND purpose=? AND template=? ORDER BY rowid DESC LIMIT 1""",
                               self.s.owner, row["actor_id"], conn, peer, kind, purpose, template)
            if grant and self.grant_state(grant) == "active":
                self.dispatch(self.item(row["handle"]), grant)
        return self.view(self.item(row["handle"]))

    def remember_key(self, key, handle):
        self.s.run("INSERT INTO native_request_keys(owner,request_key,handle) VALUES(?,?,?)", self.s.owner, key, handle)

    def audit(self, row, action):
        self.s.run("""INSERT INTO native_decisions(id,handle,revision,digest,owner,action,created_at)
                   VALUES(?,?,?,?,?,?,?)""", uid(), row["handle"], row["revision"], row["digest"],
                   self.s.owner, action, now())

    def change(self, row, state, **changes):
        changes["status"] = state
        columns = ",".join(k + "=?" for k in changes)
        changed = self.s.run(f"UPDATE native_items SET {columns},revision=revision+1 WHERE handle=? AND revision=?",
                             *changes.values(), row["handle"], row["revision"])
        if changed.rowcount != 1:
            raise Problem(409, "协作版本已更新")

    def dispatch(self, row, grant=None):
        if row["owner"] != self.s.owner or self.state(row) != "pending_approval":
            raise Problem(409, "此协作已处理或授权已失效")
        self.s.bound_connection({"connection_id": row["connection_id"], "expected_recipient_id": row["peer_id"]})
        from devices import ACTIVE_ACTOR
        if row["digest"] != payload_hash(row) or not self.s.one(ACTIVE_ACTOR + " AND c.id=?", row["owner"], row["actor_id"]):
            raise Problem(409, "原始内容或发送身份已变更，请重新申请")
        parent = self.item(row["parent_handle"]) if row["parent_handle"] else None
        decoder = native_scope.decoder_root(self, parent)
        if decoder:
            grant = native_scope.decoder_permission(self, decoder, row["kind"], row["content"])
        elif grant:
            if grant["template"] == native_scope.TEMPLATE:
                authorized = native_scope.approved(self, row)
                matches = authorized and authorized["handle"] == grant["handle"]
            else:
                matches = (template_for(json.loads(row["content"])) == grant["template"] and grant["kind"] == row["kind"])
            if (not matches or self.grant_state(grant) != "active" or any(
                    grant[k] != row[k] for k in ("owner", "peer_id", "connection_id", "actor_id", "purpose"))):
                raise Problem(409, "此内容不在当前授权范围内")
        if parent:
            if (self.state(parent) != "dispatched" or parent["revision"] != row["parent_revision"] or
                    parent["peer_id"] != row["owner"] or parent["owner"] != row["peer_id"] or
                    parent["connection_id"] != row["connection_id"]):
                raise Problem(409, "原请求已变更，请重新核对回复")
            if row["kind"] == "clarification_answer":
                original = self.item(parent["parent_handle"])
                if self.state(original) != "dispatched":
                    raise Problem(409, "原任务已停止")
                self.change(parent, "completed")
                self.change(original, "dispatched")
            elif row["kind"] == "reply":
                self.change(parent, "result_available")
        if grant:
            self.consume(grant)
        if row["kind"] == "subscribe":
            subscriptions.baseline(self, row)
        state = "pending_execution" if row["kind"] in ("delegate", "review", "handoff", "subscribe") else "dispatched"
        self.change(row, state, delivered_at=now(), grant_handle=grant["handle"] if grant else None)
        if row["kind"] == "reply":
            task_bridge.submit(self.s, row)

    def consume(self, grant):
        changed = self.s.run("""UPDATE native_grants SET uses=uses+1,revision=revision+1
            WHERE handle=? AND revision=? AND uses<max_uses AND status='active' AND expires>?""",
            grant["handle"], grant["revision"], self.clock)
        if changed.rowcount != 1:
            raise Problem(409, "授权次数已用尽或已过期")

    def issue_grant(self, row, data):
        template = template_for(json.loads(row["content"]))
        if not template:
            raise Problem(400, "这份内容须逐次批准，范围授权仅支持预设枚举模板")
        handle = uid()
        uses = integer(data, "max_uses", 8, 100)
        ttl = integer(data, "ttl_seconds", SCOPE_TTL, 30 * 86400)
        self.s.run("""INSERT INTO native_grants(handle,owner,actor_id,peer_id,connection_id,kind,purpose,
                   template,max_uses,uses,expires,status,revision) VALUES(?,?,?,?,?,?,?,?,?,0,?,'active',1)""",
                   handle, row["owner"], row["actor_id"], row["peer_id"], row["connection_id"], row["kind"],
                   row["purpose"], template, uses, self.clock + ttl)
        return self.grant(handle)

    def check_preview(self, row, data, *, required=()):
        if any(key not in data for key in required):
            raise Problem(400, "请提交本人预览中的 " + "、".join(required))
        if "revision" in data and (type(data["revision"]) is not int or data["revision"] != row["revision"]):
            raise Problem(409, "预览版本已变更，请刷新")
        if "digest" in data and data["digest"] != row["digest"]:
            raise Problem(409, "预览内容已变更，请刷新")

    def control_grant(self, grant, action, data):
        if grant["owner"] != self.s.owner:
            raise Problem(404, "找不到可操作的授权")
        only(data, "handle", "action", "revision")
        self.check_preview(grant, data, required=("revision",))
        if action not in self.grant_view(grant)["actions"]:
            raise Problem(409, "当前授权状态不支持该操作")
        state = {"revoke": "revoked", "resume": "active", "pause": "paused"}[action]
        scope = [grant[k] for k in ("owner", "actor_id", "connection_id", "peer_id", "purpose",
                                    "kind", "template", "max_uses", "expires")]
        self.audit(dict(grant, digest=digest(canonical(scope))), action)
        self.s.run("UPDATE native_grants SET status=?,revision=revision+1 WHERE handle=?",
                   state, grant["handle"])
        return self.grant_view(self.grant(grant["handle"]))

    def decision(self, data):
        self.s.human()
        action = field(data, "action", 40)
        handle = field(data, "handle", 100)
        grant = self.grant(handle)
        if grant:
            return self.control_grant(grant, action, data)
        optional = ("max_uses", "ttl_seconds") if action == "scope" else ()
        if action == "once":
            optional = ("task_scope",)
        only(data, "handle", "action", "revision", "digest", *optional)
        row = self.item(handle)
        if not self.visible(row):
            raise Problem(404, "找不到可操作的协作")
        if row["digest"] != payload_hash(row):
            raise Problem(409, "协作内容已变更，请重新提交")
        if action in ("once", "scope", "deny"):
            self.check_preview(row, data, required=("revision", "digest"))
        else:
            self.check_preview(row, data)
        view = self.view(row)
        if action not in view["actions"]:
            if action == "scope" and row["owner"] == self.s.owner and view["status"] == "pending_approval":
                raise Problem(400, "范围授权仅支持预设枚举模板")
            raise Problem(403 if row["owner"] != self.s.owner else 409, "当前身份或状态不允许此操作")
        if action == "once" and native_scope.decoder_task(row):
            native_scope.issue_decoder(self, row, data.get("task_scope"))
        elif "task_scope" in data:
            if data["task_scope"] != "output_format":
                raise Problem(400, "请核对允许自动交换的任务字段")
            native_scope.issue(self, row)
        self.audit(row, action)
        if action in ("once", "scope"):
            if row["status"] == "pending_execution":
                if row["kind"] == "subscribe":
                    subscriptions.baseline(self, row)
                elif row["kind"] == "handoff":
                    previous = task_bridge.transfer(self.s, row)
                    self.change(self.s.one("SELECT * FROM native_items WHERE handle=?", previous), "revoked")
                else:
                    task_bridge.begin(self.s, row)
                self.change(row, "dispatched")
            else:
                self.dispatch(row, self.issue_grant(row, data) if action == "scope" else None)
        elif action == "deny":
            self.change(row, "denied")
            self.stop_clarification(row)
        else:
            self.control_item(row, action)
        if row["peer_id"] == self.s.owner and (row["kind"], action) in (
                ("subscribe", "revoke"), ("clarification", "deny")):
            return {"handle": handle, "status": "denied" if action == "deny" else "revoked", "revision": row["revision"] + 1}
        return self.view(self.item(handle))

    def control_item(self, row, action):
        if action == "complete" and native_scope.decoder_task(row):
            self.consume(native_scope.decoder_permission(self, row, action))
        if row["kind"] == "subscribe" and action == "resume":
            subscriptions.baseline(self, row)
        if row["kind"] in ("delegate", "review", "handoff"):
            task_bridge.control(self.s, row, action)
        if action == "pause":
            self.change(row, "paused", paused_from=row["status"])
        elif action == "resume":
            self.change(row, row["paused_from"], paused_from=None)
        else:
            self.change(row, {"revoke": "revoked", "complete": "completed", "cancel": "cancelled"}[action])
            if action in ("revoke", "cancel"):
                self.stop_clarification(row)

    def stop_clarification(self, row):
        if row["kind"] == "reply" and self.child(row["parent_handle"], kind="clarification"):
            root = self.item(row["parent_handle"])
        elif row["kind"] in INTERMEDIATE:
            root = self.item(row["parent_handle"])
            if row["kind"] == "clarification_answer":
                root = self.item(root["parent_handle"])
        else:
            return
        if self.state(root) in ("dispatched", "result_available"):
            self.change(root, "revoked")
            task_bridge.control(self.s, root, "stop_clarification")

    def handoff(self, data):
        only(data, "handle", "action", "target", "content", "key", "revision")
        original = self.item(field(data, "handle", 100))
        if original["owner"] != self.s.owner:
            raise Problem(403, "仅发起方可以移交任务")
        if native_scope.decoder_task(original):
            raise Problem(409, "本任务仅授权原接收方，请为新对象重新发起委托")
        self.check_preview(original, data)
        cp = task_bridge.checkpoint(self.s, original["handle"], False)
        if not cp or self.state(original) not in ("dispatched", "result_available"):
            raise Problem(409, "请从当前执行中的任务发起移交")
        target = self.address(data.get("target"))
        if "status" in target:
            return target
        if target["peer_id"] == original["peer_id"]:
            raise Problem(400, "请选择另一位接手人")
        brief = json.loads(content_value(data))
        content = content_value({"content": {"task_id": cp["task_id"], "task_revision": cp["revision"],
                                             "source_revision": original["revision"], "handoff_brief": brief}})
        proposal = self.propose(data, target, "handoff", original["purpose"], content)
        self.s.run("""INSERT OR IGNORE INTO native_handoffs VALUES (?,?,?,?)""",
                   proposal["handle"], original["handle"], original["revision"], cp["revision"])
        return self.view(self.item(proposal["handle"]))

    def manage(self, data):
        if data.get("action") == "handoff":
            return self.handoff(data)
        only(data, "handle", "action", "revision")
        action = field(data, "action", 40)
        row = self.item(field(data, "handle", 100))
        if row["owner"] != self.s.owner:
            raise Problem(403, "仅发起方可管理这份协作")
        self.check_preview(row, data)
        if action not in self.view(row)["actions"]:
            raise Problem(403, "此操作需要本人批准或协作状态已更新")
        self.audit(row, action)
        self.control_item(row, action)
        return self.view(self.item(row["handle"]))
