#!/usr/bin/env python3
"""本地主动发件箱。入队时在线绑定地址，到期后由 run 投递。"""
import argparse
from contextlib import closing, contextmanager
import fcntl
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from agent import NoRedirect, server_address
from mcp_stdio import credential


class OutboxError(Exception):
    pass


class Retry(OutboxError):
    pass


class Rejected(OutboxError):
    """The Broker refused this particular fixed-address submission."""


class Broker:
    def __init__(self, server):
        self.base, local = server_address(server)
        self.token = credential()
        self.opener = build_opener(NoRedirect(), ProxyHandler({}) if local else ProxyHandler())

    def request(self, path, data=None):
        request = Request(self.base + "/api" + path,
                          data=None if data is None else json.dumps(data).encode("utf-8"),
                          headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=15) as response:
                if response.headers.get_content_type() != "application/json":
                    raise Retry("未取得 Broker 的 JSON 回应")
                result = json.load(response)
                if not isinstance(result, dict):
                    raise Retry("Broker 回应格式无效")
                return result
        except HTTPError as exc:
            with exc:
                code = exc.code
            if code in (408, 429) or 500 <= code <= 599:
                raise Retry(f"Broker 暂不可用（HTTP {code}）") from None
            if path == "/connections/send" and code in (400, 403, 404, 409):
                raise Rejected(f"固定地址投递被拒绝（HTTP {code}）") from None
            raise OutboxError(f"Broker 请求失败（HTTP {code}）") from None
        except (URLError, OSError, HTTPException, ValueError):
            raise Retry("连接中断或未取得完整回应") from None


@contextmanager
def open_queue(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise OutboxError("发件箱须为当前用户拥有的 0600 普通文件")
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS outbox_identity (
                id INTEGER PRIMARY KEY CHECK(id=1), server TEXT NOT NULL, owner_id TEXT NOT NULL, agent_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS outbox (
                client_id TEXT PRIMARY KEY, connection_id TEXT NOT NULL, expected_recipient_id TEXT NOT NULL,
                space_id TEXT NOT NULL, body TEXT NOT NULL, due_at REAL NOT NULL,
                status TEXT NOT NULL, message_id TEXT, error TEXT);
            CREATE INDEX IF NOT EXISTS outbox_due ON outbox(status, due_at);
        """)
        yield db


def emit(row):
    print(json.dumps(dict(row), ensure_ascii=False), flush=True)


SUMMARY = "client_id, connection_id, expected_recipient_id, due_at, status, message_id, error"


def show_item(db, key):
    emit(db.execute(f"SELECT {SUMMARY} FROM outbox WHERE client_id=?", (key,)).fetchone())


def check_server(db, server):
    binding = db.execute("SELECT server, owner_id, agent_id FROM outbox_identity").fetchone()
    if binding and binding["server"] != server:
        raise OutboxError("发件箱绑定了另一个 Broker，请核对服务地址")
    return binding


def identity(db, broker):
    binding = check_server(db, broker.base)
    who = broker.request("/whoami")
    owner, agent = who.get("owner_id"), who.get("agent_id")
    if not all(isinstance(v, str) and v for v in (owner, agent)):
        raise OutboxError("无法核实发件身份")
    scope = (broker.base, owner, agent)
    if binding and tuple(binding) != scope:
        raise OutboxError("发件箱绑定了另一身份，请核对 Agent 凭据")
    return scope


def enqueue(db, broker, args):
    body = args.body.strip()
    if not 1 <= len(body) <= 4000 or "\0" in body:
        raise OutboxError("正文须为 1 至 4000 字")
    scope = identity(db, broker)
    if args.alias is not None:
        peer = broker.request("/connections/resolve?" + urlencode({"alias": args.alias}))
    else:
        peers = broker.request("/connections")["connections"]
        peer = next((p for p in peers if p["id"] == args.connection_id), {})
    if not all(isinstance(peer.get(k), str) and peer[k] for k in ("id", "peer_id", "space_id")):
        raise OutboxError("无法核实有效连接")
    if args.expected_recipient_id is not None and args.expected_recipient_id != peer["peer_id"]:
        raise OutboxError("连接与预期收件人不符")
    key = str(uuid4())
    with db:
        # Concurrent first enqueues can bind this file only once.
        db.execute("INSERT OR IGNORE INTO outbox_identity VALUES (1,?,?,?)", scope)
        if tuple(check_server(db, broker.base)) != scope:
            raise OutboxError("发件箱绑定了另一身份")
        db.execute("""INSERT INTO outbox(client_id,connection_id,expected_recipient_id,space_id,body,due_at,status)
                      VALUES(?,?,?,?,?,?,'queued')""",
                   (key, peer["id"], peer["peer_id"], peer["space_id"], body, time.time() + args.delay))
    show_item(db, key)


def manage(db, action, key):
    allowed, target = {
        "pause": (("queued",), "paused"), "resume": (("paused",), "queued"),
        "cancel": (("queued", "paused"), "cancelled"),
    }[action]
    slots = ",".join("?" for _ in allowed)
    with db:
        updated = db.execute(f"UPDATE outbox SET status=? WHERE client_id=? AND status IN ({slots})",
                             (target, key, *allowed))
        if not updated.rowcount:
            raise OutboxError("找不到可执行此操作的发件项，请用 list 查看状态")
    show_item(db, key)


def deliver(db, broker, row, owner):
    key = row["client_id"]
    with db:
        # Commit before POST. A crash from here on leaves an idempotent retry,
        # and a concurrent pause/cancel either wins here or reports failure.
        claimed = db.execute("""UPDATE outbox SET status='sending' WHERE client_id=?
                                AND status IN ('queued','sending')""", (key,))
        if not claimed.rowcount:
            return True
    payload = {k: row[k] for k in ("connection_id", "expected_recipient_id", "client_id", "body")}
    try:
        msg = broker.request("/connections/send", payload)
    except Rejected as exc:
        with db:
            db.execute("UPDATE outbox SET status='blocked', error=? WHERE client_id=?", (str(exc), key))
        show_item(db, key)
        return False
    expected = (owner, row["expected_recipient_id"], row["space_id"], row["body"])
    if (not isinstance(msg.get("id"), str) or not msg["id"]
            or tuple(msg.get(k) for k in ("sender_id", "recipient_id", "space_id", "body")) != expected):
        raise OutboxError("Broker 回执与发件项不符，已保留原编号，请核对服务")
    with db:
        db.execute("UPDATE outbox SET status='sent', message_id=? WHERE client_id=?", (msg["id"], key))
    show_item(db, key)
    return True


def run(db, broker, args):
    with open(str(args.state) + ".lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OutboxError("此发件箱已有投递进程") from None
        check_server(db, broker.base)
        delay = args.interval
        ok = True
        while True:
            row = db.execute("""SELECT * FROM outbox WHERE status IN ('queued','sending') AND due_at<=?
                                ORDER BY due_at, rowid LIMIT 1""", (time.time(),)).fetchone()
            if row is None:
                if args.once:
                    return 0 if ok else 1
                time.sleep(args.interval)
                continue
            try:
                _, owner, _ = identity(db, broker)
                if not deliver(db, broker, row, owner):
                    ok = False
            except Retry as exc:
                if args.once:
                    raise
                print(f"{exc}，{delay:g} 秒后重试", file=sys.stderr, flush=True)
                time.sleep(delay)
                delay = min(2 * delay, max(60, args.interval))
            else:
                delay = args.interval


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default=os.environ.get("AGENTTOGETHER_SERVER", "http://127.0.0.1:8765"))
    parser.add_argument("--state", type=Path, required=True, help="此身份专用的本地 SQLite 发件箱")
    commands = parser.add_subparsers(dest="action", required=True)
    add = commands.add_parser("enqueue", help="在线核对身份和收件人后入队")
    address = add.add_mutually_exclusive_group(required=True)
    address.add_argument("--alias")
    address.add_argument("--connection-id")
    add.add_argument("--expected-recipient-id")
    add.add_argument("--delay", type=float, default=0, help="延时秒数")
    add.add_argument("body", help="消息正文")
    runner = commands.add_parser("run", help="投递到期发件项")
    runner.add_argument("--once", action="store_true", help="处理当前到期项后退出")
    runner.add_argument("--interval", type=float, default=5, help="轮询及初次重试间隔（秒）")
    commands.add_parser("list", help="列出本地发件项")
    for name in ("pause", "resume", "cancel"):
        commands.add_parser(name).add_argument("client_id")
    args = parser.parse_args()
    if args.action == "enqueue":
        if args.connection_id is not None and not args.expected_recipient_id:
            parser.error("--connection-id 需要同时提供 --expected-recipient-id")
        if not math.isfinite(args.delay) or args.delay < 0:
            parser.error("--delay 须为非负有限秒数")
    if args.action == "run" and (not math.isfinite(args.interval) or args.interval <= 0):
        parser.error("--interval 须为正有限秒数")

    os.umask(0o077)
    try:
        with open_queue(args.state) as db:
            if args.action == "enqueue":
                enqueue(db, Broker(args.server), args)
            elif args.action == "run":
                return run(db, Broker(args.server), args)
            elif args.action == "list":
                for row in db.execute(f"SELECT {SUMMARY} FROM outbox ORDER BY due_at, rowid"):
                    emit(row)
            else:
                manage(db, args.action, args.client_id)
        return 0
    except (OutboxError, ValueError) as exc:
        print(exc, file=sys.stderr)
    except (OSError, sqlite3.Error, KeyError, TypeError):
        print("请检查本地发件箱或 Broker 回应格式", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
