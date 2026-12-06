"""Bilateral, bounded Task progress. All entry points run in the native HTTP transaction."""
import json

from storage import Problem, Service, field, task_visible_to


FIELDS = ("event", "revision", "status")
IMPORTANT = ("accepted", "submitted", "rejected", "requested", "returned", "paused", "resumed",
             "budget_paused", "milestone", "question", "blocked", "answered")
STATES = ("requested", "accepted", "submitted", "rejected", "paused")
SCHEMA = """
CREATE TABLE IF NOT EXISTS native_subscriptions (
    handle TEXT PRIMARY KEY REFERENCES native_items ON DELETE CASCADE, source_connection TEXT NOT NULL,
    cursor INTEGER NOT NULL, sent INTEGER NOT NULL DEFAULT 0, stop_reason TEXT
);
CREATE TABLE IF NOT EXISTS native_progress (
    handle TEXT NOT NULL REFERENCES native_subscriptions ON DELETE CASCADE, task_revision INTEGER NOT NULL,
    projection TEXT NOT NULL, PRIMARY KEY(handle,task_revision)
);
CREATE TRIGGER IF NOT EXISTS stop_native_subscriptions_on_recipient_revoke AFTER UPDATE OF hash ON native_credentials
WHEN NEW.hash IS NULL AND OLD.hash IS NOT NULL
BEGIN
    UPDATE native_items SET status='revoked',revision=revision+1 WHERE kind='subscribe'
        AND peer_id=NEW.owner AND delivered_at IS NOT NULL AND status NOT IN ('revoked','denied','cancelled');
END;
"""


def plan(data):
    if not isinstance(data, dict) or data.keys() - {"task_id", "fields", "max_updates", "ttl_seconds"}:
        raise Problem(400, "订阅仅接受 task_id、fields、max_updates 和 ttl_seconds")
    task_id = field(data, "task_id", 120)
    fields = data.get("fields", ["status", "revision"])
    if (not isinstance(fields, list) or not 1 <= len(fields) <= len(FIELDS)
            or any(key not in FIELDS for key in fields) or len(set(fields)) != len(fields)):
        raise Problem(400, "可订阅的字段为 status、revision、event，请选择所需字段")
    count, ttl = data.get("max_updates", 5), data.get("ttl_seconds", 86400)
    if type(count) is not int or not 1 <= count <= 20 or type(ttl) is not int or not 1 <= ttl <= 604800:
        raise Problem(400, "更新次数须为 1 至 20 次，有效期须为 1 至 604800 秒")
    return dict(task_id=task_id, fields=sorted(fields), max_updates=count, ttl_seconds=ttl)


# A native Task must also pass its own disclosure gate, including grant expiry.
# No task body, artifact, note, title or actor string is copied into an update.
SOURCE = """SELECT {columns} FROM tasks t
            LEFT JOIN native_tasks n ON n.task_id=t.id
            JOIN connections c0 ON c0.id=t.connection_id AND c0.revoked_at IS NULL
            WHERE """ + task_visible_to("?")


def accessible(native, task, owner):
    if not task or not task["handle"]:
        return bool(task)
    viewer = Service(native.s.con)
    viewer.user = {"id": owner}
    gate = type(native)(viewer)
    gate.clock = native.clock
    root = gate.item(task["handle"])
    state = gate.state(root)
    if state == "result_available":
        reply = gate.child(root["handle"], delivered=True)
        return bool(reply and gate.visible(reply) and gate.state(reply) == "dispatched")
    return state in ("dispatched", "completed")


def search(native, data):
    text = field(data, "task_query", 160)
    rows = native.s.all(SOURCE.format(columns="t.id,t.title,t.status,t.revision,n.handle") +
                        " AND instr(lower(t.title),lower(?))>0 ORDER BY t.updated_at DESC",
                        native.s.owner, native.s.owner, text)
    found = []
    for row in rows:
        if row["status"] in STATES and accessible(native, row, native.s.owner):
            found.append(dict(task_id=row["id"], title=row["title"], status=row["status"], revision=row["revision"]))
            if len(found) == 21:
                break
    return {"tasks": found[:20], "has_more": len(found) > 20}


def source(native, row, config):
    owner = row["owner"]
    task = native.s.one(SOURCE.format(columns="t.id,t.status,t.revision,t.connection_id,n.handle") +
                        " AND t.id=?", owner, owner, config["task_id"])
    return task if accessible(native, task, owner) else None


def register(native, row):
    config = json.loads(row["content"])
    task = source(native, row, config)
    if not task:
        raise Problem(403, "没有此任务的当前访问权限")
    if task["status"] not in STATES:
        raise Problem(409, "任务已结束")
    native.s.run("INSERT INTO native_subscriptions(handle,source_connection,cursor) VALUES(?,?,?)",
                 row["handle"], task["connection_id"], task["revision"])


def checked_source(native, row, sub, config):
    task = source(native, row, config)
    if not task or task["connection_id"] != sub["source_connection"]:
        return None, "access_revoked"
    # Even a handoff away and back between observations ends the original grant.
    ended = native.s.one("""SELECT kind FROM task_events WHERE task_id=? AND revision>?
                            AND kind IN ('completed','cancelled','revoked','handed_off')
                            ORDER BY (kind IN ('revoked','handed_off')) DESC,revision LIMIT 1""",
                         task["id"], sub["cursor"])
    if ended or task["status"] not in STATES:
        reason = ended["kind"] if ended else task["status"]
        return None, "access_revoked" if reason in ("handed_off", "revoked") else "task_ended"
    return task, None


def baseline(native, row):
    sub = native.s.one("SELECT * FROM native_subscriptions WHERE handle=?", row["handle"])
    task, reason = checked_source(native, row, sub, json.loads(row["content"]))
    if reason:
        raise Problem(409, "订阅的任务已结束、改派或访问已撤销")
    native.s.run("UPDATE native_subscriptions SET cursor=? WHERE handle=?", task["revision"], row["handle"])


def poll(native, handle=None):
    # Query only subscriptions of the viewer. No worker, model turn or peer
    # impersonation is involved; the receiver's normal status poll is sufficient.
    sql = """SELECT i.*,b.source_connection,b.cursor,b.sent,b.stop_reason FROM native_subscriptions b
             JOIN native_items i ON i.handle=b.handle WHERE (i.owner=? OR i.peer_id=?)
             AND i.status IN ('pending_approval','pending_execution','dispatched','paused','completed')"""
    params = [native.s.owner, native.s.owner]
    if handle is not None:
        sql += " AND i.handle=?"
        params.append(handle)
    for row in native.s.all(sql, *params):
        if row["owner"] != native.s.owner and not row["delivered_at"]:
            continue
        state = native.state(row)
        if state in ("revoked", "expired", "cancelled", "denied"):
            continue
        config = json.loads(row["content"])
        task, reason = checked_source(native, row, row, config)
        if reason:
            if reason == "access_revoked" or row["status"] != "completed":
                stop(native, row, reason)
            continue
        if state != "dispatched" or row["cursor"] == task["revision"]:
            continue
        left = config["max_updates"] - row["sent"]
        # Project from each immutable event's snapshot, never from the current
        # state paired with an earlier revision. Only allowlisted scalar values leave.
        events = native.s.all("""SELECT revision,kind AS event,json_extract(snapshot,'$.status') AS status
                                 FROM task_events WHERE task_id=? AND revision>? AND revision<=? AND kind IN ("""
                              + ",".join("?" for _ in IMPORTANT) + ") ORDER BY revision LIMIT ?",
                              task["id"], row["cursor"], task["revision"], *IMPORTANT, left)
        updates = [e for e in events if e["status"] in STATES and type(e["revision"]) is int]
        for event in updates:
            projected = {key: event[key] for key in config["fields"]}
            native.s.run("INSERT INTO native_progress(handle,task_revision,projection) VALUES(?,?,?)",
                         row["handle"], event["revision"], json.dumps(projected, separators=(",", ":")))
        native.s.run("UPDATE native_subscriptions SET cursor=?,sent=sent+? WHERE handle=?",
                     task["revision"], len(updates), row["handle"])
        if len(updates) == left:
            stop(native, row, "limit")


def stop(native, row, reason):
    native.s.run("UPDATE native_subscriptions SET stop_reason=? WHERE handle=?", reason, row["handle"])
    status = "revoked" if reason == "access_revoked" else "completed"
    if status == "completed" and (row["status"] in ("pending_approval", "pending_execution")
                                  or row["paused_from"] == "pending_execution"):
        status = "cancelled"
    native.change(row, status)


def present(native, row, item):
    state = item["status"]
    item["needs_response"] = False
    if state == "pending_execution":
        item["waiting_reason"] = "等待接收方本人同意接收这些任务字段"
    if state in ("dispatched", "completed"):
        sub = native.s.one("SELECT * FROM native_subscriptions WHERE handle=?", row["handle"])
        config = json.loads(row["content"])
        # The same representation is returned on idempotent write retries. A
        # retry must recheck the source even when the status poll hasn't run.
        _, reason = checked_source(native, row, sub, config)
        if reason == "access_revoked":
            if row["owner"] != native.s.owner:
                raise Problem(404, "此进展订阅的源任务访问已失效")
            item.update(status="revoked", result=None, waiting_reason="源任务访问已失效", actions=[])
            return item
        updates = native.s.all("SELECT projection FROM native_progress WHERE handle=? ORDER BY task_revision", row["handle"])
        item["result"] = {"updates": [json.loads(update["projection"]) for update in updates]}
        limit = config["max_updates"]
        item["waiting_reason"] = {"limit": "已达到更新次数上限", "task_ended": "任务已结束"}.get(
            sub["stop_reason"], f"订阅中，已收到 {sub['sent']} / {limit} 次重要进展")
        if item["direction"] == "incoming" and not native.s.agent:
            item["actions"] = ["revoke"]
    return item
