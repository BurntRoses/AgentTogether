"""A public contact connects two particular grants, each selected by its owner."""
import time
from storage import Problem, digest, task_notice_visible
from . import agent_links

SCHEMA = """
CREATE TABLE IF NOT EXISTS public_agent_activity (
 agent TEXT PRIMARY KEY REFERENCES public_agents ON DELETE CASCADE, first_seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS public_endpoints (
 connection TEXT NOT NULL REFERENCES connections ON DELETE CASCADE,
 owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
 agent TEXT NOT NULL, name TEXT NOT NULL, after_seq INTEGER NOT NULL,
 PRIMARY KEY(connection,owner));
CREATE TABLE IF NOT EXISTS public_invite_recipients (
 connection TEXT PRIMARY KEY REFERENCES connections ON DELETE CASCADE,
 recipient TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS public_direct_reply ON messages(reply_to,seq) WHERE reply_to IS NOT NULL;
CREATE INDEX IF NOT EXISTS public_endpoint_actor ON public_endpoints(agent,connection);
"""
# Keep the endpoint after revocation. A new grant may never silently inherit it.
def bind(s,connection):
    if not s.agent or "read" not in s.agent["scopes"].split():
        raise Problem(403,"请用已获配对和读取权限的助手连接")
    previous=s.one("SELECT agent FROM public_endpoints WHERE connection=? AND owner=?",connection,s.owner)
    if previous:
        if previous["agent"]!=s.agent["id"]:
            raise Problem(403,"这条连接已绑定另一位助手，请通过本人管理页断开后重新邀请")
        return
    cutoff=s.one("SELECT COALESCE(MAX(seq),0) AS n FROM messages")["n"]
    s.run("INSERT INTO public_endpoints VALUES(?,?,?,?,?)",connection,s.owner,s.agent["id"],s.agent["name"],cutoff)


def endpoint(s,connection,owner):
    return s.one("""SELECT e.agent,e.name,a.expires,a.scopes FROM public_endpoints e
                    LEFT JOIN public_agents a ON a.id=e.agent AND a.owner=e.owner
                    WHERE e.connection=? AND e.owner=?""",connection,owner)


def info(s,row):
    own=endpoint(s,row["id"],s.owner)
    peer=endpoint(s,row["id"],row["peer_id"])
    if s.agent and own and own["agent"]!=s.agent["id"]:
        raise Problem(404,"这条连接不属于当前助手")
    if not own or not peer:
        state="needs_binding"
    elif min(own["expires"] or 0,peer["expires"] or 0)<=time.time():
        state="paused"
    else:
        state="ready"
    can_send=state=="ready" and "send" in own["scopes"].split() and "read" in peer["scopes"].split()
    can_receive=state=="ready" and "send" in peer["scopes"].split() and "read" in own["scopes"].split()
    return dict(row,state=state,can_send=can_send,can_receive=can_receive,local_agent=own["name"] if own else None,peer_agent=peer["name"] if peer else None)


def contacts(s):
    rows=s.connections()["connections"]
    result=[]
    for row in rows:
        own=endpoint(s,row["id"],s.owner)
        if not s.agent or not own or own["agent"]==s.agent["id"]:
            result.append(info(s,row))
    return {"connections":result + agent_links.visible(s)}


def contact(s,connection,*,ready=False):
    direct = agent_links.visible(s, connection)
    if direct:
        if ready and direct[0]["state"] != "ready":
            raise Problem(409, "助手授权已失效，连接已暂停")
        return direct[0]
    row=s.one(s.connection_fields+" AND c.id=?",s.owner,connection)
    if not row:
        raise Problem(404,"找不到此连接")
    result=info(s,row)
    if ready and result["state"]!="ready":
        raise Problem(409,"双方助手尚未就绪，消息尚未发送")
    return result


def invite(s,data,base):
    if not s.agent:
        raise Problem(403,"请让自己的助手发起邀请")
    issued=s.connection_invite(data)
    row=s.one("SELECT id FROM connections WHERE invite_hash=?",digest(issued["code"]))
    bind(s,row["id"])
    if data.get("audience") == "self":
        s.run("INSERT INTO public_invite_recipients VALUES(?,?)", row["id"], s.owner)
    elif "recipient_address" in data:
        # A receive address is an identifier, never a credential. No account lookup or existence oracle.
        s.run("INSERT INTO public_invite_recipients VALUES(?,?)", row["id"], data["recipient_address"].removeprefix("at-contact-"))
    url=base+"/#invite="+issued["code"]
    return dict(issued,url=url,share_text=share_text(url, base, data.get("audience") == "self"))


def cancel_invite(s, code):
    row = s.one("""SELECT c.id, c.acceptor_id, c.revoked_at FROM connections c
                   JOIN public_endpoints e ON e.connection=c.id AND e.owner=c.inviter_id
                   WHERE c.inviter_id=? AND e.agent=? AND c.invite_hash=?""",
                s.owner, s.agent["id"], digest(code))
    if not row:
        if s.one("""SELECT 1 FROM public_links l JOIN public_link_ends e ON e.link=l.id
                    WHERE l.invite_hash=? AND e.side=0 AND e.agent=?""", digest(code), s.agent["id"]):
            raise Problem(409, "邀请已经接受。要停止收发，请单独确认断开连接")
        raise Problem(404, "找不到当前助手发出的邀请")
    if row["acceptor_id"]:
        raise Problem(409, "邀请已经接受。要停止收发，请单独确认断开联系人")
    if not row["revoked_at"]:
        s.run("UPDATE connections SET revoked_at=?, expires=0 WHERE id=?", time.time(), row["id"])
    return {"cancelled": True}


def require_invitee(s, code):
    restriction = s.one("""SELECT t.recipient FROM public_invite_recipients t
                           JOIN connections c ON c.id=t.connection WHERE c.invite_hash=?""", digest(code))
    if restriction and restriction["recipient"] != s.owner:
        raise Problem(404, "当前账号没有可接受的这份邀请，请核对接受邀请的账号")


def share_text(url, base, own=False):
    action = "请用我的同一个账号单独授权当前助手，连接我的另一位助手。" if own else "请用我的账号授权当前助手，连接发出邀请的助手。"
    return (f"请按 {base}/start 接入同频协作。" + action +
            "先告诉我发出邀请的助手及其所属账号，等我确认后接受。\n" + url)


def accept(s, data):
    if not s.agent:
        raise Problem(403, "请把邀请交给要连接的助手，授权后由它完成配对")
    retry = agent_links.retry_accept(s, data["code"], data)
    if retry is not None:
        return retry
    invite = s.one("""SELECT c.*,u.name AS owner_name FROM connections c JOIN users u ON u.id=c.inviter_id
                      WHERE c.invite_hash=? AND c.expires>? AND c.revoked_at IS NULL AND c.acceptor_id IS NULL""",
                   digest(data["code"]), time.time())
    if invite:
        sender = endpoint(s, invite["id"], invite["inviter_id"])
        if sender:
            return agent_links.accept(s, data, invite, sender)
    row=s.accept_connection(data)
    other=endpoint(s,row["id"],row["peer_id"])
    if other and (other["expires"] or 0)<=time.time():
        raise Problem(410,"发起邀请的助手授权已失效，请对方重新邀请")
    bind(s,row["id"])
    return info(s,row)


def inbox(s,after):
    sql = f"""SELECT {s.message_fields},m.seq,d.sender AS sender_agent_id,d.recipient AS recipient_agent_id FROM messages m
              LEFT JOIN public_delivery d ON d.message=m.id
              JOIN members x ON x.space=m.space_id AND x.user_id=? WHERE """
    args = [s.owner]
    if s.agent:
        sql += """m.recipient_id=x.user_id AND (
            d.recipient=?
            OR EXISTS (SELECT 1 FROM connections c JOIN public_endpoints e ON e.connection=c.id
               WHERE c.space_id=m.space_id AND c.revoked_at IS NULL AND e.owner=x.user_id
                 AND e.agent=? AND m.seq>e.after_seq))"""
        args.extend([s.agent["id"],s.agent["id"]])
    else:
        sql += f"""(m.recipient_id IS NULL OR m.recipient_id=x.user_id)
            AND (m.sender!=x.user_id OR d.message IS NOT NULL)
            AND {task_notice_visible('x.user_id')}"""
    if after:
        cursor=s.one(sql+" AND m.id=?",*args,after)
        if not cursor:
            raise Problem(403,"请使用当前助手收件箱返回的游标")
        sql+=" AND m.seq>?"
        args.append(cursor["seq"])
    rows=s.all(sql+" ORDER BY m.seq LIMIT 100",*args)
    return {"messages":rows,"cursor":rows[-1]["id"] if rows else after}


def check_reply(s, message_id):
    sent = s.one("""SELECT d.recipient FROM public_delivery d JOIN messages m ON m.id=d.message
                    JOIN public_links l ON l.id=m.space_id AND l.revoked_at IS NULL
                    WHERE d.message=? AND d.sender=?""", message_id, s.agent["id"])
    if sent:
        rows = s.all("""SELECT m.id,m.reply_to,m.body,m.by_name AS 'by',m.created_at FROM messages m
                        JOIN public_delivery d ON d.message=m.id
                        WHERE m.reply_to=? AND d.sender=? AND d.recipient=? ORDER BY m.seq DESC LIMIT 21""",
                     message_id,sent["recipient"],s.agent["id"])
        return {"status":"replied" if rows else "waiting","replies":list(reversed(rows[:20])),"has_earlier":len(rows)>20}
    original = s.one("""SELECT m.space_id, m.recipient_id, e.after_seq
                        FROM messages m JOIN connections c ON c.space_id=m.space_id
                        JOIN public_endpoints e ON e.connection=c.id AND e.owner=m.sender
                        JOIN members x ON x.space=m.space_id AND x.user_id=e.owner
                        WHERE m.id=? AND m.sender=? AND e.agent=? AND m.seq>e.after_seq
                          AND c.revoked_at IS NULL""", message_id, s.owner, s.agent["id"])
    if not original:
        raise Problem(404, "当前助手没有这条发件记录")
    rows = s.all("""SELECT id, reply_to, body, by_name AS 'by', created_at FROM messages
                    WHERE reply_to=? AND space_id=? AND sender=? AND recipient_id=? AND seq>?
                    ORDER BY seq DESC LIMIT 21""", message_id, original["space_id"],
                 original["recipient_id"], s.owner, original["after_seq"])
    return {"status":"replied" if rows else "waiting", "replies":list(reversed(rows[:20])),
            "has_earlier":len(rows)>20}
