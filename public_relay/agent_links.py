"""Route new public connections between two authorized assistants, independent of account ownership."""
import time

from storage import Problem, digest, field, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS public_links (
 id TEXT PRIMARY KEY REFERENCES spaces ON DELETE CASCADE,
 invite_hash TEXT NOT NULL UNIQUE, expires REAL NOT NULL, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS public_link_ends (
 link TEXT NOT NULL REFERENCES public_links ON DELETE CASCADE, side INTEGER NOT NULL CHECK(side IN (0,1)),
 owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE, agent TEXT NOT NULL, name TEXT NOT NULL, alias TEXT NOT NULL,
 PRIMARY KEY(link,side), UNIQUE(link,agent));
CREATE INDEX IF NOT EXISTS public_links_by_actor ON public_link_ends(agent,link);
CREATE INDEX IF NOT EXISTS public_links_by_owner ON public_link_ends(owner,link);
CREATE TABLE IF NOT EXISTS public_delivery (
 message TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE, sender TEXT NOT NULL, recipient TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS public_delivery_to ON public_delivery(recipient,message);
"""

VIEW = """SELECT l.id,l.id AS space_id,me.alias,peer.owner AS peer_id,u.name AS peer_name,
    me.name AS local_agent,peer.name AS peer_agent,me.agent AS local_agent_id,peer.agent AS peer_agent_id,
    me.owner=peer.owner AS same_owner, a.expires AS local_until,b.expires AS peer_until,
    a.scopes AS local_scopes,b.scopes AS peer_scopes
    FROM public_links l JOIN public_link_ends me ON me.link=l.id
    JOIN public_link_ends peer ON peer.link=l.id AND peer.side!=me.side JOIN users u ON u.id=peer.owner
    LEFT JOIN public_agents a ON a.id=me.agent AND a.owner=me.owner
    LEFT JOIN public_agents b ON b.id=peer.agent AND b.owner=peer.owner
    WHERE l.revoked_at IS NULL AND me.owner=?"""


def visible(s, link=None):
    sql, args = VIEW, [s.owner]
    if s.agent:
        sql += " AND me.agent=?"
        args.append(s.agent["id"])
    else:
        # The owner sees one entry when both endpoints are theirs.
        sql += " AND (me.owner!=peer.owner OR me.side=0)"
    if link is not None:
        sql += " AND l.id=?"
        args.append(link)
    rows = s.all(sql + " ORDER BY me.alias,l.id", *args)
    for row in rows:
        live = min(row.pop("local_until") or 0, row.pop("peer_until") or 0) > time.time()
        mine = (row.pop("local_scopes") or "").split()
        theirs = (row.pop("peer_scopes") or "").split()
        row.update(state="ready" if live else "paused", same_owner=bool(row["same_owner"]),
                   can_send=live and "send" in mine and "read" in theirs,
                   can_receive=live and "read" in mine and "send" in theirs)
    return rows


def accept(s, data, invite, sender):
    if "read" not in s.agent["scopes"].split():
        raise Problem(403, "请先允许当前助手接收消息")
    if sender["agent"] == s.agent["id"]:
        raise Problem(403, "请把邀请交给你要连接的另一位助手")
    if (sender["expires"] or 0) <= time.time():
        raise Problem(410, "发出邀请的助手授权已失效")
    if s.one("""SELECT 1 FROM public_link_ends a JOIN public_link_ends b ON a.link=b.link
                JOIN public_links l ON l.id=a.link AND l.revoked_at IS NULL
                WHERE a.agent=? AND b.agent=?""", s.agent["id"], sender["agent"]):
        raise Problem(409, "这两位助手已经连接")
    if s.one("""SELECT 1 FROM public_endpoints a JOIN public_endpoints b ON b.connection=a.connection
                JOIN connections c ON c.id=a.connection WHERE a.agent=? AND b.agent=?
                AND c.revoked_at IS NULL AND c.acceptor_id IS NOT NULL""", s.agent["id"], sender["agent"]):
        raise Problem(409, "这两位助手已经连接")
    link = invite["id"]
    same = invite["inviter_id"] == s.owner
    default_alias = sender["name"] if same else invite["owner_name"]
    own_alias = field(data, "alias", 80) if "alias" in data else default_alias
    other_alias = invite["invite_alias"] or (s.agent["name"] if same else s.user["name"])
    s.run("INSERT INTO spaces VALUES(?,?,?,?,?)", link, sender["name"] + "、" + s.agent["name"], "私聊", invite["inviter_id"], now())
    for owner in {invite["inviter_id"], s.owner}:
        s.run("INSERT INTO members VALUES(?,?)", link, owner)
    s.run("INSERT INTO public_links(id,invite_hash,expires) VALUES(?,?,?)", link, invite["invite_hash"], invite["expires"])
    s.run("INSERT INTO public_link_ends VALUES(?,?,?,?,?,?)", link, 0, invite["inviter_id"], sender["agent"], sender["name"], other_alias)
    s.run("INSERT INTO public_link_ends VALUES(?,?,?,?,?,?)", link, 1, s.owner, s.agent["id"], s.agent["name"], own_alias)
    # Consume the pending invitation in the same transaction. Issuer/recipient grants stay fixed even after revocation.
    s.run("DELETE FROM connections WHERE id=?", link)
    return visible(s, link)[0]


def retry_accept(s, code, data):
    used = s.one("SELECT id,expires,revoked_at FROM public_links WHERE invite_hash=?", digest(code))
    if not used:
        return None
    recipient = s.one("SELECT agent,alias FROM public_link_ends WHERE link=? AND side=1", used["id"])
    if (not recipient or used["revoked_at"] or used["expires"] <= time.time()
            or recipient["agent"] != s.agent["id"]):
        raise Problem(404, "邀请已使用、已过期或已撤销")
    if "alias" in data and s.alias_key(data["alias"]) != s.alias_key(recipient["alias"]):
        raise Problem(409, "此邀请已用另一个备注名接受")
    return visible(s, used["id"])[0]


def disconnect(s, link):
    s.run("UPDATE public_links SET revoked_at=? WHERE id=?", now(), link)
    s.run("DELETE FROM members WHERE space=?", link)
    return {"ok": True}


def send(s, row, data, reply_to=None):
    if not row["can_send"]:
        raise Problem(403, "当前连接未获发送或接收权限")
    # Two assistants of one owner may choose identical operation IDs. The broker dedup key includes their grant.
    client_key = digest(s.agent["id"] + "/" + field(data, "client_id", 120))
    message = s.send(row["id"], dict(body=data["body"], client_id=client_key,
                                      recipient_id=row["peer_id"], reply_to=reply_to))
    s.run("INSERT OR IGNORE INTO public_delivery VALUES(?,?,?)", message["id"], s.agent["id"], row["peer_agent_id"])
    return dict(message, sender_agent_id=s.agent["id"], recipient_agent_id=row["peer_agent_id"])
