"""Bound automatic wake-ups to one eligible worker before any model launch."""
import re
import time
from storage import Problem, field

SCHEMA = """
CREATE TABLE IF NOT EXISTS native_wake_claims (
    owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE, actor TEXT NOT NULL,
    handle TEXT NOT NULL REFERENCES native_items(handle) ON DELETE CASCADE,
    revision INTEGER NOT NULL, duty TEXT NOT NULL, runner TEXT NOT NULL, installation TEXT,
    expires REAL NOT NULL, attempts INTEGER NOT NULL,
    PRIMARY KEY(owner,actor,handle,revision,duty)
);
"""


def claim(native, data):
    if set(data) != {"handle", "revision", "duty", "runner", "seconds"}:
        raise Problem(400, "请提供完整的运行申请")
    runner = field(data, "runner", 64)
    if not re.fullmatch("[a-f0-9]{32}", runner):
        raise Problem(400, "本地工作进程标识无效")
    seconds = data["seconds"]
    if type(seconds) != int or not 1 <= seconds <= 3600:
        raise Problem(400, "单轮运行限时无效")
    handle = field(data, "handle", 100)
    row = native.view(native.item(handle))
    duty = data["duty"]
    if type(data["revision"]) is not int or data["revision"] != row["revision"]:
        raise Problem(409, "协作版本已更新")
    ready = ((duty == "respond" and row["direction"] == "incoming" and row["needs_response"]) or
             (duty == "review" and row["direction"] == "outgoing" and row["status"] == "result_available"
              and "complete" in row["actions"]))
    if not ready:
        raise Problem(409, "这项协作没有待执行的操作")
    s = native.s
    keys = s.owner, s.agent["id"], handle, row["revision"], duty
    prev = s.one("""SELECT * FROM native_wake_claims WHERE owner=? AND actor=? AND handle=?
                    AND revision=? AND duty=?""", *keys)
    stamp = time.time()
    installation = (s.agent["device_id"] + ":" + s.agent["installation_id"]
                    if "installation_id" in s.agent.keys() else None)
    if prev and prev["expires"] > stamp:
        return {"granted": False, "reason": "claimed", "retry_at": prev["expires"]}
    if prev and prev["attempts"] >= 3:
        return {"granted": False, "reason": "attempt_limit"}
    expires = stamp + seconds + 5
    s.run("""INSERT INTO native_wake_claims VALUES(?,?,?,?,?,?,?,?,1)
          ON CONFLICT(owner,actor,handle,revision,duty) DO UPDATE SET runner=excluded.runner,
          installation=excluded.installation,expires=excluded.expires,attempts=attempts+1""",
          *keys, runner, installation, expires)
    return {"granted": True, "expires": expires}


def release(native, data):
    if set(data) != {"handle", "revision", "duty", "runner"}:
        raise Problem(400, "运行交还信息无效")
    s = native.s
    installation = (s.agent["device_id"] + ":" + s.agent["installation_id"]
                    if "installation_id" in s.agent.keys() else None)
    s.run("""UPDATE native_wake_claims SET expires=0 WHERE owner=? AND actor=? AND handle=?
           AND revision=? AND duty=? AND runner=? AND installation IS ?""", s.owner, s.agent["id"],
          field(data, "handle", 100), data["revision"], field(data, "duty", 16), field(data, "runner", 64), installation)
    return {"ok": True}
