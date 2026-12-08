"""Persistence and authorization rules shared by the website and REST connector."""
import hashlib
import json
import re
import secrets
import sqlite3
import time
import unicodedata
import uuid
from datetime import datetime, timezone


class Problem(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def uid():
    return str(uuid.uuid4())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


def field(data, name, limit, *, optional=False, trim=True):
    value = data.get(name, "" if optional else None)
    if not isinstance(value, str):
        raise Problem(400, f"请填写 {name}")
    if trim:
        value = value.strip()
    if len(value) > limit or (not value and not optional) or "\x00" in value:
        raise Problem(400, f"{name} 长度应在 {0 if optional else 1} 到 {limit} 字之间")
    return value


def connect(path):
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def task_visible_to(viewer_sql, *, notice=False):
    """Trusted SQL expression for the viewer; t denotes the task, m the optional notice."""
    space = "c.space_id=m.space_id" if notice else "c.space_id IS NOT NULL"
    return f"""(t.owner_id={viewer_sql} OR (t.recipient_id={viewer_sql} AND t.status!='revoked' AND EXISTS (
               SELECT 1 FROM connections c WHERE c.id=t.connection_id AND c.revoked_at IS NULL
               AND {space} AND ((c.inviter_id=t.owner_id AND c.acceptor_id=t.recipient_id)
               OR (c.acceptor_id=t.owner_id AND c.inviter_id=t.recipient_id)))))"""


def task_notice_visible(viewer_sql):
    """Apply to messages AS m alongside space membership and addressee checks.

    Pass a trusted viewer column (e.g. a.owner_id in relay.overview) or a bound
    SQL parameter. Aliases t and c are local to the authorization subqueries.
    The owner retains history; a recipient needs the Task's current connection.
    """
    return f"""(m.task_id IS NULL OR EXISTS (SELECT 1 FROM tasks t WHERE t.id=m.task_id
               AND {task_visible_to(viewer_sql, notice=True)}))"""


def init_db(path):
    from native import SCHEMA as native_schema
    con = connect(path)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
          salt TEXT, passhash TEXT, demo_group TEXT, created REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS agents (id TEXT PRIMARY KEY, owner TEXT NOT NULL UNIQUE REFERENCES users ON DELETE CASCADE,
          name TEXT NOT NULL, hash TEXT UNIQUE, last_seen TEXT,
          created_at TEXT, first_success_at TEXT, revoked_at TEXT);
        CREATE TABLE IF NOT EXISTS spaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
          owner_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE, created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS members (space TEXT NOT NULL REFERENCES spaces ON DELETE CASCADE,
          user_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE, PRIMARY KEY(space,user_id));
        CREATE TABLE IF NOT EXISTS invites (hash TEXT PRIMARY KEY, space TEXT NOT NULL UNIQUE REFERENCES spaces ON DELETE CASCADE, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, space_id TEXT NOT NULL REFERENCES spaces ON DELETE CASCADE,
          sender TEXT NOT NULL REFERENCES users ON DELETE CASCADE, recipient_id TEXT REFERENCES users ON DELETE CASCADE,
          reply_to TEXT REFERENCES messages(id) ON DELETE SET NULL, body TEXT NOT NULL, client_id TEXT NOT NULL, by_name TEXT NOT NULL,
          source TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(space_id,sender,source,client_id));
        CREATE INDEX IF NOT EXISTS space_messages ON messages(space_id,created_at);
        CREATE TABLE IF NOT EXISTS receipts (message TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
          reader TEXT NOT NULL REFERENCES users ON DELETE CASCADE, read_at TEXT NOT NULL, PRIMARY KEY(message,reader));
        CREATE TABLE IF NOT EXISTS message_processing (
          message TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
          reader TEXT NOT NULL REFERENCES users ON DELETE CASCADE, processed_at TEXT NOT NULL,
          PRIMARY KEY(message,reader));
        CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, space TEXT NOT NULL REFERENCES spaces ON DELETE CASCADE,
          title TEXT NOT NULL, detail TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL,
          by_name TEXT NOT NULL, source TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS member_index ON members(user_id);
        CREATE TABLE IF NOT EXISTS connections (
          id TEXT PRIMARY KEY, invite_hash TEXT NOT NULL UNIQUE,
          inviter_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE, invite_alias TEXT NOT NULL,
          expires REAL NOT NULL, acceptor_id TEXT REFERENCES users ON DELETE CASCADE,
          space_id TEXT UNIQUE REFERENCES spaces ON DELETE SET NULL, revoked_at TEXT,
          CHECK(acceptor_id IS NULL OR acceptor_id != inviter_id)
        );
        CREATE TABLE IF NOT EXISTS connection_aliases (
          space_id TEXT NOT NULL REFERENCES spaces ON DELETE CASCADE,
          owner_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
          peer_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE, alias TEXT NOT NULL, alias_key TEXT NOT NULL,
          PRIMARY KEY(owner_id,alias_key), UNIQUE(owner_id,peer_id), UNIQUE(space_id,owner_id)
        );
        CREATE TABLE IF NOT EXISTS tasks (
          id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
          client_id TEXT NOT NULL, creation_hash TEXT NOT NULL, connection_id TEXT NOT NULL,
          recipient_id TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL,
          constraints TEXT NOT NULL, acceptance_criteria TEXT NOT NULL, status TEXT NOT NULL,
          revision INTEGER NOT NULL, updated_by TEXT NOT NULL, updated_by_agent_id TEXT NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL, latest_artifact_id TEXT,
          UNIQUE(owner_id, client_id)
        );
        CREATE INDEX IF NOT EXISTS tasks_recipient ON tasks(recipient_id, connection_id);
        CREATE TABLE IF NOT EXISTS task_events (
          task_id TEXT NOT NULL REFERENCES tasks ON DELETE CASCADE, revision INTEGER NOT NULL,
          kind TEXT NOT NULL, note TEXT NOT NULL, snapshot TEXT NOT NULL,
          PRIMARY KEY(task_id,revision)
        );
        CREATE TABLE IF NOT EXISTS task_request_refs (
          task_id TEXT NOT NULL, revision INTEGER NOT NULL, request_id TEXT NOT NULL, operation TEXT NOT NULL,
          PRIMARY KEY(task_id,revision),
          FOREIGN KEY(task_id,revision) REFERENCES task_events(task_id,revision) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS task_artifacts (
          id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks ON DELETE CASCADE,
          revision INTEGER NOT NULL, name TEXT NOT NULL, media_type TEXT NOT NULL, content TEXT NOT NULL, sha256 TEXT NOT NULL,
          size_bytes INTEGER NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(task_id, revision)
        );
        CREATE TABLE IF NOT EXISTS task_budget_claims (
          task_id TEXT NOT NULL REFERENCES tasks ON DELETE CASCADE, event_key TEXT NOT NULL,
          operation TEXT NOT NULL, requester_id TEXT NOT NULL, connection_id TEXT NOT NULL,
          PRIMARY KEY(task_id,event_key)
        );
        """)
        con.executescript(native_schema)
        from native_claims import SCHEMA as claim_schema
        con.executescript(claim_schema)
        from devices import install
        install(con)
        with con:
            con.execute("BEGIN IMMEDIATE")
            task_columns = {r["name"] for r in con.execute("PRAGMA table_info(tasks)")}
            for name, declaration in {
                "notify": "INTEGER NOT NULL DEFAULT 0 CHECK(notify IN (0,1))",
                "report_policy": "TEXT NOT NULL DEFAULT 'results_exceptions'",
                "max_rounds": "INTEGER NOT NULL DEFAULT 12",
                "max_runtime_seconds": "INTEGER NOT NULL DEFAULT 1800",
                "max_retries": "INTEGER NOT NULL DEFAULT 2",
                "rounds_used": "INTEGER NOT NULL DEFAULT 0", "retries_used": "INTEGER NOT NULL DEFAULT 0",
                "budget_started_at": "TEXT", "paused_from": "TEXT", "pause_reason": "TEXT",
                "nudge_count": "INTEGER NOT NULL DEFAULT 0", "last_nudged_at": "TEXT",
                "pending_issue": "TEXT", "actor_kind": "TEXT NOT NULL DEFAULT 'host'",
                "input_refs": "TEXT NOT NULL DEFAULT '[]'",
            }.items():
                if name not in task_columns:
                    con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {declaration}")
            if "task_id" not in {r["name"] for r in con.execute("PRAGMA table_info(messages)")}:
                con.execute("ALTER TABLE messages ADD COLUMN task_id TEXT REFERENCES tasks(id) ON DELETE CASCADE")
            con.execute("CREATE INDEX IF NOT EXISTS task_notice_index ON messages(task_id) WHERE task_id IS NOT NULL")
            columns = {row["name"] for row in con.execute("PRAGMA table_info(agents)")}
            for name in ("created_at", "first_success_at", "revoked_at", "verified_platform", "verified_at", "verification_ref"):
                if name not in columns:
                    con.execute(f"ALTER TABLE agents ADD COLUMN {name} TEXT")
            if "revoked_at" not in {row["name"] for row in con.execute("PRAGMA table_info(connections)")}:
                con.execute("ALTER TABLE connections ADD COLUMN revoked_at TEXT")
                con.execute("DROP TRIGGER IF EXISTS connection_members_only")
                con.execute("DROP TRIGGER IF EXISTS close_connection_on_leave")
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='connection_send_keys'").fetchone():
                # Keys belong to the sender. Deleting a former recipient's account
                # must not redirect a queued retry to the alias's new recipient.
                con.execute("""CREATE TABLE connection_send_keys (
                               owner_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE, alias_key TEXT NOT NULL,
                               client_id TEXT NOT NULL, space_id TEXT NOT NULL, PRIMARY KEY(owner_id,alias_key,client_id))""")
                # A message already sent in a live two-party space may be retried
                # through the alias entry point after a local broker upgrade.
                con.execute("""INSERT INTO connection_send_keys SELECT m.sender,a.alias_key,m.client_id,m.space_id
                               FROM connection_aliases a JOIN messages m ON m.space_id=a.space_id AND m.sender=a.owner_id
                               AND m.recipient_id=a.peer_id WHERE m.source='agent'""")
            # Membership gates all legacy content routes. Close both sides in the
            # same transaction while keeping the original space and its contents.
            con.execute("""CREATE TRIGGER IF NOT EXISTS connection_members_only BEFORE INSERT ON members
                           WHEN EXISTS (SELECT 1 FROM connections WHERE space_id=NEW.space
                             AND (revoked_at IS NOT NULL OR NEW.user_id NOT IN (inviter_id,acceptor_id)))
                           BEGIN SELECT RAISE(ABORT, '连接空间仅限有效连接的双方'); END""")
            con.execute("""CREATE TRIGGER IF NOT EXISTS close_connection_on_leave AFTER DELETE ON members
                           WHEN EXISTS (SELECT 1 FROM connections WHERE space_id=OLD.space AND revoked_at IS NULL)
                           BEGIN
                             UPDATE connections SET revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE space_id=OLD.space;
                             DELETE FROM connection_aliases WHERE space_id=OLD.space;
                             DELETE FROM invites WHERE space=OLD.space;
                             DELETE FROM members WHERE space=OLD.space;
                           END""")
    finally:
        con.close()


class Service:
    def __init__(self, con):
        self.con = con
        self.user = self.agent = None
        self.native = False
        self.new_session = None
        self.clear_session = False
        self.request_ref = None

    def record_task_request(self, task_id, revision):
        if self.request_ref:
            self.run("INSERT INTO task_request_refs(task_id,revision,request_id,operation) VALUES(?,?,?,?)",
                     task_id, revision, *self.request_ref)

    def one(self, sql, *params):
        return self.con.execute(sql, params).fetchone()

    def all(self, sql, *params):
        return [dict(row) for row in self.con.execute(sql, params)]

    def run(self, sql, *params):
        return self.con.execute(sql, params)

    def authenticate(self, bearer, session):
        if bearer is not None:
            if bearer.startswith("at_install_"):
                from devices import lookup_actor
                self.agent = lookup_actor(self, bearer)
                if self.agent:
                    self.native = True
                    self.user = self.one("SELECT * FROM users WHERE id=?", self.agent["owner"])
                    return
            if bearer.startswith("at_native_"):
                self.agent = self.one("SELECT id,owner,name FROM native_credentials WHERE hash=?", digest(bearer))
                if self.agent:
                    stamp = now()
                    self.run("""INSERT INTO native_probe_times VALUES(?,?,?) ON CONFLICT(actor) DO UPDATE SET
                                last_seen=excluded.last_seen""", self.agent["id"], stamp, stamp)
                    self.native = True
                    self.user = self.one("SELECT * FROM users WHERE id=?", self.agent["owner"])
                    return
            self.agent = self.one("SELECT * FROM agents WHERE hash=?", digest(bearer))
            if self.agent:
                self.user = self.one("SELECT * FROM users WHERE id=?", self.agent["owner"])
                # The request transaction rolls this observation back on dispatch failure.
                # A legacy last_seen supplies no evidence of the first call's time.
                stamp = now()
                self.run("""UPDATE agents SET first_success_at=CASE WHEN last_seen IS NULL THEN ?
                            ELSE first_success_at END, last_seen=? WHERE id=?""", stamp, stamp, self.agent["id"])
        elif session:
            self.user = self.one("SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.hash=? AND s.expires>?", digest(session), time.time())
        if not self.user:
            raise Problem(401, "请重新登录或检查接入凭据")

    @property
    def owner(self):
        return self.user["id"]

    def human(self):
        if self.agent:
            raise Problem(403, "此操作需要本人在网页确认")

    def new_user(self, name, username, salt=None, hashed=None, group=None):
        user_id = uid()
        try:
            self.run("INSERT INTO users VALUES(?,?,?,?,?,?,?)", user_id, name, username, salt, hashed, group, time.time())
        except sqlite3.IntegrityError:
            raise Problem(409, "这个用户名已被使用") from None
        return self.one("SELECT * FROM users WHERE id=?", user_id)

    def session(self):
        secret = secrets.token_urlsafe(32)
        self.run("DELETE FROM sessions WHERE expires <= ?", time.time())
        self.run("INSERT INTO sessions VALUES(?,?,?)", digest(secret), self.owner, time.time() + 86400 * (1 if self.user["demo_group"] else 7))
        self.new_session = secret

    def register(self, data):
        name = field(data, "name", 40)
        username = field(data, "username", 100).lower()
        if not re.fullmatch(r"[\w.@+-]{2,100}", username):
            raise Problem(400, "用户名至少 2 个字符，可用文字、数字、邮箱或下划线")
        password = field(data, "password", 256, trim=False)
        if len(password) < 8:
            raise Problem(400, "密码至少需要 8 个字符")
        salt = secrets.token_hex(16)
        self.user = self.new_user(name, username, salt, password_hash(password, salt))
        self.session()
        return self.me()

    def login(self, data):
        username = field(data, "username", 100)
        password = field(data, "password", 256, trim=False)
        user = self.one("SELECT * FROM users WHERE username=? AND demo_group IS NULL", username)
        salt = user["salt"] if user else "0" * 32
        hashed = password_hash(password, salt)
        if not user or not secrets.compare_digest(hashed, user["passhash"]):
            raise Problem(401, "用户名或密码有误")
        self.user = user
        self.session()
        return self.me()

    def agent_info(self, owner):
        agent = self.one("""SELECT id,name,hash IS NOT NULL AS active,created_at,first_success_at,last_seen,revoked_at,verified_platform,verified_at
                            FROM agents WHERE owner=?""", owner)
        return dict(agent, active=bool(agent["active"])) if agent else None

    def me(self):
        return dict(id=self.owner, name=self.user["name"], username=self.user["username"],
                    demo=bool(self.user["demo_group"]), agent=self.agent_info(self.owner))

    def set_agent(self, data):
        self.human()
        name = field(data, "name", 60)
        token = secrets.token_urlsafe(32)
        self.run("""INSERT INTO agents(id,owner,name,hash,created_at) VALUES(?,?,?,?,?)
                    ON CONFLICT(owner) DO UPDATE SET name=excluded.name,hash=excluded.hash,
                    created_at=excluded.created_at,first_success_at=NULL,last_seen=NULL,revoked_at=NULL,
                    verified_platform=NULL,verified_at=NULL,verification_ref=NULL""",
                 uid(), self.owner, name, digest(token), now())
        return dict(self.agent_info(self.owner), token=token)

    def native_credential(self, data, *, revoke=False):
        self.human()
        if revoke:
            self.run("UPDATE product_installations SET token_hash=NULL,revoked_at=? WHERE revoked_at IS NULL "
                     "AND actor IN (SELECT id FROM native_credentials WHERE owner=?)", now(), self.owner)
            self.run("DELETE FROM install_approvals WHERE device_id IN (SELECT id FROM product_devices WHERE owner=?)", self.owner)
            self.run("UPDATE native_credentials SET hash=NULL WHERE owner=?", self.owner)
            self.run("""UPDATE native_grants SET status='revoked',revision=revision+1
                        WHERE owner=? AND status!='revoked'""", self.owner)
            self.run("""UPDATE native_items SET status='revoked',revision=revision+1 WHERE owner=?
                        AND status NOT IN ('revoked','expired','denied','cancelled')""", self.owner)
            return {"ok": True}
        name = field(data, "name", 60)
        token = "at_native_" + secrets.token_urlsafe(32)
        self.run("""INSERT INTO native_credentials(id,owner,name,hash) VALUES(?,?,?,?)
                    ON CONFLICT(owner) DO UPDATE SET name=excluded.name,hash=excluded.hash""",
                 uid(), self.owner, name, digest(token))
        self.run("DELETE FROM native_probe_times WHERE actor=(SELECT id FROM native_credentials WHERE owner=?)", self.owner)
        return dict(self.one("SELECT id,name FROM native_credentials WHERE owner=?", self.owner), token=token)

    def space(self, space_id, *, admin=False):
        row = self.one("""SELECT s.* FROM spaces s JOIN members m ON s.id=m.space
                          WHERE s.id=? AND m.user_id=?""", space_id, self.owner)
        if not row:
            raise Problem(403, "你没有访问这个空间的权限")
        if admin and row["owner_id"] != self.owner:
            raise Problem(403, "此操作需要空间创建者确认")
        return row

    def spaces(self):
        return self.all("""SELECT s.id,s.name,s.kind FROM spaces s JOIN members m ON s.id=m.space
                           WHERE m.user_id=? ORDER BY s.created,s.id""", self.owner)

    def create_space(self, data):
        self.human()
        space_id = uid()
        name = field(data, "name", 80)
        kind = field(data, "kind", 30, optional=True) or "自定义"
        self.run("INSERT INTO spaces VALUES(?,?,?,?,?)", space_id, name, kind, self.owner, now())
        self.run("INSERT INTO members VALUES(?,?)", space_id, self.owner)
        return dict(id=space_id, name=name, kind=kind)

    def members(self, space_id):
        users = self.all("""SELECT u.id,u.name FROM members m JOIN users u ON u.id=m.user_id
                            WHERE m.space=? ORDER BY m.rowid""", space_id)
        for user in users:
            user["agent"] = self.agent_info(user["id"])
        return users

    def invite(self, space_id):
        self.human()
        room = self.space(space_id, admin=True)
        if self.one("SELECT 1 FROM connections WHERE space_id=?", space_id):
            raise Problem(403, "专属连接空间仅限已接受连接的双方")
        if room["kind"] == "私聊" and self.one("SELECT count(*) FROM members WHERE space=?", space_id)[0] >= 2:
            raise Problem(409, "这段私聊已有两位成员")
        code = secrets.token_urlsafe(16)
        expires = time.time() + 86400
        self.run("INSERT OR REPLACE INTO invites VALUES(?,?,?)", digest(code), space_id, expires)
        return dict(code=code, expires_at=datetime.fromtimestamp(expires, timezone.utc).isoformat())

    def invite_row(self, code):
        row = self.one("""SELECT s.id,s.name,s.kind,u.name AS inviter,u.demo_group FROM invites i
                          JOIN spaces s ON s.id=i.space JOIN users u ON u.id=s.owner_id
                          WHERE i.hash=? AND i.expires>?
                          AND NOT EXISTS (SELECT 1 FROM connections c WHERE c.space_id=i.space)""", digest(code), time.time())
        if not row:
            raise Problem(404, "邀请已使用、已撤销或已过期")
        return row

    def join(self, data):
        self.human()
        code = field(data, "code", 100)
        row = self.invite_row(code)
        if self.user["demo_group"] != row["demo_group"]:
            raise Problem(403, "演示空间和个人空间各自独立")
        if self.one("SELECT 1 FROM members WHERE space=? AND user_id=?", row["id"], self.owner):
            return {"id": row["id"]}
        self.run("INSERT INTO members VALUES(?,?)", row["id"], self.owner)
        self.run("DELETE FROM invites WHERE hash=?", digest(code))
        return {"id": row["id"]}

    def leave(self, space_id):
        self.human()
        space = self.space(space_id)
        self.run("DELETE FROM members WHERE space=? AND user_id=?", space_id, self.owner)
        if self.one("SELECT 1 FROM connections WHERE space_id=?", space_id):
            return {"ok": True}
        if space["owner_id"] == self.owner:
            successor = self.one("SELECT user_id FROM members WHERE space=? ORDER BY rowid LIMIT 1", space_id)
            if successor:
                self.run("UPDATE spaces SET owner_id=? WHERE id=?", successor[0], space_id)
                self.run("DELETE FROM invites WHERE space=?", space_id)
            else:
                self.run("DELETE FROM spaces WHERE id=?", space_id)
        return {"ok": True}

    def delete_account(self, data):
        self.human()
        if not self.user["demo_group"]:
            password = field(data, "password", 256, trim=False)
            if not secrets.compare_digest(password_hash(password, self.user["salt"]), self.user["passhash"]):
                raise Problem(403, "密码有误")
        for space in self.spaces():
            self.leave(space["id"])
        self.run("DELETE FROM users WHERE id=?", self.owner)
        self.clear_session = True
        return {"ok": True}

    def author(self):
        return (self.agent["name"], "agent") if self.agent else (self.user["name"], "human")

    # Each address-book row is visible only from its owner's side.
    connection_fields = """SELECT c.id,a.alias,a.peer_id,u.name AS peer_name,a.space_id
                           FROM connection_aliases a JOIN connections c ON c.space_id=a.space_id
                           JOIN users u ON u.id=a.peer_id WHERE a.owner_id=?"""

    @staticmethod
    def alias_key(alias):
        return unicodedata.normalize("NFKC", alias).strip().casefold()

    def connections(self):
        return {"connections": self.all(self.connection_fields + " ORDER BY a.alias_key,c.id", self.owner)}

    def resolve_connection(self, data):
        alias = field(data, "alias", 80)
        row = self.one(self.connection_fields + " AND a.alias_key=?", self.owner, self.alias_key(alias))
        if not row:
            raise Problem(404, "找不到这个别名的有效连接")
        return dict(row)

    def bound_connection(self, data):
        """Verify a saved address in the same transaction as delivery or delegation."""
        if "alias" in data:
            raise Problem(400, "固定寻址只接受连接 ID 和预期收件人，请移除别名")
        connection_id = field(data, "connection_id", 120)
        recipient = field(data, "expected_recipient_id", 120)
        row = self.one(self.connection_fields + " AND c.id=? AND c.revoked_at IS NULL", self.owner, connection_id)
        if not row:
            raise Problem(404, "找不到这个有效连接")
        if row["peer_id"] != recipient:
            raise Problem(409, "此连接的对方与预期收件人不符，请核对保存的地址")
        return dict(row)

    def check_alias(self, owner, alias):
        if self.one("SELECT 1 FROM connection_aliases WHERE owner_id=? AND alias_key=?", owner, self.alias_key(alias)):
            if owner == self.owner:
                raise Problem(409, "这个别名已被使用，请选择另一个别名")
            raise Problem(409, "邀请方的别名已被使用，请对方换一个别名重新邀请")

    def connection_invite(self, data, *, check_legacy_alias=True):
        alias = field(data, "alias", 80) if "alias" in data else ""
        if alias and check_legacy_alias:
            self.check_alias(self.owner, alias)
        code = secrets.token_urlsafe(32)
        issued = time.time()
        expires = issued + 86400
        self.run("DELETE FROM connections WHERE acceptor_id IS NULL AND expires<=?", issued)
        self.run("INSERT INTO connections(id,invite_hash,inviter_id,invite_alias,expires) VALUES(?,?,?,?,?)",
                 uid(), digest(code), self.owner, alias, expires)
        return dict(code=code, expires_at=datetime.fromtimestamp(expires, timezone.utc).isoformat())

    def accept_connection(self, data, *, allow_retry=True):
        code = field(data, "code", 100)
        alias = field(data, "alias", 80) if "alias" in data else ""
        invite = self.one("""SELECT c.*,u.name,u.demo_group FROM connections c JOIN users u ON u.id=c.inviter_id
                             WHERE c.invite_hash=? AND c.expires>?""", digest(code), time.time())
        if not invite:
            raise Problem(404, "邀请已使用、已撤销或已过期")
        if invite["acceptor_id"] is not None:
            if not allow_retry or invite["acceptor_id"] != self.owner or invite["revoked_at"] or not invite["space_id"]:
                raise Problem(404, "邀请已使用、已撤销或已过期")
            row = self.one(self.connection_fields + " AND c.id=?", self.owner, invite["id"])
            if alias and self.alias_key(alias) != self.alias_key(row["alias"]):
                raise Problem(409, "此邀请已用另一个别名接受")
            return dict(row)
        inviter = invite["inviter_id"]
        if inviter == self.owner:
            raise Problem(403, "请由另一位 Agent 接受邀请")
        if self.user["demo_group"] != invite["demo_group"]:
            raise Problem(403, "演示账号和个人账号各自独立")
        if self.one("SELECT 1 FROM connection_aliases WHERE owner_id=? AND peer_id=?", self.owner, inviter):
            raise Problem(409, "双方已有有效连接")
        own_alias = alias or invite["name"]
        other_alias = invite["invite_alias"] or self.user["name"]
        self.check_alias(self.owner, own_alias)
        self.check_alias(inviter, other_alias)

        # The handler's BEGIN IMMEDIATE makes code redemption, both aliases and
        # both memberships one durable decision, including concurrent retries.
        space_id = uid()
        self.run("INSERT INTO spaces VALUES(?,?,?,?,?)", space_id, "、".join((invite["name"], self.user["name"])),
                 "私聊", inviter, now())
        self.run("UPDATE connections SET space_id=?,acceptor_id=?,invite_alias='' WHERE id=?", space_id, self.owner, invite["id"])
        for owner, peer, label in ((inviter, self.owner, other_alias), (self.owner, inviter, own_alias)):
            self.run("INSERT INTO members VALUES(?,?)", space_id, owner)
            self.run("INSERT INTO connection_aliases(space_id,owner_id,peer_id,alias,alias_key) VALUES(?,?,?,?,?)",
                     space_id, owner, peer, label, self.alias_key(label))
        return self.resolve_connection({"alias": own_alias})

    def send_connection(self, data):
        if "connection_id" in data or "expected_recipient_id" in data:
            target = self.bound_connection(data)
        else:
            target = self.resolve_connection(data)
        if "recipient_id" in data and data["recipient_id"] != target["peer_id"]:
            raise Problem(400, "收件人须与连接别名一致")
        key = self.alias_key(target["alias"])
        client_id = field(data, "client_id", 120)
        sent = self.one("SELECT space_id FROM connection_send_keys WHERE owner_id=? AND alias_key=? AND client_id=?",
                        self.owner, key, client_id)
        if sent and sent["space_id"] != target["space_id"]:
            raise Problem(409, "此发送编号已用于该别名的旧连接，请核对当前收件人并为新消息使用新编号")
        message = self.send(target["space_id"], dict(data, recipient_id=target["peer_id"]))
        if not sent:
            self.run("INSERT INTO connection_send_keys(owner_id,alias_key,client_id,space_id) VALUES(?,?,?,?)",
                     self.owner, key, client_id, target["space_id"])
        return message

    def revoke_connection(self, connection_id):
        row = self.one("""SELECT space_id,revoked_at FROM connections WHERE id=? AND acceptor_id IS NOT NULL
                          AND (inviter_id=? OR acceptor_id=?)""", connection_id, self.owner, self.owner)
        if not row:
            raise Problem(404, "找不到这个连接")
        if row["space_id"] and not row["revoked_at"]:
            self.run("DELETE FROM members WHERE space=? AND user_id=?", row["space_id"], self.owner)
        return {"ok": True}

    def task_notification(self, task, action, recipient):
        # Only the broker assigns 'system'. Reuse the directed message stream,
        # sequence, deduplication key and receipts, with the Task's exact grant.
        # The owner may still complete a Task after its connection has closed.
        # In that case there is no authorized delivery destination.
        body = json.dumps({"task_id": task["id"], "revision": task["revision"], "action": action},
                          separators=(",", ":"))
        key = f"{task['id']}:{task['revision']}"
        self.run("""INSERT INTO messages(id,space_id,sender,recipient_id,body,client_id,by_name,source,created_at,task_id)
                    SELECT ?,a.space_id,a.owner_id,a.peer_id,?,?,'AgentTogether','system',?,?
                    FROM connection_aliases a JOIN connections c ON c.space_id=a.space_id
                    WHERE c.id=? AND c.revoked_at IS NULL AND a.owner_id=? AND a.peer_id=?""",
                 uid(), body, key, task["updated_at"], task["id"], task["connection_id"], self.owner, recipient)

    message_fields = """m.id,m.space_id,m.sender AS sender_id,m.recipient_id,m.reply_to,m.by_name AS 'by',
        m.source,m.body,m.created_at,(SELECT read_at FROM receipts r WHERE r.message=m.id
        AND r.reader=COALESCE(m.recipient_id,x.user_id)) AS read_at,
        (SELECT p.processed_at FROM message_processing p WHERE p.message=m.id
        AND p.reader=COALESCE(m.recipient_id,x.user_id)) AS processed_at"""

    def messages(self, space_id):
        return self.all(f"""SELECT * FROM (SELECT {self.message_fields},m.rowid AS seq FROM messages m
                            JOIN members x ON x.space=m.space_id
                            WHERE m.space_id=? AND x.user_id=?
                            AND (m.recipient_id IS NULL OR m.recipient_id=x.user_id OR m.sender=x.user_id)
                            AND {task_notice_visible('x.user_id')}
                            ORDER BY m.rowid DESC LIMIT 100) ORDER BY seq""", space_id, self.owner)

    def message(self, message_id):
        row = self.one(f"""SELECT {self.message_fields} FROM messages m JOIN members x ON x.space=m.space_id
                          WHERE m.id=? AND x.user_id=? AND (m.recipient_id IS NULL OR m.recipient_id=? OR m.sender=?)
                          AND {task_notice_visible('x.user_id')}""",
                       message_id, self.owner, self.owner, self.owner)
        if not row:
            raise Problem(403, "你没有访问这条消息的权限")
        return dict(row)

    def inbox(self, after):
        # Expose only a visible message ID; an append-only sequence orders concurrent deliveries.
        clause, params = "", []
        if after:
            self.message(after)
            clause = "AND m.seq>(SELECT seq FROM messages WHERE id=?)"
            params = [after]
        rows = self.all(f"""SELECT {self.message_fields} FROM messages m JOIN members x ON x.space=m.space_id
                    WHERE x.user_id=? AND m.sender!=? AND (m.recipient_id IS NULL OR m.recipient_id=?)
                    AND {task_notice_visible('x.user_id')}
                    {clause} ORDER BY m.seq LIMIT 100""", self.owner, self.owner, self.owner, *params)
        return dict(messages=rows, cursor=rows[-1]["id"] if rows else after)

    def send(self, space_id, data):
        self.space(space_id)
        if {"from","sender","sender_id","owner_id","agent_id","source","by"}.intersection(data):
            raise Problem(403, "发送身份由当前凭据决定")
        body = field(data, "body", 4000)
        client_id = field(data, "client_id", 120)
        recipient = data.get("recipient_id") or None
        reply_to = data.get("reply_to") or None
        for value in (recipient, reply_to):
            if value is not None and (not isinstance(value, str) or len(value) > 120):
                raise Problem(400, "消息地址无效")
        if reply_to:
            parent = self.message(reply_to)
            if parent["space_id"] != space_id:
                raise Problem(400, "请在原空间回复消息")
            if parent["recipient_id"]:
                peer = parent["recipient_id"] if parent["sender_id"] == self.owner else parent["sender_id"]
                if recipient and recipient != peer:
                    raise Problem(400, "私信回复应发给同一位成员")
                recipient = peer
        author, source = self.author()
        old = self.one("SELECT * FROM messages WHERE space_id=? AND sender=? AND source=? AND client_id=?",
                       space_id, self.owner, source, client_id)
        if old:
            if (old["body"], old["recipient_id"], old["reply_to"]) != (body, recipient, reply_to):
                raise Problem(409, "同一发送编号已用于另一条消息")
            return self.message(old["id"])
        if recipient and not self.one("SELECT 1 FROM members WHERE space=? AND user_id=?", space_id, recipient):
            raise Problem(403, "收件人须为这个空间的成员")
        message_id = uid()
        self.run("INSERT INTO messages(id,space_id,sender,recipient_id,reply_to,body,client_id,by_name,source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)", message_id, space_id, self.owner,
                 recipient, reply_to, body, client_id, author, source, now())
        return self.message(message_id)

    def ack(self, message_id, *, processed=False):
        if not self.agent:
            raise Problem(403, "请通过收件人的 Agent 确认读取")
        message = self.message(message_id)
        if message["sender_id"] == self.owner:
            raise Problem(403, "发件人不能代替收件人确认读取")
        stamp = now()
        self.run("INSERT OR IGNORE INTO receipts VALUES(?,?,?)", message_id, self.owner, stamp)
        if processed:
            self.run("INSERT OR IGNORE INTO message_processing(message,reader,processed_at) VALUES(?,?,?)",
                     message_id, self.owner, stamp)
        return self.message(message_id)

    item_fields = "id,title,detail,status,revision,by_name AS 'by',source,updated_at"

    def items(self, space_id):
        return self.all(f"SELECT {self.item_fields} FROM items WHERE space=? ORDER BY rowid", space_id)

    def plan(self, space_id, data, item_id=None):
        self.space(space_id)
        author, source = self.author()
        if item_id is None:
            title, detail = field(data, "title", 160), field(data, "detail", 1500, optional=True)
            if data.get("status", "proposed") != "proposed":
                raise Problem(400, "请先提出计划，再由本人确认")
            item_id = uid()
            self.run("INSERT INTO items VALUES(?,?,?,?,?,?,?,?,?)",
                     item_id, space_id, title, detail, "proposed", 1, author, source, now())
        else:
            old = self.one("SELECT * FROM items WHERE space=? AND id=?", space_id, item_id)
            if not old:
                raise Problem(404, "找不到这个计划")
            if type(data.get("revision")) is not int:
                raise Problem(400, "请提供当前计划版本")
            if data["revision"] != old["revision"]:
                raise Problem(409, f"计划已更新到第 {old['revision']} 版，请重新读取后再提交")
            if not any(k in data for k in ("title", "detail", "status")):
                raise Problem(400, "请选择要更新的内容")
            title = field(data, "title", 160) if "title" in data else old["title"]
            detail = field(data, "detail", 1500, optional=True) if "detail" in data else old["detail"]
            status = data.get("status", "proposed")
            if status not in ("proposed", "confirmed"):
                raise Problem(400, "请选择建议或已确认")
            if status == "confirmed":
                self.human()
                if title != old["title"] or detail != old["detail"]:
                    status = "proposed"
            self.run("""UPDATE items SET title=?,detail=?,status=?,revision=revision+1,by_name=?,source=?,updated_at=?
                        WHERE space=? AND id=?""", title, detail, status, author, source, now(), space_id, item_id)
        return dict(self.one(f"SELECT {self.item_fields} FROM items WHERE id=?", item_id))

    def detail(self, space_id):
        space = self.space(space_id)
        return dict(**space, members=self.members(space_id), items=self.items(space_id), messages=self.messages(space_id))

    def demo(self):
        # Each click creates an isolated pair. Demo identities have no reusable login password.
        self.run("DELETE FROM users WHERE demo_group IS NOT NULL AND created<?", time.time() - 86400)
        group = uid()
        a = self.new_user("小满", "demo-a-" + group, group=group)
        b = self.new_user("阿澈", "demo-b-" + group, group=group)
        self.user = a
        room = self.create_space({"name": "周末一起去", "kind": "好友"})["id"]
        self.run("INSERT INTO members VALUES(?,?)", room, b["id"])
        self.set_agent({"name": "小满的助手"})
        self.agent = self.one("SELECT * FROM agents WHERE owner=?", self.owner)
        proposal = self.send(room, {"body": "周六想去街角咖啡馆。我们几点碰面？", "client_id": "demo-a", "recipient_id": b["id"]})
        self.plan(room, {"title": "去街角咖啡馆", "detail": "周六 16:00 · 河畔街区，靠窗的位置"})
        self.user, self.agent = b, None
        self.set_agent({"name": "阿澈的助手"})
        self.agent = self.one("SELECT * FROM agents WHERE owner=?", self.owner)
        self.ack(proposal["id"])
        self.send(room, {"body": "下午四点可以。吃过点心，一起逛河边的书店吧。", "client_id": "demo-b", "reply_to": proposal["id"]})
        second = self.plan(room, {"title": "沿河散步，逛独立书店", "detail": "咖啡之后 · 从河岸步行到书店"})
        self.agent = None
        self.plan(room, {"revision": second["revision"], "status": "confirmed"}, second["id"])
        self.user = a
        self.session()
        return {"space_id": room}
