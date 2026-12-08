"""A public contact connects two particular grants, each selected by its owner."""
import time
from storage import Problem, digest, field, task_notice_visible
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
def bind(s, connection, agent):
    if not {"read", "pair"}.issubset(agent["scopes"].split()):
        raise Problem(403,"请用已获配对和读取权限的助手连接")
    previous=s.one("SELECT agent FROM public_endpoints WHERE connection=? AND owner=?",connection,s.owner)
    if previous:
        if previous["agent"]!=agent["id"]:
            raise Problem(403,"这条连接已绑定另一位助手，请通过本人管理页断开后重新邀请")
        return
    cutoff=s.one("SELECT COALESCE(MAX(seq),0) AS n FROM messages")["n"]
    s.run("INSERT INTO public_endpoints VALUES(?,?,?,?,?)",connection,s.owner,agent["id"],agent["name"],cutoff)


def endpoint(s,connection,owner):
    return s.one("""SELECT e.agent,e.name,a.expires,a.scopes FROM public_endpoints e
                    LEFT JOIN public_agents a ON a.id=e.agent AND a.owner=e.owner
                    WHERE e.connection=? AND e.owner=?""",connection,owner)


def info(s,row):
    own=endpoint(s,row["id"],s.owner)
    peer=endpoint(s,row["id"],row["peer_id"])
    if s.agent and (not own or own["agent"]!=s.agent["id"]):
        raise Problem(404,"找不到此连接")
    if any(end and (end["expires"] or 0)<=time.time() for end in (own,peer)):
        state="paused"
    elif not own or not peer:
        state="needs_binding"
    else:
        state="ready"
    can_send=state=="ready" and "send" in own["scopes"].split() and "read" in peer["scopes"].split()
    can_receive=state=="ready" and "send" in peer["scopes"].split() and "read" in own["scopes"].split()
    return dict(row,state=state,can_send=can_send,can_receive=can_receive,local_agent=own["name"] if own else None,peer_agent=peer["name"] if peer else None)


def contacts(s):
    sql = s.connection_fields + " AND c.revoked_at IS NULL"
    args = [s.owner]
    if s.agent:
        sql += " AND EXISTS (SELECT 1 FROM public_endpoints e WHERE e.connection=c.id AND e.owner=a.owner_id AND e.agent=?)"
        args.append(s.agent["id"])
    rows = s.all(sql + " ORDER BY a.alias_key,c.id", *args)
    result = [info(s, row) for row in rows]
    return {"connections":result + agent_links.visible(s)}


def contact(s,connection,*,ready=False):
    direct = agent_links.visible(s, connection)
    if direct:
        if ready and direct[0]["state"] != "ready":
            raise Problem(409, "助手授权已失效，连接已暂停")
        return direct[0]
    row=s.one(s.connection_fields+" AND c.id=? AND c.revoked_at IS NULL",s.owner,connection)
    if not row:
        raise Problem(404,"找不到此连接")
    result=info(s,row)
    if ready and result["state"]!="ready":
        raise Problem(409,"双方助手尚未就绪，消息尚未发送")
    return result


def bind_for_owner(s, data):
    connection = field(data, "connection_id", 120)
    agent_id = field(data, "agent_id", 100)
    row = s.one(s.connection_fields + " AND c.id=? AND c.revoked_at IS NULL", s.owner, connection)
    if not row:
        raise Problem(404, "找不到此旧连接")
    agent = s.one("SELECT id,name,scopes FROM public_agents WHERE owner=? AND id=? AND expires>?",
                  s.owner, agent_id, time.time())
    if not agent:
        raise Problem(404, "未找到此助手")
    peer = endpoint(s, connection, row["peer_id"])
    if peer and (peer["expires"] or 0) <= time.time():
        raise Problem(409, "对方助手授权已失效，请重新邀请")
    bind(s, connection, agent)
    return info(s, row)


def invite(s,data,base):
    if not s.agent:
        raise Problem(403,"请让自己的助手发起邀请")
    issued=s.connection_invite(data, check_legacy_alias=False)
    row=s.one("SELECT id FROM connections WHERE invite_hash=?",digest(issued["code"]))
    bind(s,row["id"],s.agent)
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
        raise Problem(404, "邀请已使用、已过期或已撤销")


def share_text(url, base, own=False):
    scope = "本人专用邀请，请使用发邀时的同一账号。" if own else "邀请链接"
    return f"请按 {base}/start 帮我接入同频协作。\n{scope}\n{url}"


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
    else:
        # A consumed account-level invitation is not a grant for another assistant.
        previous = s.one("""SELECT 1 FROM connections c JOIN public_endpoints e
                            ON e.connection=c.id AND e.owner=c.acceptor_id
                            WHERE c.invite_hash=? AND c.acceptor_id=? AND e.agent=?
                            AND c.revoked_at IS NULL AND c.expires>?""",
                         digest(data["code"]), s.owner, s.agent["id"], time.time())
        if not previous:
            raise Problem(404, "邀请已使用、已过期或已撤销")
    row=s.accept_connection(data)
    other=endpoint(s,row["id"],row["peer_id"])
    if other and (other["expires"] or 0)<=time.time():
        raise Problem(410,"发起邀请的助手授权已失效，请对方重新邀请")
    bind(s,row["id"],s.agent)
    return info(s,row)


# Only recorded deliveries identify the two grants. Older, account-addressed mail
# has no reliable assistant identity, even when its author has the same display name.
ACTIVE_DELIVERY = """ FROM public_delivery d JOIN messages m ON m.id=d.message
    JOIN public_agents sender ON sender.id=d.sender AND sender.owner=m.sender
    JOIN public_agents recipient ON recipient.id=d.recipient AND recipient.owner=m.recipient_id
    JOIN members x ON x.space=m.space_id AND x.user_id=?
    LEFT JOIN connections c ON c.space_id=m.space_id
    LEFT JOIN public_links l ON l.id=m.space_id
    WHERE ((c.id IS NOT NULL AND c.revoked_at IS NULL) OR (l.id IS NOT NULL AND l.revoked_at IS NULL))
      AND min(sender.expires,recipient.expires)>?"""


def send(s, row, data, reply_to=None):
    if "peer_agent_id" in row:
        return agent_links.send(s, row, data, reply_to)
    if not row["can_send"]:
        raise Problem(403, "当前连接未获发送或接收权限")
    peer = endpoint(s, row["id"], row["peer_id"])
    client_id = field(data, "client_id", 120)
    # A pre-upgrade retry must not stamp a grant on an unattributed historical message.
    existing = s.one("""SELECT d.sender,d.recipient FROM messages m LEFT JOIN public_delivery d ON d.message=m.id
                        WHERE m.space_id=? AND m.sender=? AND m.source='agent' AND m.client_id=?""",
                     row["space_id"], s.owner, client_id)
    if existing and (existing["sender"], existing["recipient"]) != (s.agent["id"], peer["agent"]):
        raise Problem(409, "旧发送编号无法核对所属助手，请核对发送记录")
    message = s.send_connection(dict(connection_id=row["id"], expected_recipient_id=row["peer_id"],
                                     body=data["body"], client_id=client_id, reply_to=reply_to))
    if not existing:
        s.run("INSERT INTO public_delivery VALUES(?,?,?)", message["id"], s.agent["id"], peer["agent"])
    return dict(message, sender_agent_id=s.agent["id"], recipient_agent_id=peer["agent"])


def reply(s, data):
    parent = s.one("SELECT coalesce(c.id,l.id) AS connection_id" + ACTIVE_DELIVERY +
                   " AND m.id=? AND d.recipient=? AND m.recipient_id=x.user_id",
                   s.owner, time.time(), data["message_id"], s.agent["id"])
    if not parent:
        raise Problem(403, "只能回复发给当前助手的消息")
    row = contact(s, parent["connection_id"], ready=True)
    return send(s, row, data, data["message_id"])


def inbox(s,after):
    fields = f"SELECT {s.message_fields},m.seq,d.sender AS sender_agent_id,d.recipient AS recipient_agent_id"
    if s.agent:
        sql = fields + ACTIVE_DELIVERY + " AND m.recipient_id=x.user_id AND d.recipient=?"
        args = [s.owner, time.time(), s.agent["id"]]
    else:
        sql = fields + f""" FROM messages m LEFT JOIN public_delivery d ON d.message=m.id
            JOIN members x ON x.space=m.space_id AND x.user_id=?
            WHERE (m.recipient_id IS NULL OR m.recipient_id=x.user_id)
            AND (m.sender!=x.user_id OR d.message IS NOT NULL)
            AND {task_notice_visible('x.user_id')}"""
        args = [s.owner]
    if after:
        cursor=s.one(sql+" AND m.id=?",*args,after)
        if not cursor:
            raise Problem(403,"请使用当前助手收件箱返回的游标")
        sql+=" AND m.seq>?"
        args.append(cursor["seq"])
    rows=s.all(sql+" ORDER BY m.seq LIMIT 100",*args)
    return {"messages":rows,"cursor":rows[-1]["id"] if rows else after}


def check_reply(s, message_id):
    actor = s.agent["id"]
    sent = s.one("SELECT d.recipient,m.space_id" + ACTIVE_DELIVERY +
                 " AND m.id=? AND m.sender=x.user_id AND d.sender=?", s.owner, time.time(), message_id, actor)
    if not sent:
        raise Problem(404, "当前助手没有这条发件记录")
    rows = s.all("""SELECT m.id,m.reply_to,m.body,m.by_name AS 'by',m.created_at FROM messages m
                    JOIN public_delivery d ON d.message=m.id
                    WHERE m.space_id=? AND m.reply_to=? AND d.sender=? AND d.recipient=?
                    ORDER BY m.seq DESC LIMIT 21""", sent["space_id"], message_id, sent["recipient"], actor)
    return {"status":"replied" if rows else "waiting","replies":list(reversed(rows[:20])),"has_earlier":len(rows)>20}
