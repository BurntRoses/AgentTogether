"""Private per-owner runner measurements and a projection of the native decision log."""
import json
import re
from contextlib import closing

from native import Native
from storage import Problem, connect, now


METRICS = ("launches", "model_responses", "input_tokens", "cached_input_tokens", "output_tokens",
           "duration_ms", "response_bytes", "tool_calls", "retries", "cost_usd_micros")
# Integers stay exact on the JSON / browser boundary.
MAX_INTEGER = 2**53 - 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS native_usage (
    owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
    report_key TEXT NOT NULL,
    handle TEXT NOT NULL REFERENCES native_items ON DELETE CASCADE,
    actor_id TEXT NOT NULL, actor_name TEXT NOT NULL, created_at TEXT NOT NULL,
    metrics TEXT NOT NULL,
    PRIMARY KEY (owner,report_key)
);
CREATE INDEX IF NOT EXISTS native_usage_item ON native_usage(owner,handle);
"""


def initialize(path):
    with closing(connect(path)) as db, db:
        db.executescript(SCHEMA)


def visible_item(native, handle):
    if not isinstance(handle, str) or not handle.strip() or len(handle) > 100:
        raise Problem(400, "请指定一个协作记录")
    row = native.item(handle)
    if not native.visible(row):
        raise Problem(404, "找不到可访问的协作")
    return row


def report(s, data):
    if not s.native:
        raise Problem(403, "仅限当前原生协作凭据上报用量")
    if set(data) != {"handle", "key", "metrics"}:
        raise Problem(400, "请提交 handle、key 和 metrics")
    item = visible_item(Native(s), data["handle"])
    key, metrics = data["key"], data["metrics"]
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key):
        raise Problem(400, "请使用本次运行稳定的 SHA-256 标识")
    if (not isinstance(metrics, dict) or not metrics or metrics.keys() - set(METRICS)
            or any(type(v) is not int or not 0 <= v <= MAX_INTEGER for v in metrics.values())):
        raise Problem(400, "用量只接受已计量的非负整数")
    if "input_tokens" in metrics and metrics.get("cached_input_tokens", 0) > metrics["input_tokens"]:
        raise Problem(400, "缓存输入不能超过总输入")
    payload = json.dumps(metrics, separators=(",", ":"), sort_keys=True)
    previous = s.one("SELECT handle,actor_id,metrics FROM native_usage WHERE owner=? AND report_key=?", s.owner, key)
    if previous:
        if tuple(previous) != (item["handle"], s.agent["id"], payload):
            raise Problem(409, "此运行标识已用于不同记录")
    else:
        s.run("""INSERT INTO native_usage(owner,report_key,handle,actor_id,actor_name,created_at,metrics)
                 VALUES(?,?,?,?,?,?,?)""", s.owner, key, item["handle"], s.agent["id"], s.agent["name"], now(), payload)
    return {"ok": True}


def activity(s, query):
    s.human()
    handles = query.get("handle", [])
    if set(query) != {"handle"} or len(handles) != 1:
        raise Problem(400, "请指定一个协作记录")
    native = Native(s)
    row = visible_item(native, handles[0])
    # A request includes the visible reply. An undelivered peer reply, its
    # decisions and even its existence must not enter the initiator's view.
    related = row["handle"]
    reply = native.child(related) if row["parent_handle"] is None else None
    reply_handle = reply["handle"] if reply and native.visible(reply) else None
    params = (s.owner, related, reply_handle)
    usage = []
    for record in s.all("""SELECT handle,actor_name,created_at,metrics FROM native_usage
                           WHERE owner=? AND handle IN (?,?) ORDER BY created_at,rowid""", *params):
        usage.append(dict(record, metrics=json.loads(record["metrics"]), source="runner_self_report"))
    # A total is known only if every reported turn measured that field.
    totals = {k: sum(r["metrics"][k] for r in usage)
              if usage and all(k in r["metrics"] for r in usage) else None for k in METRICS}
    events = [dict(r, source="native_decisions") for r in s.all(
        """SELECT handle,revision,action,created_at FROM native_decisions
           WHERE owner=? AND handle IN (?,?) ORDER BY created_at,rowid""", *params)]
    return {"handle": related, "usage": usage, "totals": totals, "events": events}
