"""A browser account delegates explicit permissions to each assistant separately."""
import hashlib
import secrets
import time

from storage import Problem, digest, field, password_hash, uid
from . import bindings

SCOPES = {"pair", "read", "send"}
ICON_PRESETS = {"robot", "terminal", "spark", "book", "orbit", "leaf", "compass", "layers"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS public_agents (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
 name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, scopes TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS public_agent_icons (
 agent TEXT PRIMARY KEY REFERENCES public_agents(id) ON DELETE CASCADE, preset TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS public_pairing (
 code_hash TEXT PRIMARY KEY, secret_hash TEXT NOT NULL UNIQUE, name TEXT NOT NULL, expires REAL NOT NULL,
 status TEXT NOT NULL, agent TEXT, owner TEXT REFERENCES users ON DELETE CASCADE, scopes TEXT);
CREATE TABLE IF NOT EXISTS public_device_proof (
 request TEXT PRIMARY KEY REFERENCES public_pairing(code_hash) ON DELETE CASCADE, proof TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS public_recovery_codes (
 owner TEXT PRIMARY KEY NOT NULL REFERENCES users ON DELETE CASCADE, code_hash TEXT NOT NULL);
"""


def grant(s,name,scopes,token_hash):
    allowed=permissions(scopes)
    if s.one("SELECT count(*) AS n FROM public_agents WHERE owner=? AND expires>?",s.owner,time.time())["n"]>=30:
        raise Problem(429,"已连接的助手过多，请先断开一个")
    ident=uid()
    s.run("INSERT INTO public_agents VALUES(?,?,?,?,?,?)",ident,s.owner,name,token_hash," ".join(allowed),time.time()+90*86400)
    return ident


def permissions(scopes):
    if not isinstance(scopes,list) or not scopes or any(not isinstance(v,str) or v not in SCOPES for v in scopes):
        raise Problem(400,"请选择助手可以使用的权限")
    return sorted(set(scopes))


def assistant(s,token):
    row=s.one("SELECT id,owner,name,scopes FROM public_agents WHERE token_hash=? AND expires>?",digest(token),time.time())
    if not row:
        raise Problem(401,"请先连接助手，或重新授权")
    s.agent=row
    s.user=s.one("SELECT * FROM users WHERE id=?",row["owner"])
    return row["scopes"].split()


def owner(s,token):
    s.authenticate(None,token)
    s.human()


def issue_recovery(s, data):
    user = s.user
    denied = "无法验证本人身份"
    if user["demo_group"] is not None or not user["passhash"]:
        raise Problem(403, denied)
    try:
        candidate = password_hash(field(data, "password", 256, trim=False), user["salt"])
    except (Problem, UnicodeEncodeError):
        raise Problem(403, denied) from None
    if not secrets.compare_digest(candidate, user["passhash"]):
        raise Problem(403, denied)
    code = secrets.token_urlsafe(32)
    s.run("""INSERT INTO public_recovery_codes(owner,code_hash) VALUES(?,?)
             ON CONFLICT(owner) DO UPDATE SET code_hash=excluded.code_hash""", s.owner, digest(code))
    return {"recovery_code": code}


def recover(s, data):
    denied = "无法恢复账号，请核对填写的信息"
    try:
        username = field(data, "username", 100)
        code_hash = digest(field(data, "recovery_code", 100, trim=False))
        password = field(data, "new_password", 256, trim=False)
        # These strings must be storable even when the supplied code is wrong.
        username.encode("utf-8")
        password.encode("utf-8")
    except (Problem, UnicodeEncodeError):
        raise Problem(403, denied) from None
    if len(password) < 8:
        raise Problem(403, denied)

    user = s.one("SELECT id FROM users WHERE username=? AND demo_group IS NULL", username)
    owner_id = user["id"] if user else None
    # All mutations share the request handler's BEGIN IMMEDIATE transaction.
    if not s.run("DELETE FROM public_recovery_codes WHERE owner=? AND code_hash=?", owner_id, code_hash).rowcount:
        raise Problem(403, denied)
    salt = secrets.token_hex(16)
    s.run("UPDATE users SET salt=?, passhash=? WHERE id=?", salt, password_hash(password, salt), owner_id)
    s.run("DELETE FROM sessions WHERE user_id=?", owner_id)
    s.run("DELETE FROM public_codes WHERE owner=?", owner_id)
    s.run("DELETE FROM public_pairing WHERE owner=?", owner_id)
    s.run("DELETE FROM public_agents WHERE owner=?", owner_id)
    s.run("DELETE FROM connections WHERE inviter_id=? AND acceptor_id IS NULL", owner_id)
    # Keep established endpoint IDs: a later grant cannot inherit an old contact.
    return {"ok": True}


def owner_agents(s, with_connections):
    agents = s.all("""SELECT a.id,a.name,a.scopes,a.expires,t.first_seen,COALESCE(i.preset,'robot') AS icon
                      FROM public_agents a LEFT JOIN public_agent_activity t ON t.agent=a.id
                      LEFT JOIN public_agent_icons i ON i.agent=a.id
                      WHERE a.owner=? AND a.expires>? ORDER BY a.rowid DESC""", s.owner, time.time())
    result = {"agents": agents}
    if with_connections:
        rows = bindings.contacts(s)["connections"]
        # Legacy contact rows expose names only. Match their actual owner-side grant, including duplicate names.
        bound = {row["connection"]: row["agent"] for row in s.all(
            "SELECT connection,agent FROM public_endpoints WHERE owner=?", s.owner)}
        for row in rows:
            if "local_agent_id" not in row:
                row["local_agent_id"] = bound.get(row["id"])
        result["connections"] = rows
    return result


def set_agent_icon(s, data):
    ident = field(data, "id", 100)
    icon = field(data, "icon", 24)
    if icon not in ICON_PRESETS:
        raise Problem(400, "请选择列表中的图标")
    saved = s.run("""INSERT INTO public_agent_icons(agent,preset)
                     SELECT id,? FROM public_agents WHERE id=? AND owner=? AND expires>?
                     ON CONFLICT(agent) DO UPDATE SET preset=excluded.preset""", icon, ident, s.owner, time.time())
    if not saved.rowcount:
        raise Problem(404, "未找到此助手")
    return {"icon": icon}


def account(s, action, data, token, base):
    if action == "recover":
        return recover(s, data)
    if action in ("register","login"):
        info=getattr(s,action)(data)
        s.run("UPDATE sessions SET expires=? WHERE hash=?",time.time()+3600,digest(s.new_session))
        return {"session":s.new_session,"name":info["name"]}
    if action=="begin":
        name=field(data,"name",60)
        secret=secrets.token_urlsafe(40)
        request=secrets.token_urlsafe(32)
        code=secrets.token_hex(5).upper()
        s.run("DELETE FROM public_pairing WHERE expires<=?",time.time())
        s.run("INSERT INTO public_pairing VALUES(?,?,?,?,'waiting',NULL,NULL,NULL)",
              digest(request),digest(secret),name,time.time()+600)
        s.run("INSERT INTO public_device_proof VALUES(?,?)",digest(request),digest(code))
        return {"secret":secret,"code":code,"url":base+"/#device="+request,"expires_in":600}
    if action=="poll":
        secret=field(data,"secret",120)
        record=s.one("SELECT * FROM public_pairing WHERE secret_hash=? AND expires>?",digest(secret),time.time())
        if not record:
            raise Problem(410,"连接申请已过期，请重新开始")
        if record["status"]=="denied":
            raise Problem(403,"本人已拒绝连接")
        if record["status"]=="waiting":
            return {"status":"waiting"}
        # Only the initiating device can derive the credential, including after a lost HTTP response.
        token="at_public_"+hashlib.sha256(("AgentTogether device grant v1:"+secret).encode()).hexdigest()
        if record["status"]=="approved":
            s.user=s.one("SELECT * FROM users WHERE id=?",record["owner"])
            ident=grant(s,record["name"],record["scopes"].split(),digest(token))
            s.run("UPDATE public_pairing SET status='issued',agent=? WHERE code_hash=?",ident,record["code_hash"])
        assistant(s,token)
        return {"status":"connected","token":token,"owner":s.user["name"]}
    owner(s,token)
    if action == "recovery_issue":
        return issue_recovery(s, data)
    if action=="logout":
        s.run("DELETE FROM sessions WHERE hash=?",digest(token))
        return {"ok":True}
    if action=="agents":
        return owner_agents(s, data.get("include_connections") is True)
    if action=="set_agent_icon":
        return set_agent_icon(s, data)
    if action=="create_key":
        key="at_public_"+secrets.token_urlsafe(40)
        ident=grant(s,field(data,"name",60),data.get("scopes"),digest(key))
        return {"token":key,"id":ident}
    if action=="bind_connection":
        return bindings.bind_for_owner(s, data)
    if action=="revoke_key":
        ident=field(data,"id",100)
        if not s.run("DELETE FROM public_agents WHERE owner=? AND id=?",s.owner,ident).rowcount:
            raise Problem(404,"未找到此助手")
        s.run("""DELETE FROM connections WHERE inviter_id=? AND acceptor_id IS NULL
                 AND id IN (SELECT connection FROM public_endpoints WHERE owner=? AND agent=?)""", s.owner, s.owner, ident)
        return {"ok":True}
    if action in ("device_info","approve","deny"):
        key=digest(field(data,"code",100))
        row=s.one("SELECT * FROM public_pairing WHERE code_hash=? AND expires>? AND status='waiting'",key,time.time())
        if not row:
            raise Problem(410,"连接申请已处理或过期")
        proof=s.one("SELECT proof FROM public_device_proof WHERE request=?",key)
        if not proof:
            raise Problem(410,"请回到助手重新开始授权")
        if action=="device_info":
            return {"name":row["name"],"requires_code":True}
        if action=="approve":
            entered=field(data,"verify_code",16).upper()
            if not secrets.compare_digest(proof["proof"],digest(entered)):
                raise Problem(403,"核对码不正确，请查看自己助手刚刚显示的码")
        scopes=permissions(data.get("scopes")) if action=="approve" else []
        s.run("UPDATE public_pairing SET status=?,owner=?,scopes=? WHERE code_hash=?",
              "approved" if action=="approve" else "denied",s.owner," ".join(scopes),key)
        return {"ok":True}
    raise Problem(404,"没有这个操作")
