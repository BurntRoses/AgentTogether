#!/usr/bin/env python3
"""Poll a personal Broker inbox and run a fixed, locally configured POSIX handler.

stdin: {server, owner_id, agent_id, message, idempotency_key, ...}. stdout: {} or {"reply": "text"}.
Use event.idempotency_key for durable deduplication of business side effects.
"""
import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
import fcntl
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener

from agent import NoRedirect, server_address
from mcp_stdio import credential


class RelayError(Exception):
    """Safe diagnostic with no credentials, message bodies or handler output."""


class Retry(RelayError):
    pass


class Conflict(RelayError):
    pass


class InvalidIdentity(RelayError):
    pass


class Pause(RelayError):
    pass


class Denied(RelayError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Broker 拒绝访问（HTTP {status}）")


class Broker:
    def __init__(self, server, token):
        self.base, local = server_address(server)
        self.token = token
        self.opener = build_opener(NoRedirect(), ProxyHandler({}) if local else ProxyHandler())

    def request(self, path, data=None):
        payload = None if data is None else json.dumps(data).encode("utf-8")
        req = Request(self.base + "/api" + path, data=payload, headers={
            "Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=15) as response:
                if response.headers.get_content_type() != "application/json":
                    raise RelayError("Broker 响应格式无效")
                result = json.load(response)
                if not isinstance(result, dict):
                    raise RelayError("Broker 响应格式无效")
                return result
        except HTTPError as exc:
            with exc:
                status = exc.code
            if status in (408, 429) or 500 <= status <= 599:
                raise Retry(f"Broker 暂不可用（HTTP {status}）") from None
            if status in (403, 404):
                raise Denied(status) from None
            if status == 409:
                raise Conflict("Broker 版本或去重键冲突（HTTP 409）") from None
            if status == 401:
                raise InvalidIdentity("Agent 凭据已无效（HTTP 401）") from None
            raise RelayError(f"Broker 请求失败（HTTP {status}）") from None
        except (URLError, OSError, HTTPException):
            raise Retry("Broker 连接中断") from None
        except ValueError:
            raise Retry("未取得完整的 Broker JSON 响应") from None


@contextmanager
def open_state(path, server):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Keep the lock across external calls. A second process must not run the same handler.
    with open(str(path) + ".lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RelayError("这个状态文件已有运行中的宿主") from None
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS relay (
                    id INTEGER PRIMARY KEY CHECK(id=1), server TEXT NOT NULL, owner_id TEXT, agent_id TEXT,
                    cursor TEXT, message_id TEXT, space_id TEXT, sender_id TEXT, reply TEXT)""")
                db.execute("INSERT OR IGNORE INTO relay (id,server) VALUES(1,?)", (server,))
            if db.execute("SELECT server FROM relay").fetchone()[0] != server:
                raise RelayError("状态文件属于另一服务地址，请使用独立文件")
            if "source" not in {col["name"] for col in db.execute("PRAGMA table_info(relay)")}:
                with db:
                    db.execute("ALTER TABLE relay ADD COLUMN source TEXT")
            prepare_queue(db)
            yield db


def bind_identity(db, identity):
    owner, agent = identity.get("owner_id"), identity.get("agent_id")
    if not all(isinstance(value, str) and value for value in (owner, agent)):
        raise RelayError("无法核实当前身份")
    previous = db.execute("SELECT owner_id,agent_id FROM relay").fetchone()
    if previous["owner_id"] is None:
        with db:
            db.execute("UPDATE relay SET owner_id=?,agent_id=?", (owner, agent))
    elif tuple(previous) != (owner, agent):
        raise InvalidIdentity("状态文件属于另一 Agent 身份，请使用独立文件")


def handle(command, event, timeout):
    with tempfile.TemporaryDirectory(prefix="agent-relay-") as work:
        # The handler gets a fresh directory, clean environment and data on stdin.
        # It remains a trusted local executable with the OS permissions of its user.
        env = {"PATH": os.defpath, "HOME": work, "TMPDIR": work, "PYTHONUTF8": "1"}
        # A regular input file also bounds time spent feeding a handler that
        # never reads stdin. wait() is polled against a monotonic deadline.
        with tempfile.TemporaryFile(dir=work) as input_file, tempfile.TemporaryFile(dir=work) as output:
            input_file.write(json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n")
            input_file.seek(0)
            with subprocess.Popen(command, stdin=input_file, stdout=output, stderr=subprocess.DEVNULL,
                                  cwd=work, env=env, start_new_session=True) as child:
                deadline = time.monotonic() + timeout
                try:
                    while child.poll() is None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise Retry("处理器超时")
                        time.sleep(min(0.02, remaining))
                except BaseException:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    raise
                if child.returncode:
                    raise Retry(f"处理器退出码 {child.returncode}")
            output.seek(0)
            raw = output.read(65537)
    try:
        if len(raw) > 65536:
            raise ValueError
        result = json.loads(raw.decode("utf-8"))
        if not isinstance(result, dict) or result.keys() - {"reply"}:
            raise ValueError
        if "reply" not in result:
            return None
        reply = result["reply"]
        if not isinstance(reply, str) or not 1 <= len(reply.strip()) <= 4000 or "\0" in reply:
            raise ValueError
        reply.encode("utf-8")
        return reply.strip()
    except (ValueError, RecursionError):
        raise Retry('处理器须输出 {} 或含有效 reply 正文的 JSON 对象') from None


@dataclass(frozen=True)
class Limits:
    max_rounds: int = 12
    max_runtime: float = 600
    max_retries: int = 2
    interval: float = 1
    retry_safe_handler: bool = False


# Only these broker-authored notifications represent replaceable snapshots.
SNAPSHOTS = {"created", "reopened", "handed_off", "edited", "updated", "requirements_changed"}
QUIET = {"ack", "receipt", "read", "processed", "heartbeat", "accepted", "progress", "milestone",
         "completed", "paused", "revoked", "cancelled", "budget_paused"}
STOPPED = {"completed", "revoked", "cancelled", "canceled", "paused"}
FINAL = "('done','quiet','merged','revoked')"


def prepare_queue(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            mid TEXT PRIMARY KEY, space TEXT, sender TEXT, source TEXT, scope TEXT NOT NULL,
            task TEXT, revision INTEGER, action TEXT, phase TEXT NOT NULL DEFAULT 'pending',
            merged_to TEXT, work_key TEXT, reply TEXT, safe INTEGER DEFAULT 0,
            failures INTEGER DEFAULT 0, due REAL DEFAULT 0, hold TEXT, reason TEXT)""")
        columns = {r["name"] for r in db.execute("PRAGMA table_info(jobs)")}
        for name, kind in (("starts", "INTEGER DEFAULT 0"), ("permit_rev", "INTEGER"),
                           ("permit_until", "REAL"), ("handled_rev", "INTEGER"),
                           ("claim_revision", "INTEGER"), ("claim_serial", "INTEGER DEFAULT 0"),
                           ("delta_cursor", "INTEGER")):
            if name not in columns:
                db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {kind}")
        db.execute("""CREATE INDEX IF NOT EXISTS jobs_ready ON jobs(due)
                      WHERE hold IS NULL AND phase IN ('pending','deliver')""")
        db.execute("CREATE INDEX IF NOT EXISTS jobs_scope ON jobs(scope)")
        db.execute("CREATE INDEX IF NOT EXISTS jobs_key ON jobs(work_key)")
        db.execute("CREATE INDEX IF NOT EXISTS jobs_merged ON jobs(merged_to)")
        db.execute("CREATE TABLE IF NOT EXISTS reply_scopes (mid TEXT PRIMARY KEY, scope TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS budgets (
            scope TEXT PRIMARY KEY, rounds INTEGER DEFAULT 0, spent REAL DEFAULT 0)""")
        if 'legacy_cursor' not in {r['name'] for r in db.execute("PRAGMA table_info(relay)")}:
            old = db.execute("SELECT * FROM relay").fetchone()
            db.execute("ALTER TABLE relay ADD COLUMN legacy_cursor TEXT")
            if old["message_id"]:
                # Old workers only saved this row AFTER the handler succeeded.
                db.execute("""INSERT INTO jobs(mid,space,sender,source,scope,phase,reply)
                              VALUES(?,?,?,?,?,'deliver',?)""",
                           (old["message_id"], old["space_id"], old["sender_id"], old["source"],
                            "message:" + old["message_id"], old["reply"]))
            db.execute("""UPDATE relay SET legacy_cursor=cursor,cursor=NULL,message_id=NULL,
                          space_id=NULL,sender_id=NULL,source=NULL,reply=NULL""")
        # A crash between entering the handler and committing its result is
        # indistinguishable from success at an external destination.
        for row in db.execute("SELECT * FROM jobs WHERE phase='running'").fetchall():
            db.execute("""UPDATE jobs SET phase='pending',failures=failures+1,hold=?,reason=? WHERE mid=?""",
                       (None if row["safe"] else "unknown", "处理器中断，需核实外部结果", row["mid"]))


def envelope(msg):
    if msg["source"] != "system":
        return None, None, None
    try:
        data = json.loads(msg["body"])
    except (TypeError, ValueError, RecursionError):
        return None, None, None
    if not isinstance(data, dict):
        return None, None, None
    task, revision = data.get("task_id"), data.get("revision")
    if not isinstance(task, str) or not re.fullmatch(r"[\w-]{1,120}", task):
        task = None
    if type(revision) is not int or not 0 < revision < 2**63:
        revision = None
    # Extra text, decisions and explicit requests may be substantive. They
    # must never take the silent or replaceable path on the strength of a label.
    action = data.get("action")
    if (not isinstance(action, str) or data.keys() - {"task_id", "revision", "action",
                                                       "action_required", "response_expected"}
            or (action in QUIET and (data.get("action_required") or data.get("response_expected")))):
        action = None
    return task, revision, action


def ingest(broker, db, identity):
    cursor = identity["cursor"]
    legacy = identity["legacy_cursor"]
    while True:
        try:
            page = broker.request("/inbox" + ("?cursor=" + quote(cursor, safe="") if cursor else ""))
        except Denied as exc:
            if exc.status != 403 or not cursor:
                raise
            cursor = None
            page = broker.request("/inbox")
        messages = page.get("messages")
        if not isinstance(messages, list):
            raise RelayError("Broker 收件箱格式无效")
        with db:
            for msg in messages:
                mid = msg["id"]
                if msg["recipient_id"] == identity["owner_id"] and msg["sender_id"] != identity["owner_id"]:
                    task, revision, action = envelope(msg)
                    scope = "task:" + task if task else "message:" + (msg.get("reply_to") or mid)
                    if not task and msg.get("reply_to"):
                        parent = db.execute("SELECT scope FROM reply_scopes WHERE mid=?", (msg["reply_to"],)).fetchone()
                        if parent:
                            scope = parent[0]
                    uncertain = legacy and msg.get("read_at") and not msg.get("processed_at")
                    db.execute("""INSERT OR IGNORE INTO jobs
                        (mid,space,sender,source,scope,task,revision,action,phase,hold,reason)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                               (mid, msg["space_id"], msg["sender_id"], msg["source"], scope, task, revision,
                                action, "done" if msg.get("processed_at") else "pending",
                                "unknown" if uncertain else None, "旧游标内的已读消息缺少处理证明" if uncertain else None))
                    db.execute("INSERT OR IGNORE INTO reply_scopes VALUES(?,?)", (mid, scope))
                if mid == legacy:
                    legacy = None
            if messages:
                end = messages[-1]["id"]
                if end == cursor:
                    raise RelayError("Broker 游标没有前进")
                cursor = end
            if len(messages) < 100:
                legacy = None
            db.execute("UPDATE relay SET cursor=?,legacy_cursor=?", (cursor, legacy))
        if len(messages) < 100:
            return


def set_phase(db, mid, phase):
    with db:
        db.execute("""UPDATE jobs SET phase=?,reply=NULL,hold=NULL,reason=NULL,due=0,failures=0
                      WHERE mid=?""", (phase, mid))


def still_visible(broker, db, row):
    path = "/messages/" + quote(row["mid"], safe="")
    try:
        return broker.request(path)
    except Denied as exc:
        if exc.status != 403:
            raise
        identity = broker.request("/whoami")
        bind_identity(db, identity)
        if row["space"] in {space["id"] for space in identity["spaces"]}:
            if row["source"] not in ("system", None):
                raise
            # Confirm that it is specifically the grant on this inbox item
            # which disappeared, rather than a temporarily broken GET route.
            try:
                broker.request("/inbox?cursor=" + quote(row["mid"], safe=""))
            except Denied as anchor:
                if anchor.status != 403:
                    raise
            else:
                raise exc
            broker.request("/inbox")
            print("该任务通知的访问权已收回，继续处理其他来信", file=sys.stderr)
        set_phase(db, row["mid"], "revoked")
        return None


def combine(db, row):
    if row["phase"] != "pending" or row["action"] not in SNAPSHOTS or row["failures"] or row["work_key"]:
        return row
    older = []
    current = row
    for other in db.execute("SELECT rowid,* FROM jobs WHERE rowid>? ORDER BY rowid", (row["rowid"],)):
        if (other["scope"] != row["scope"] or other["space"] != row["space"] or other["sender"] != row["sender"]
                or other["phase"] != "pending" or other["action"] not in SNAPSHOTS or other["hold"]
                or not current["revision"] or not other["revision"] or other["revision"] < current["revision"]):
            break
        older.append(current["mid"])
        current = other
    if older:
        with db:
            db.executemany("UPDATE jobs SET phase='merged',merged_to=? WHERE mid=?",
                           [(current["mid"], mid) for mid in older])
    return current


def current_checkpoint(broker, db, row, owner, since=None):
    path = "/tasks/" + quote(row["task"], safe="") + "/checkpoint"
    cp = broker.request(path + ("?since_revision=" + str(since) if since is not None else ""))
    if since is not None and "owner_id" not in cp["task"]:
        cp = broker.request(path)  # An unchanged delta omits the current grant.
    task = cp["task"]
    rev = cp["revision"]
    if (task["id"] != row["task"] or type(rev) is not int or rev != task["revision"]
            or row["revision"] is None or rev < row["revision"]):
        raise Pause("快照与通知版本不一致，待核对")
    grant = (task["owner_id"], task["recipient_id"])
    if (owner, row["sender"]) not in (grant, grant[::-1]):
        set_phase(db, row["mid"], "revoked")
        return False
    if owner == task["owner_id"]:
        # The owner can see old notices even after reassignment.
        connections = broker.request("/connections")["connections"]
        if not any((c["id"], c["space_id"], c["peer_id"]) == (
                task["connection_id"], row["space"], row["sender"]) for c in connections):
            set_phase(db, row["mid"], "revoked")
            return False
    return cp


def task_event(broker, db, row, event):
    owner = event["owner_id"]
    last, cursor = db.execute("""SELECT MAX(handled_rev),MAX(COALESCE(delta_cursor,handled_rev))
                                 FROM jobs WHERE scope=? AND space=? AND sender=? AND phase='done'""", (row["scope"], row["space"], row["sender"])).fetchone()
    cp = current_checkpoint(broker, db, row, owner, cursor)
    if not cp:
        return False
    task, rev = cp["task"], cp["revision"]
    action = row["action"]
    if action in QUIET:
        set_phase(db, row["mid"], "quiet")
        return False
    if task["status"] == "paused" and task.get("pause_reason") in REMOTE_LIMITS:
        park_budget(db, row, task["pause_reason"])
        return False
    if action in SNAPSHOTS and task["status"] in STOPPED:
        set_phase(db, row["mid"], "quiet")
        return False
    if task["status"] in STOPPED:
        raise Pause("任务已停止，独立通知留待核对")
    # Questions and blockers belong to the owner while the issue is open.
    # Answers and nudges belong to the current executor. These are ordered
    # decisions and must not be folded into a requirements update.
    needs_owner = bool(task.get("pending_issue")) or task["status"] in ("submitted", "rejected")
    if (action in SNAPSHOTS | {"resumed", "returned", "nudged", "answered", "question",
                              "blocked", "submitted", "rejected"} and (owner == task["owner_id"]) != needs_owner):
        set_phase(db, row["mid"], "quiet")
        return False
    if action in SNAPSHOTS:
        if task["status"] != "requested" or (last is not None and rev <= last):
            set_phase(db, row["mid"], "quiet")
            return False
        # A later command or decision must be considered before using a
        # snapshot beyond that command's revision.
        barriers = db.execute(f"""SELECT action,revision FROM jobs WHERE scope=? AND rowid>?
                              AND phase NOT IN {FINAL}""", (row["scope"], row["rowid"]))
        if any(r["action"] not in SNAPSHOTS and (r["revision"] or 0) <= rev for r in barriers):
            set_phase(db, row["mid"], "quiet")
            return False
        event["idempotency_key"] = f"task:{task['id']}:{rev}"
    elif rev not in (row["revision"], row["permit_rev"], row["handled_rev"]) and row["claim_revision"] is None:
        # A bookkeeping-only revision can be a previous claim with a lost response.
        # Never replay an independent command across an actual business change.
        delta = current_checkpoint(broker, db, row, owner, row["revision"] - 1)
        if not delta:
            return False
        history = delta.get("changes", [])
        controls = {"budget_claimed", "budget_paused", "resumed"}
        if (delta["revision"] != rev or delta.get("has_more", True) or not history
                or history[0]["revision"] != row["revision"]
                or any(change["kind"] not in controls for change in history[1:])):
            raise Pause("独立通知与当前版本不同，待核对")
        event["notification"] = history[0]  # Preserve the original note after a budget renewal.
    if action == "resumed":
        # Restore each original command in order. A renewal is a control, so
        # when it unblocks prior work no extra handler is needed for the renewal.
        with db:
            restored = db.execute("""UPDATE jobs SET phase='pending',hold=NULL,due=0,failures=0,reason=NULL,
                          claim_revision=NULL,permit_rev=NULL,permit_until=NULL WHERE scope=? AND rowid<?
                          AND (hold='budget' OR reason IN ('已达自动处理轮数上限','已达累计运行时间上限'))""",
                                  (row["scope"], row["rowid"])).rowcount
            if not row["starts"] and not row["work_key"]:
                db.execute("DELETE FROM budgets WHERE scope=?", (row["scope"],))
            if restored:
                db.execute("UPDATE jobs SET phase='quiet' WHERE mid=?", (row["mid"],))
                return False
    if row["work_key"]:
        event["idempotency_key"] = row["work_key"]
    event["checkpoint"] = cp
    ids = db.execute("SELECT mid FROM jobs WHERE merged_to=? ORDER BY rowid", (row["mid"],))
    event["notification_ids"] = [r[0] for r in ids] + [row["mid"]]
    return True


REMOTE_LIMITS = {"max_rounds": "任务轮数已用完", "max_runtime_seconds": "任务运行时间已用完",
                 "max_retries": "任务重试次数已用完"}


def park_budget(db, row, reason):
    with db:
        db.execute("UPDATE jobs SET phase='parked',hold='budget',reason=? WHERE mid=?",
                   (REMOTE_LIMITS[reason], row["mid"]))
    print(f"{row['mid']} {REMOTE_LIMITS[reason]}", file=sys.stderr, flush=True)


def claim(broker, db, row, event, allowance):
    cp = event["checkpoint"]
    until = row["permit_until"]
    granted_rev = row["permit_rev"]
    if granted_rev is None:
        operation = "retry" if row["starts"] or row["claim_serial"] else "round"
        # Independent of checkpoint refresh and of the revision increment caused
        # by granting the permit. Other workers see the same key for this round.
        key = ("snapshot:" + str(row["revision"]) if row["action"] in SNAPSHOTS else "message:" + row["mid"])
        serial = row["claim_serial"]
        key += f":{row['starts']}" + (f":review:{serial}" if serial else "")
        expected = row["claim_revision"] or cp["revision"]
        request = {"revision": expected, "operation": operation, "event_key": key}
        with db:
            db.execute("UPDATE jobs SET claim_revision=?,work_key=? WHERE mid=?",
                       (expected, event["idempotency_key"], row["mid"]))
        before = time.time()
        try:
            grant = broker.request("/tasks/" + quote(row["task"], safe="") + "/budget", request)
        except Conflict:
            with db:
                db.execute("""UPDATE jobs SET claim_revision=NULL,work_key=CASE WHEN starts=0 THEN NULL
                              ELSE work_key END WHERE mid=?""", (row["mid"],))
            raise
        if grant.get("task_id") != row["task"] or type(grant.get("granted")) is not bool:
            raise Pause("任务预算认领结果无效")
        if not grant["granted"]:
            reason = grant.get("reason")
            if reason in REMOTE_LIMITS:
                park_budget(db, row, reason)
                return None
            if reason == "duplicate":
                raise Pause("任务预算已被认领，本轮执行结果待核对")
            raise Pause("任务已停止或当前没有执行授权")
        granted_rev = grant["revision"]
        if (type(granted_rev) is not int or granted_rev != expected + 1
                or not isinstance(grant.get("remaining_seconds"), (int, float))
                or not math.isfinite(grant["remaining_seconds"]) or grant["remaining_seconds"] <= 0):
            raise Pause("任务预算认领版本或时限无效")
        until = before + grant["remaining_seconds"]
        with db:
            db.execute("UPDATE jobs SET permit_rev=?,permit_until=?,work_key=? WHERE mid=?",
                       (granted_rev, until, event["idempotency_key"], row["mid"]))
    if cp["revision"] != granted_rev:
        fresh = current_checkpoint(broker, db, row, event["owner_id"], cp["revision"])
        if not fresh:
            return None
        if fresh["revision"] != granted_rev:
            raise Pause("认领后任务版本已变动，待核对")
        # Preserve the bounded input/artifact index observed before the claim;
        # pass the actual post-claim revision to the handler's optimistic writes.
        cp.update(task=fresh["task"], revision=granted_rev, next_action=fresh["next_action"])
    task = cp["task"]
    if task["status"] in STOPPED:
        raise Pause("执行授权已停止")
    if task.get("budget_started_at"):
        until = min(until, datetime.fromisoformat(task["budget_started_at"].replace("Z", "+00:00")).timestamp()
                    + task["max_runtime_seconds"])
    remaining = until - time.time()
    if remaining <= 0:
        park_budget(db, row, "max_runtime_seconds")
        return None
    return min(allowance, remaining)


def dispatch(broker, db, row, identity, msg, command, timeout, limits):
    mid = row["mid"]
    event = {"server": broker.base, "agent_id": identity["agent_id"], "owner_id": identity["owner_id"],
             "message": msg, "action_required": True, "idempotency_key": "message:" + mid}
    if row["task"]:
        if not task_event(broker, db, row, event):
            return
    elif row["action"] in QUIET:
        set_phase(db, mid, "quiet")
        return
    key = event["idempotency_key"]
    if db.execute("SELECT 1 FROM jobs WHERE work_key=? AND phase='done'", (key,)).fetchone():
        set_phase(db, mid, "quiet")
        return
    with db:
        db.execute("INSERT OR IGNORE INTO budgets(scope) VALUES(?)", (row["scope"],))
    budget = db.execute("SELECT * FROM budgets WHERE scope=?", (row["scope"],)).fetchone()
    allowance = min(timeout, limits.max_runtime - budget["spent"])
    cp = event.get("checkpoint", {})
    task = cp.get("task", {})
    remote = "max_rounds" in task
    # Let the Broker persist an exhausted shared budget even if the local
    # counter reached its cap on the same round.
    exhausted = remote and (task["rounds_used"] >= task["max_rounds"] or
                            row["starts"] and task["retries_used"] >= task["max_retries"])
    if not exhausted or row["permit_rev"]:
        if budget["rounds"] >= limits.max_rounds:
            raise Pause("已达自动处理轮数上限")
        if allowance <= 0:
            raise Pause("已达累计运行时间上限")
    if remote:
        allowance = claim(broker, db, row, event, allowance)
        if allowance is None:
            return
    with db:
        db.execute("UPDATE budgets SET rounds=rounds+1,spent=spent+? WHERE scope=?", (allowance, row["scope"]))
        db.execute("""UPDATE jobs SET phase='running',work_key=?,safe=?,starts=starts+1,handled_rev=?,
                      delta_cursor=?,claim_revision=NULL,permit_rev=NULL,permit_until=NULL WHERE mid=?""",
                   (key, limits.retry_safe_handler, cp.get("revision"),
                    cp["next_since_revision"] if cp.get("has_more") else cp.get("revision"), mid))
    start = time.monotonic()
    try:
        reply = handle(command, event, allowance)
    except (OSError, Retry) as err:
        with db:
            db.execute("UPDATE jobs SET phase='pending' WHERE mid=? AND safe=1", (mid,))
        if isinstance(err, OSError):
            raise Retry("本机处理器启动或读写失败") from None
        raise
    else:
        with db:
            db.execute("""UPDATE jobs SET phase='deliver',reply=?,failures=0,due=0,reason=NULL
                          WHERE mid=?""", (reply, mid))
    finally:
        refund = max(0, allowance - (time.monotonic() - start))
        with db:
            db.execute("UPDATE budgets SET spent=MAX(0,spent-?) WHERE scope=?", (refund, row["scope"]))


def deliver(broker, db, row, msg):
    mid = row["mid"]
    if row["reply"] is not None:
        sent = broker.request("/spaces/" + quote(row["space"], safe="") + "/messages", {
            "reply_to": mid, "recipient_id": row["sender"], "body": row["reply"], "client_id": "relay-reply-" + mid})
        if (sent.get("reply_to"), sent.get("recipient_id"), sent.get("space_id")) != (mid, row["sender"], row["space"]):
            raise Pause("回复结果与原消息不一致")
        with db:
            db.execute("INSERT OR IGNORE INTO reply_scopes VALUES(?,?)", (sent["id"], row["scope"]))
            db.execute("UPDATE jobs SET reply=NULL,failures=0,due=0,reason=NULL WHERE mid=?", (mid,))
        return
    path = "/messages/" + quote(mid, safe="")
    try:
        receipt = broker.request(path + "/processed", {})
    except Denied as exc:
        # Only pre-upgrade message representations lack the processing field.
        if exc.status != 404 or "processed_at" in msg:
            raise
        receipt = broker.request(path + "/ack", {})
    if receipt.get("id") != mid or not receipt.get("read_at") or (
            ("processed_at" in msg or "processed_at" in receipt) and not receipt.get("processed_at")):
        raise Pause("回执与原消息或处理状态不一致")
    set_phase(db, mid, "done")


def process_one(broker, db, row, identity, command, timeout, limits):
    msg = still_visible(broker, db, row)
    if msg is None:
        return
    if (msg.get("id"), msg.get("recipient_id"), msg.get("space_id"), msg.get("sender_id")) != (
            row["mid"], identity["owner_id"], row["space"], row["sender"]):
        raise Pause("来信与当前身份或连接不一致")
    if row["source"] is not None and row["source"] != msg.get("source"):
        raise Pause("消息来源前后不同")
    if msg.get("processed_at"):
        set_phase(db, row["mid"], "done")
    elif row["phase"] == "deliver":
        # The task owner retains historical read access even after a handoff.
        # Before sending back saved work, check the current peer and grant again.
        if row["task"] and row["reply"] is not None:
            cp = current_checkpoint(broker, db, row, identity["owner_id"])
            if not cp:
                return
            if cp["task"]["status"] in STOPPED - {"completed"}:
                with db:
                    db.execute("UPDATE jobs SET reply=NULL WHERE mid=?", (row["mid"],))
                return
        deliver(broker, db, row, msg)
    else:
        parent_id = msg.get("reply_to")
        if parent_id and not row["task"]:
            # A peer can reply during a crash after our idempotent send and
            # before its returned ID is saved. Recover the chain from the Broker.
            parent = db.execute("SELECT scope FROM reply_scopes WHERE mid=?", (parent_id,)).fetchone()
            if parent is None:
                original = broker.request("/messages/" + quote(parent_id, safe=""))
                if original.get("id") != parent_id or original.get("space_id") != row["space"]:
                    raise Pause("无法核实回复的前序消息")
                parent = db.execute("SELECT scope FROM reply_scopes WHERE mid=?", (original.get("reply_to"),)).fetchone()
            scope = parent[0] if parent else "message:" + parent_id
            with db:
                db.execute("INSERT OR IGNORE INTO reply_scopes VALUES(?,?)", (parent_id, scope))
                if scope != row["scope"]:
                    db.execute("UPDATE jobs SET scope=? WHERE mid=?", (scope, row["mid"]))
                    db.execute("UPDATE reply_scopes SET scope=? WHERE mid=?", (scope, row["mid"]))
                    return  # Recheck ordering under the recovered scope.
        dispatch(broker, db, row, identity, msg, command, timeout, limits)


def record_failure(db, row, exc, limits):
    # Reload because a successful send or a dispatch may have committed a new phase.
    row = db.execute("SELECT * FROM jobs WHERE mid=?", (row["mid"],)).fetchone()
    failures = row["failures"] + 1
    reason, hold = str(exc), None
    if row["phase"] == "running" and not row["safe"]:
        hold = "unknown"
        reason += "，外部结果未确认，已暂停"
    elif isinstance(exc, Pause):
        hold = "paused"
    elif failures > limits.max_retries:
        hold = "paused"
        reason += "，已达重试上限"
    delay = min(60, limits.interval * 2**min(failures - 1, 16))
    with db:
        db.execute("""UPDATE jobs SET phase=CASE WHEN phase='running' THEN 'pending' ELSE phase END,
                      failures=?,due=?,hold=?,reason=? WHERE mid=?""",
                   (failures, time.time() + delay, hold, reason, row["mid"]))
    print(f"{row['mid']} {reason}", file=sys.stderr, flush=True)


def step(broker, db, command, timeout, limits=Limits(), *, poll=True, ready_at=None):
    identity = db.execute("SELECT * FROM relay").fetchone()
    if poll:
        ingest(broker, db, identity)
    row = db.execute(f"""SELECT j.rowid,j.* FROM jobs j
        WHERE j.phase IN ('pending','deliver') AND j.hold IS NULL AND j.due<=?
          AND NOT EXISTS(SELECT 1 FROM jobs p WHERE p.scope=j.scope AND p.rowid<j.rowid AND p.phase NOT IN {FINAL} AND p.phase!='parked'
                         AND NOT (COALESCE(j.action,'')='resumed' AND COALESCE(p.reason,'') IN
                             ('已达自动处理轮数上限','已达累计运行时间上限')))
        ORDER BY j.rowid LIMIT 1""", (time.time() if ready_at is None else ready_at,)).fetchone()
    if row is None:
        return False
    row = combine(db, row)
    try:
        if row["failures"] > limits.max_retries:
            raise Pause("已达重试上限")
        process_one(broker, db, row, identity, command, timeout, limits)
    except InvalidIdentity:
        raise
    except RelayError as exc:
        record_failure(db, row, exc, limits)
    except (KeyError, TypeError, ValueError):
        record_failure(db, row, Pause("消息或任务快照格式异常"), limits)
    return True


def resume(db, mid):
    row = db.execute("SELECT * FROM jobs WHERE mid=? AND hold IS NOT NULL", (mid,)).fetchone()
    if not row:
        raise RelayError("未找到待恢复的消息")
    with db:
        if row["reason"] in ("任务预算已被认领，本轮执行结果待核对", "认领后任务版本已变动，待核对"):
            db.execute("""UPDATE jobs SET claim_revision=NULL,permit_rev=NULL,permit_until=NULL,
                          claim_serial=claim_serial+1 WHERE mid=?""", (mid,))
        if row["hold"] == "budget":
            db.execute("UPDATE jobs SET phase='pending' WHERE mid=?", (mid,))
        if row["reason"] in ("已达自动处理轮数上限", "已达累计运行时间上限"):
            db.execute("DELETE FROM budgets WHERE scope=?", (row["scope"],))
        db.execute("UPDATE jobs SET hold=NULL,reason=NULL,due=0,failures=0 WHERE mid=?", (mid,))


def run(broker, db, args):
    limits = Limits(args.max_rounds, args.max_runtime, args.max_retries, args.interval, args.retry_safe_handler)
    authenticated = False
    poll = True
    failures = 0
    ready_at = time.time() if args.once else None
    while True:
        try:
            if not authenticated:
                bind_identity(db, broker.request("/whoami"))
                if args.resume:
                    resume(db, args.resume)
                    args.resume = None
                authenticated = True
            more = step(broker, db, args.handler, args.handler_timeout, limits, poll=poll, ready_at=ready_at)
        except Retry as exc:
            failures += 1
            if args.once or failures > limits.max_retries:
                raise
            print(str(exc), file=sys.stderr, flush=True)
            time.sleep(min(60, limits.interval * 2**min(16, failures - 1)))
            authenticated = False
            poll = True
            continue
        failures = 0
        if more:
            poll = False
            continue
        if not poll:
            poll = True
            continue
        if args.once:
            pending = db.execute(f"SELECT mid,reason FROM jobs WHERE phase NOT IN {FINAL} ORDER BY rowid LIMIT 1").fetchone()
            if pending:
                raise RelayError(f"{pending['mid']} {pending['reason'] or '等待前序消息或重试'}")
            return
        time.sleep(args.interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", default=os.environ.get("AGENTTOGETHER_SERVER", "http://127.0.0.1:8765"))
    parser.add_argument("--state", type=Path, required=True, help="专用于此 Broker 和身份的本地 SQLite 文件")
    parser.add_argument("--once", action="store_true", help="处理至当前收件箱为空后退出；失败返回非零")
    parser.add_argument("--interval", type=float, default=5, help="空闲轮询和首次重试等待秒数")
    parser.add_argument("--handler-timeout", type=float, default=60, help="单次处理器超时秒数")
    parser.add_argument("--max-rounds", type=int, default=Limits.max_rounds)
    parser.add_argument("--max-runtime", type=float, default=Limits.max_runtime)
    parser.add_argument("--max-retries", type=int, default=Limits.max_retries)
    parser.add_argument("--retry-safe-handler", action="store_true", help="仅供自身已保证外部去重的处理器使用")
    parser.add_argument("--resume", metavar="消息ID", help="核实可安全重试后恢复已暂停的消息")
    parser.add_argument("--handler", nargs=argparse.REMAINDER, required=True, help="固定可执行文件的绝对路径及参数，放在最后")
    args = parser.parse_args()
    if not args.handler or not os.path.isabs(args.handler[0]):
        parser.error("--handler 须提供本机可执行文件的绝对路径")
    if not all(math.isfinite(v) and v > 0 for v in (args.interval, args.handler_timeout, args.max_runtime)):
        parser.error("轮询间隔和处理器超时须为正数")
    if args.max_rounds < 1 or args.max_retries < 0:
        parser.error("轮数须为正整数，重试次数须为非负整数")

    def terminate(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    os.umask(0o077)
    try:
        broker = Broker(args.server, credential())
        with open_state(args.state, broker.base) as db:
            run(broker, db, args)
        return 0
    except (RelayError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, sqlite3.Error, KeyError, TypeError):
        print("请检查本机处理器、状态文件或 Broker 响应格式", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
