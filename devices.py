"""Pair a read-only desktop installation with one owner and replay owner-scoped references."""
import re
import secrets
import time

from native import Native, only, utc
from storage import Problem, digest, field, now, uid
from tasks import TaskView

PLATFORMS = ("macos", "windows", "windows-wsl", "linux")
PAIR_TTL = 300
PAGE = 64
FIELDS = "id,name,platform,paired_at,last_seen,revoked_at"
NATIVE_PERMISSIONS = ("native:discover", "native:collaborate", "native:respond",
                      "native:status", "native:manage", "native:usage")

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_devices (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
  name TEXT NOT NULL, platform TEXT NOT NULL, token_hash TEXT UNIQUE,
  paired_at TEXT NOT NULL, last_seen TEXT, revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS owner_devices ON product_devices(owner);
CREATE TABLE IF NOT EXISTS device_pairings (
  code_hash TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
  name TEXT NOT NULL, platform TEXT NOT NULL, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS install_approvals (
  code_hash TEXT PRIMARY KEY, device_id TEXT NOT NULL REFERENCES product_devices(id) ON DELETE CASCADE,
  installation_id TEXT NOT NULL, name TEXT NOT NULL, expires REAL NOT NULL, UNIQUE(device_id,installation_id)
);
CREATE TABLE IF NOT EXISTS plugin_pairings (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
  secret_hash TEXT NOT NULL UNIQUE, check_hash TEXT NOT NULL, platform TEXT NOT NULL,
  server TEXT NOT NULL, expires REAL NOT NULL, with_hooks INTEGER NOT NULL, browser_hash TEXT,
  device_id TEXT REFERENCES product_devices(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS product_installations (
  device_id TEXT NOT NULL REFERENCES product_devices(id) ON DELETE CASCADE,
  installation_id TEXT NOT NULL, actor TEXT NOT NULL REFERENCES native_credentials(id) ON DELETE CASCADE,
  name TEXT NOT NULL, token_hash TEXT UNIQUE, created_at TEXT NOT NULL, first_success_at TEXT,
  last_seen TEXT, revoked_at TEXT, PRIMARY KEY(device_id,installation_id)
);
CREATE TABLE IF NOT EXISTS plugin_install_keys (
  pairing TEXT PRIMARY KEY REFERENCES plugin_pairings(id) ON DELETE CASCADE, token_hash TEXT NOT NULL UNIQUE
);
CREATE TRIGGER IF NOT EXISTS release_unused_plugin_device AFTER DELETE ON plugin_pairings
WHEN OLD.device_id IS NOT NULL BEGIN
  DELETE FROM install_approvals WHERE device_id=OLD.device_id AND installation_id=OLD.id;
  DELETE FROM product_devices WHERE id=OLD.device_id AND token_hash IS NULL
    AND NOT EXISTS (SELECT 1 FROM product_installations WHERE device_id=OLD.device_id)
    AND NOT EXISTS (SELECT 1 FROM install_approvals WHERE device_id=OLD.device_id);
END;
CREATE TABLE IF NOT EXISTS native_install_sources (
  handle TEXT PRIMARY KEY REFERENCES native_items(handle) ON DELETE CASCADE,
  device_id TEXT NOT NULL, installation_id TEXT NOT NULL, epoch TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS installations_actor ON product_installations(actor);
CREATE TABLE IF NOT EXISTS product_events (
  owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE, cursor INTEGER NOT NULL,
  kind TEXT NOT NULL, object_id TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL,
  occurred_at TEXT NOT NULL, read_at TEXT, read_of INTEGER, PRIMARY KEY(owner,cursor)
);
CREATE TABLE IF NOT EXISTS native_probe_times (
  actor TEXT PRIMARY KEY REFERENCES native_credentials(id) ON DELETE CASCADE,
  first_success_at TEXT NOT NULL, last_seen TEXT NOT NULL
);
"""


def install(con):
    con.executescript(SCHEMA)
    if "read_of" not in {r["name"] for r in con.execute("PRAGMA table_info(product_events)")}:
        con.execute("ALTER TABLE product_events ADD COLUMN read_of INTEGER")
    if "epoch" not in {r["name"] for r in con.execute("PRAGMA table_info(product_installations)")}:
        con.execute("ALTER TABLE product_installations ADD COLUMN epoch TEXT")
    # Only opaque references enter the log. Business and notification records commit together.
    for table, key, owner, peer in (("tasks", "id", "owner_id", "recipient_id"),
                                     ("native_items", "handle", "owner", "peer_id")):
        kind = "task" if table == "tasks" else "approval"
        for suffix, operation in (("new", "INSERT"), ("revision", "UPDATE OF revision")):
            when = "WHEN NEW.revision != OLD.revision" if suffix == "revision" else ""
            inserts = []
            for column in (owner, peer):
                deliverable = " AND NEW.delivered_at IS NOT NULL" if kind == "approval" and column == peer else ""
                inserts.append(f"""INSERT INTO product_events
                    (owner,cursor,kind,object_id,revision,status,occurred_at)
                    SELECT NEW.{column},COALESCE(MAX(cursor),0)+1,'{kind}',NEW.{key},NEW.revision,NEW.status,
                    strftime('%Y-%m-%dT%H:%M:%fZ','now') FROM product_events WHERE owner=NEW.{column}
                    HAVING NEW.{column} IS NOT NULL{deliverable};""")
            con.executescript(f"""CREATE TRIGGER IF NOT EXISTS product_{table}_{suffix} AFTER {operation} ON {table}
                {when} BEGIN {' '.join(inserts)} END;""")


def agents(s):
    items = []
    rest = s.agent_info(s.owner)
    if rest:
        items.append(dict(rest, adapter="rest"))
    native = s.one("""SELECT c.id,c.name,c.hash IS NOT NULL AS active,
        p.first_success_at,p.last_seen FROM native_credentials c
        LEFT JOIN native_probe_times p ON p.actor=c.id WHERE c.owner=?""", s.owner)
    if native:
        installations = s.all("""SELECT i.device_id,i.installation_id,i.epoch,i.name,i.created_at,i.first_success_at,
            i.last_seen,COALESCE(d.revoked_at,i.revoked_at) AS revoked_at,d.name AS device_name,d.platform
            FROM product_installations i JOIN product_devices d ON d.id=i.device_id WHERE i.actor=? ORDER BY i.created_at""", native["id"])
        active = bool(native["active"]) or any(i["revoked_at"] is None for i in installations)
        first = [r["first_success_at"] for r in [dict(native), *installations] if r["first_success_at"]]
        last = [r["last_seen"] for r in [dict(native), *installations] if r["last_seen"]]
        items.append(dict(dict(native), active=active, first_success_at=min(first, default=None),
                          last_seen=max(last, default=None), adapter="native", installations=installations,
                          verified_platform=None, verified_at=None, revoked_at=None))
    return {"agents": items}


def issue(s, data):
    only(data, "name", "platform")
    name = field(data, "name", 80)
    platform = field(data, "platform", 24)
    if platform not in PLATFORMS:
        raise Problem(400, "请选择受支持的操作系统")
    code = secrets.token_urlsafe(16)
    expires = time.time() + PAIR_TTL
    s.run("DELETE FROM device_pairings WHERE expires<=?", time.time())
    s.run("INSERT INTO device_pairings VALUES(?,?,?,?,?)", digest(code), s.owner, name, platform, expires)
    return {"code": code, "expires_at": utc(expires)}


def redeem(s, data):
    only(data, "code")
    code = field(data, "code", 100)
    row = s.one("SELECT * FROM device_pairings WHERE code_hash=? AND expires>?", digest(code), time.time())
    if not row:
        raise Problem(403, "配对码无效、已使用或已过期")
    device_id = uid()
    token = "at_device_" + secrets.token_urlsafe(32)
    stamp = now()
    s.run("INSERT INTO product_devices VALUES(?,?,?,?,?,?,?,NULL)", device_id, row["owner"],
          row["name"], row["platform"], digest(token), stamp, stamp)
    s.run("DELETE FROM device_pairings WHERE code_hash=?", row["code_hash"])
    return {"device_id": device_id, "owner_id": row["owner"], "token": token}


def revoke(s, device_id):
    row = s.one("SELECT revoked_at FROM product_devices WHERE id=? AND owner=?", device_id, s.owner)
    if not row:
        raise Problem(404, "找不到你的设备")
    s.run("UPDATE product_devices SET revoked_at=COALESCE(revoked_at,?),token_hash=NULL WHERE id=?", now(), device_id)
    return {"id": device_id, "revoked": True}


def revoke_installation(s, device_id, iid, data):
    only(data, "epoch")
    row = s.one("""SELECT i.epoch,i.revoked_at FROM product_installations i
        JOIN product_devices d ON d.id=i.device_id
        WHERE d.owner=? AND i.device_id=? AND i.installation_id=?""", s.owner, device_id, iid)
    if not row:
        raise Problem(404, "找不到此安装")
    if "epoch" not in data or data["epoch"] != row["epoch"]:
        raise Problem(409, "安装授权已更新，请重新核对")
    if not row["revoked_at"]:
        s.run("UPDATE product_installations SET revoked_at=?,token_hash=NULL WHERE device_id=? AND installation_id=?",
              now(), device_id, iid)
        s.run("DELETE FROM install_approvals WHERE device_id=? AND installation_id=?", device_id, iid)
    return {"revoked": True}


def visible(s, row):
    if row["kind"] == "task":
        return bool(s.one(f"SELECT 1 FROM tasks t WHERE t.id=? AND {TaskView.visibility}",
                          row["object_id"], s.owner, s.owner))
    native = Native(s)
    try:
        return native.visible(native.item(row["object_id"]))
    except Problem as exc:
        if exc.status != 404:
            raise
        return False


def highest(s):
    return s.one("SELECT COALESCE(MAX(cursor),0) AS n FROM product_events WHERE owner=?", s.owner)["n"]


def events(s, after):
    if not re.fullmatch(r"0|[1-9][0-9]{0,17}", after):
        raise Problem(400, "同步位置无效")
    after = int(after)
    if after > highest(s):
        raise Problem(409, "同步位置已失效，请重新读取当前状态")
    rows = s.all("""SELECT cursor,kind,object_id,revision,status,occurred_at,read_at,read_of FROM product_events
        WHERE owner=? AND cursor>? ORDER BY cursor LIMIT ?""", s.owner, after, PAGE + 1)
    page = rows[:PAGE]
    return {"events": [dict(row, route=f"/#{row['kind']}/{row['object_id']}") for row in page if visible(s, row)],
            "cursor": page[-1]["cursor"] if page else after, "more": len(rows) > PAGE}


def mark_read(s, data):
    only(data, "cursor")
    cursor = data.get("cursor")
    if type(cursor) is not int or not 1 <= cursor < 10**18:
        raise Problem(400, "请指定通知")
    row = s.one("SELECT * FROM product_events WHERE owner=? AND cursor=?", s.owner, cursor)
    if not row or not visible(s, row):
        raise Problem(404, "找不到可读通知")
    stamp = row["read_at"] or now()
    if not row["read_at"]:
        s.run("UPDATE product_events SET read_at=? WHERE owner=? AND cursor=?", stamp, s.owner, cursor)
        s.run("""INSERT INTO product_events(owner,cursor,kind,object_id,revision,status,occurred_at,read_at,read_of)
                SELECT ?,COALESCE(MAX(cursor),0)+1,?,?,?,?,?,?,? FROM product_events WHERE owner=?""",
              s.owner, row["kind"], row["object_id"], row["revision"], row["status"], stamp, stamp, cursor, s.owner)
    return {"cursor": cursor, "read_at": stamp}


def snapshot(s, device):
    # Materialise metadata only, using the exact same visibility methods as the human/agent views.
    tasks = [{k: row[k] for k in ("id", "title", "status", "revision", "updated_at", "latest_artifact_id")}
             for row in TaskView(s).list()["tasks"]]
    approvals = [{k: row[k] for k in ("handle", "kind", "direction", "peer_name", "status", "revision")}
                 for row in Native(s).list_items()]
    return dict(device_id=device["id"], owner_id=s.owner, cursor=highest(s),
                **agents(s), **s.connections(), tasks=tasks, approvals=approvals)


def device_request(s, method, path, bearer, query, data):
    if method == "POST" and path == "/api/device/redeem":
        if bearer is not None:
            raise Problem(403, "请仅用单次配对码建立设备连接")
        return redeem(s, data)
    if not bearer or not bearer.startswith("at_device_"):
        raise Problem(401, "请先配对此设备")
    device = s.one("SELECT id,owner FROM product_devices WHERE token_hash=? AND revoked_at IS NULL", digest(bearer))
    if not device:
        raise Problem(401, "设备已断开，请重新配对")
    s.user = s.one("SELECT * FROM users WHERE id=?", device["owner"])
    s.run("UPDATE product_devices SET last_seen=? WHERE id=?", now(), device["id"])
    if path == "/api/device/bind" and method == "POST":
        return bind_installation(s, device, data)
    if path == "/api/device/snapshot" and method == "GET":
        return snapshot(s, device)
    if path == "/api/device/events" and method == "GET":
        values = query.get("after", ["0"])
        if len(values) != 1:
            raise Problem(400, "请指定唯一同步位置")
        return events(s, values[0])
    if path == "/api/device/read" and method == "POST":
        return mark_read(s, data)
    raise Problem(404, "未知设备操作")


def installation_id(data):
    value = field(data, "installation_id", 64)
    if not re.fullmatch(r"[a-fA-F0-9]{32}", value):
        raise Problem(400, "请使用发现计划中的安装标识")
    return value


def start_plugin_pairing(s, data, server):
    only(data, "account", "platform", "server", "with_hooks", "credential_hash")
    account = field(data, "account", 100).lower()
    platform = field(data, "platform", 24)
    hooks = data.get("with_hooks", False)
    if type(hooks) is not bool:
        raise Problem(400, "请指定是否附带原会话提醒")
    if platform not in PLATFORMS or ("server" in data and data["server"] != server):
        raise Problem(400, "平台或协作服务与此管理入口的配置不符")
    owner = s.one("SELECT id FROM users WHERE username=? AND demo_group IS NULL", account)
    if not owner:
        raise Problem(404, "请填写此管理服务上已注册的本人账号")
    pairing = secrets.token_hex(16)
    secret = secrets.token_urlsafe(32)
    check = f"{secrets.randbelow(100_000_000):08d}"
    expires = time.time() + PAIR_TTL
    s.run("DELETE FROM plugin_pairings WHERE expires<=?", time.time())
    s.run("""INSERT INTO plugin_pairings(id,owner,secret_hash,check_hash,platform,server,expires,with_hooks)
             VALUES(?,?,?,?,?,?,?,?)""", pairing, owner["id"], digest(secret), digest(check), platform, server, expires, hooks)
    if "credential_hash" in data:
        fingerprint = field(data, "credential_hash", 64)
        if (not re.fullmatch("[a-f0-9]{64}", fingerprint)
                or s.one("SELECT 1 FROM plugin_install_keys WHERE token_hash=?", fingerprint)
                or s.one("SELECT 1 FROM product_installations WHERE token_hash=?", fingerprint)):
            raise Problem(400, "需要独立的新安装凭据")
        s.run("INSERT INTO plugin_install_keys VALUES(?,?)", pairing, fingerprint)
    return dict(pairing=pairing, secret=secret, check=check, server=server, expires_at=utc(expires))


def review_plugin_pairing(s, action, data):
    s.human()
    only(data, "pairing", *(("check",) if action == "approve" else ()))
    row = s.one("""SELECT * FROM plugin_pairings WHERE id=? AND owner=? AND expires>?
                   AND device_id IS NULL""", field(data, "pairing", 64), s.owner, time.time())
    if not row:
        raise Problem(404, "本账号没有这项待确认的安装，请核对账号或重新发起")
    if action == "review":
        return dict(account=s.user["username"], name=s.user["name"], platform=row["platform"],
                    server=row["server"], permissions=NATIVE_PERMISSIONS, with_hooks=bool(row["with_hooks"]),
                    expires_at=utc(row["expires"]))
    if action == "deny":
        s.run("DELETE FROM plugin_pairings WHERE id=?", row["id"])
        return {"denied": True}
    if not secrets.compare_digest(digest(field(data, "check", 8)), row["check_hash"]):
        raise Problem(403, "请核对启动命令显示的 8 位确认码")
    # This device is only a revocation anchor. It has no device bearer, even after approval.
    device = uid()
    name = "Codex 协作插件"
    s.run("""INSERT INTO product_devices(id,owner,name,platform,paired_at) VALUES(?,?,?,?,?)""",
          device, s.owner, name, row["platform"], now())
    s.run("INSERT INTO install_approvals VALUES(?,?,?,?,?)",
          row["secret_hash"], device, row["id"], name, row["expires"])
    s.run("UPDATE plugin_pairings SET device_id=? WHERE id=?", device, row["id"])
    return {"approved": True}


def plugin_login(s, data):
    only(data, "pairing", "username", "password")
    s.login(data)
    pairing = field(data, "pairing", 64)
    row = s.one("SELECT 1 FROM plugin_pairings WHERE id=? AND owner=? AND expires>? AND device_id IS NULL",
                pairing, s.owner, time.time())
    if not row:
        raise Problem(404, "请使用启动命令中指定的本人账号")
    # Keep only a short, pairing-specific session. The ordinary login in other tabs stays intact.
    s.run("DELETE FROM sessions WHERE hash=?", digest(s.new_session))
    s.run("UPDATE plugin_pairings SET browser_hash=? WHERE id=?", digest(s.new_session), pairing)
    return {"ok": True}


def plugin_reviewer(s, pairing, cookie, session):
    if cookie:
        s.user = s.one("""SELECT u.* FROM plugin_pairings p JOIN users u ON u.id=p.owner
                          WHERE p.id=? AND p.browser_hash=? AND p.expires>?""", pairing, digest(cookie), time.time())
    if not s.user:
        s.authenticate(None, session)


def exchange_plugin_pairing(s, data, action="exchange"):
    only(data, "pairing", "secret")
    secret = field(data, "secret", 100)
    iid = field(data, "pairing", 64)
    row = s.one("""SELECT p.*,k.token_hash AS prepared FROM plugin_pairings p
                   LEFT JOIN plugin_install_keys k ON k.pairing=p.id WHERE p.id=?""", iid)
    if action == "cancel" and not row:
        return {"closed": True}
    if row and not secrets.compare_digest(row["secret_hash"], digest(secret)):
        raise Problem(403, "配对凭证无效")
    if action == "cancel":
        s.run("DELETE FROM plugin_pairings WHERE id=?", iid)
        return {"closed": True}
    if row and row["expires"] <= time.time():
        row = None
    if not row:
        raise Problem(403, "配对已结束或兑换凭证无效，请重新发起")
    if not row["device_id"]:
        return {"pending": True}
    device = s.one("SELECT id FROM product_devices WHERE id=? AND revoked_at IS NULL", row["device_id"])
    if not device:
        raise Problem(403, "此配对设备已撤销")
    if action == "ready":
        if not row["prepared"] or not s.one("SELECT 1 FROM install_approvals WHERE code_hash=?", row["secret_hash"]):
            raise Problem(403, "没有此安装的有效授权")
        return {"approved": True, "owner_id": row["owner"], "device_id": device["id"]}
    s.user = s.one("SELECT * FROM users WHERE id=?", row["owner"])
    # bind_installation consumes the owner's grant in the same BEGIN IMMEDIATE transaction.
    result = bind_installation(s, device, {"installation_id": row["id"], "code": secret}, row["prepared"])
    s.run("DELETE FROM plugin_pairings WHERE id=?", row["id"])
    return dict(result, device_id=device["id"])


def plugin_receipt(s, data, retire=False):
    only(data, "pairing", "token")
    iid = field(data, "pairing", 64)
    token = field(data, "token", 100)
    if not re.fullmatch(r"at_install_[A-Za-z0-9_-]{43}", token):
        raise Problem(400, "安装凭据格式无效")
    row = s.one("""SELECT i.device_id,i.actor,d.owner FROM product_installations i
                   JOIN product_devices d ON d.id=i.device_id WHERE i.installation_id=?
                   AND i.token_hash=? AND i.revoked_at IS NULL AND d.revoked_at IS NULL""", iid, digest(token))
    if not row:
        if retire and s.one("""SELECT 1 FROM product_installations i JOIN product_devices d ON d.id=i.device_id
                               WHERE i.installation_id=? AND i.revoked_at IS NULL AND d.revoked_at IS NULL
                               AND i.token_hash IS NOT NULL""", iid):
            raise Problem(409, "本机凭据与这项有效安装不符，请在本人管理页核对")
        return {"active": False}
    if retire:
        s.user = s.one("SELECT * FROM users WHERE id=?", row["owner"])
        epoch = s.one("SELECT epoch FROM product_installations WHERE device_id=? AND installation_id=?", row["device_id"], iid)
        revoke_installation(s, row["device_id"], iid, dict(epoch))
        s.run("""UPDATE product_devices SET revoked_at=COALESCE(revoked_at,?)
                 WHERE id=? AND token_hash IS NULL AND NOT EXISTS
                 (SELECT 1 FROM product_installations WHERE device_id=? AND revoked_at IS NULL)
                 AND NOT EXISTS (SELECT 1 FROM install_approvals WHERE device_id=?)""",
              now(), row["device_id"], row["device_id"], row["device_id"])
        return {"active": False}
    return dict(active=True, device_id=row["device_id"], agent_id=row["actor"], owner_id=row["owner"], installation_id=iid)


def authorize_installation(s, device_id, data):
    only(data, "installation_id", "name")
    iid = installation_id(data)
    name = field(data, "name", 80)
    if not s.one("SELECT 1 FROM product_devices WHERE id=? AND owner=? AND revoked_at IS NULL", device_id, s.owner):
        raise Problem(404, "此设备未配对或已撤销")
    code = secrets.token_urlsafe(24)
    expires = time.time() + PAIR_TTL
    s.run("DELETE FROM install_approvals WHERE expires<=? OR (device_id=? AND installation_id=?)",
          time.time(), device_id, iid)
    s.run("INSERT INTO install_approvals VALUES(?,?,?,?,?)", digest(code), device_id, iid, name, expires)
    return {"code": code, "expires_at": utc(expires)}


def bind_installation(s, device, data, prepared_hash=None):
    only(data, "installation_id", "code")
    iid = installation_id(data)
    approval = s.one("""SELECT * FROM install_approvals WHERE code_hash=? AND device_id=?
        AND installation_id=? AND expires>?""", digest(field(data, "code", 128)), device["id"], iid, time.time())
    if not approval:
        raise Problem(403, "此授权不属于当前设备或安装，或已失效")
    actor = s.one("SELECT id FROM native_credentials WHERE owner=?", s.owner)
    actor_id = actor["id"] if actor else uid()
    if not actor:
        s.run("INSERT INTO native_credentials(id,owner,name) VALUES(?,?,?)", actor_id, s.owner, approval["name"])
    token = None if prepared_hash else "at_install_" + secrets.token_urlsafe(32)
    s.run("""INSERT INTO product_installations(device_id,installation_id,actor,name,token_hash,created_at,epoch)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(device_id,installation_id) DO UPDATE SET
        token_hash=excluded.token_hash,name=excluded.name,created_at=excluded.created_at,epoch=excluded.epoch,
        first_success_at=NULL,last_seen=NULL,revoked_at=NULL""", device["id"], iid, actor_id,
        approval["name"], prepared_hash or digest(token), now(), uid())
    s.run("DELETE FROM install_approvals WHERE code_hash=?", approval["code_hash"])
    result = {"agent_id": actor_id, "owner_id": s.owner, "installation_id": iid}
    if token is not None:
        result["token"] = token
    return result


def lookup_actor(s, token):
    row = s.one("""SELECT i.device_id,i.installation_id,i.epoch,c.id,c.owner,c.name FROM product_installations i
        JOIN product_devices d ON d.id=i.device_id AND d.revoked_at IS NULL JOIN native_credentials c ON c.id=i.actor
        WHERE i.token_hash=? AND i.revoked_at IS NULL""", digest(token))
    if row:
        stamp = now()
        s.run("UPDATE product_installations SET first_success_at=COALESCE(first_success_at,?),last_seen=? "
              "WHERE device_id=? AND installation_id=?", stamp, stamp, row["device_id"], row["installation_id"])
    return row


ACTIVE_ACTOR = """SELECT c.id FROM native_credentials c WHERE c.owner=? AND
  (c.hash IS NOT NULL OR EXISTS (SELECT 1 FROM product_installations i JOIN product_devices d ON d.id=i.device_id
  WHERE i.actor=c.id AND i.revoked_at IS NULL AND d.revoked_at IS NULL))"""
