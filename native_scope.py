"""Owner-approved, task-bound disclosure policies for the native collaboration ledger."""
import json
import re
from datetime import datetime
from storage import Problem, uid

TEMPLATE = "task:output_format"
QUESTION = {"field": "output_format"}
VALUES = ("markdown", "plain_text", "json")
SCHEMA = """
CREATE TABLE IF NOT EXISTS native_task_scopes (
    grant_handle TEXT PRIMARY KEY REFERENCES native_grants(handle) ON DELETE CASCADE,
    root_handle TEXT NOT NULL REFERENCES native_items(handle) ON DELETE CASCADE,
    UNIQUE(root_handle,grant_handle)
);
CREATE INDEX IF NOT EXISTS task_scope_root ON native_task_scopes(root_handle);
CREATE TABLE IF NOT EXISTS native_decoder_sources (
    grant_handle TEXT PRIMARY KEY REFERENCES native_task_scopes(grant_handle) ON DELETE CASCADE,
    root_digest TEXT NOT NULL, source TEXT NOT NULL
);
"""


def structured(kind, content):
    if kind == "clarification":
        return content == QUESTION
    return (kind == "clarification_answer" and isinstance(content, dict)
            and set(content) == {"field", "value"} and content["field"] == "output_format"
            and content["value"] in VALUES)


def issue(native, root):
    sender = root["owner"] == native.s.owner
    valid_phase = "pending_approval" if sender else "pending_execution"
    if root["kind"] not in ("delegate", "review") or native.state(root) != valid_phase:
        raise Problem(409, "请在本次委托审批中选择交付格式授权")
    from devices import ACTIVE_ACTOR
    actor = native.s.one(ACTIVE_ACTOR, native.s.owner)
    if not actor:
        raise Problem(409, "请先连接自己的助手再允许自动答复")
    grant = uid()
    peer = root["peer_id"] if sender else root["owner"]
    kind = "clarification_answer" if sender else "clarification"
    native.s.run("""INSERT INTO native_grants(handle,owner,actor_id,peer_id,connection_id,kind,purpose,
        template,max_uses,uses,expires,status,revision) VALUES(?,?,?,?,?,?,?,?,1,0,?,'active',1)""",
        grant, native.s.owner, actor["id"], peer, root["connection_id"], kind, root["purpose"], TEMPLATE,
        min(root["expires"], native.clock + 86400))
    native.s.run("INSERT INTO native_task_scopes VALUES(?,?)", grant, root["handle"])


def approved(native, row):
    if not structured(row["kind"], json.loads(row["content"])) or not row["parent_handle"]:
        return None
    root = native.item(row["parent_handle"])
    if row["kind"] == "clarification_answer":
        if root["kind"] != "clarification" or json.loads(root["content"]) != QUESTION:
            return None
        root = native.item(root["parent_handle"])
    if root["kind"] not in ("delegate", "review") or native.state(root) != "dispatched":
        return None
    grants = native.s.all("""SELECT g.* FROM native_grants g JOIN native_task_scopes s ON g.handle=s.grant_handle
        JOIN native_tasks nt ON nt.handle=s.root_handle JOIN tasks t ON t.id=nt.task_id
        WHERE s.root_handle=? AND t.status='accepted' AND t.recipient_id=? AND t.connection_id=?""",
        root["handle"], root["peer_id"], root["connection_id"])
    if len(grants) != 2 or any(native.grant_state(g) not in ("active", "exhausted") for g in grants):
        return None
    return next((g for g in grants if native.grant_state(g) == "active" and all(
        g[k] == row[k] for k in ("owner", "peer_id", "connection_id", "actor_id", "kind", "purpose"))), None)


# This explicit workflow has no file access. Each owner supplies the exact values
# they have inspected. Private source records are never part of an agent preview.
DECODER = "decoder_calibration_v1"
DECODER_TEMPLATE = "task:" + DECODER
DECODER_TTL = 3600
DECODER_REQUEST = {"workflow": DECODER}


def decoder_task(root):
    return root["kind"] == "delegate" and json.loads(root["content"]) == DECODER_REQUEST


def decoder_deadline(root):
    created = datetime.fromisoformat(root["created_at"].replace("Z", "+00:00")).timestamp()
    return min(root["expires"], created + DECODER_TTL)


def source_record(value):
    if (not isinstance(value, dict) or set(value) != {"model", "multiplier", "sentinels"}
            or not isinstance(value["model"], str) or not re.fullmatch(r"LX-[0-9]{3}", value["model"])
            or type(value["multiplier"]) is not int or not 1 <= value["multiplier"] <= 65535):
        raise Problem(400, "请核对登记型号、整数倍率及缺测码字段")
    codes = value["sentinels"]
    if (not isinstance(codes, list) or not 1 <= len(codes) <= 8
            or any(type(n) is not int or not 0 <= n <= 65535 for n in codes)
            or len(set(codes)) != len(codes)):
        raise Problem(400, "缺测码应为 1 至 8 个不同的十六位无符号整数")
    return value


def decoder_grants(native, root):
    return native.s.all("""SELECT g.*,d.source,d.root_digest FROM native_grants g
        JOIN native_task_scopes s ON s.grant_handle=g.handle
        JOIN native_decoder_sources d ON d.grant_handle=g.handle
        WHERE s.root_handle=? AND g.template=?""", root["handle"], DECODER_TEMPLATE)


def decoder_stop(native, root, grants):
    from devices import ACTIVE_ACTOR
    if decoder_deadline(root) <= native.clock:
        return "expired"
    for g in grants:
        state = native.grant_state(g)
        if state not in ("active", "exhausted"):
            return state
        if g["root_digest"] != root["digest"] or not native.s.one(ACTIVE_ACTOR + " AND c.id=?", g["owner"], g["actor_id"]):
            return "revoked"
    return None


def issue_decoder(native, root, policy):
    from devices import ACTIVE_ACTOR
    sender = native.s.owner == root["owner"]
    if (not isinstance(policy, dict) or set(policy) != {"workflow", "source"} or policy["workflow"] != DECODER
            or not decoder_task(root) or native.state(root) != ("pending_approval" if sender else "pending_execution")):
        raise Problem(409, "请在本任务对应的审批版本核对标定授权")
    source = source_record(policy["source"])
    grants = decoder_grants(native, root)
    owners = {g["owner"] for g in grants}
    if owners != (set() if sender else {root["owner"]}):
        raise Problem(409, "请先核对发起方授权，双方各限批准一次")
    actor = native.s.one(ACTIVE_ACTOR, native.s.owner)
    if not actor or (sender and actor["id"] != root["actor_id"]):
        raise Problem(409, "本任务绑定的助手已变更")
    handle = uid()
    native.s.run("""INSERT INTO native_grants(handle,owner,actor_id,peer_id,connection_id,kind,purpose,
        template,max_uses,uses,expires,status,revision) VALUES(?,?,?,?,?,?,?,?,2,0,?,'active',1)""",
        handle, native.s.owner, actor["id"], root["peer_id"] if sender else root["owner"],
        root["connection_id"], "delegate", root["purpose"], DECODER_TEMPLATE, decoder_deadline(root))
    native.s.run("INSERT INTO native_task_scopes VALUES(?,?)", handle, root["handle"])
    native.s.run("INSERT INTO native_decoder_sources VALUES(?,?,?)", handle, root["digest"],
                 json.dumps(source, sort_keys=True, separators=(",", ":")))


def decoder_root(native, parent):
    if parent and parent["kind"] == "clarification":
        parent = native.item(parent["parent_handle"])
    return parent if parent and decoder_task(parent) else None


def decoder_permission(native, root, action, content=None):
    """Check both consents and derive the only permissible next payload from approved sources."""
    from native import canonical
    grants = decoder_grants(native, root)
    if len(grants) != 2 or decoder_stop(native, root, grants):
        raise Problem(409, "本任务需要有效的双边限定授权")
    by_owner = {g["owner"]: g for g in grants}
    if set(by_owner) != {root["owner"], root["peer_id"]}:
        raise Problem(409, "任务的授权对象已变更")
    a, b = by_owner[root["owner"]], by_owner[root["peer_id"]]
    if (a["peer_id"] != b["owner"] or b["peer_id"] != a["owner"] or a["actor_id"] != root["actor_id"]
            or any(g["connection_id"] != root["connection_id"] or g["purpose"] != root["purpose"] for g in grants)):
        raise Problem(409, "双方授权与当前协作对象不符")
    # Each side has two distinct actions. The counters also fence skipped or repeated steps.
    plan = {"clarification": (0, 0, b), "clarification_answer": (0, 1, a),
            "reply": (1, 1, b), "complete": (1, 2, a)}
    a_used, b_used, grant = plan[action]
    task_status = "submitted" if action == "complete" else "accepted"
    active_task = native.s.one("""SELECT 1 FROM native_tasks n JOIN tasks t ON t.id=n.task_id
        WHERE n.handle=? AND t.owner_id=? AND t.recipient_id=? AND t.connection_id=? AND t.status=?""",
        root["handle"], root["owner"], root["peer_id"], root["connection_id"], task_status)
    if (not active_task or (a["uses"], b["uses"]) != (a_used, b_used) or grant["owner"] != native.s.owner
            or (native.s.agent and grant["actor_id"] != native.s.agent["id"])):
        raise Problem(409, "当前任务、助手或轮次不在授权范围内")
    site, calibration = json.loads(b["source"]), json.loads(a["source"])
    draft = {"model": site["model"], "config": {k: site[k] for k in ("multiplier", "sentinels")}}
    final = {k: calibration[k] for k in ("multiplier", "sentinels")}
    if action != "clarification" and site["model"] != calibration["model"]:
        raise Problem(409, "现场型号与获准标定记录不匹配")
    if action == "complete":
        result = native.approved_result(root, native.state(root))
        if not result or result["grant_handle"] != b["handle"] or result["content"] != canonical(final):
            raise Problem(409, "仅可验收本任务获准交付的配置")
    elif content != canonical({"clarification": draft, "clarification_answer": calibration, "reply": final}[action]):
        raise Problem(409, "提交内容与获准来源的字段或值不一致")
    return grant
