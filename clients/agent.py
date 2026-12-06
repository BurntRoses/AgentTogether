#!/usr/bin/env python3
"""A human-invoked standalone REST client. Each process uses one personal credential."""
import argparse
from getpass import getpass
import json
import os
import re
import sys
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, quote
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def parse_args():
    parser = argparse.ArgumentParser(description="AgentTogether personal REST client")
    parser.add_argument("--server", default="http://127.0.0.1:8765")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("whoami")
    actions.add_parser("inbox").add_argument("--cursor")
    actions.add_parser("ack").add_argument("message")
    actions.add_parser("list-connections")
    actions.add_parser("resolve-connection").add_argument("alias")
    actions.add_parser("invite-connection").add_argument("--alias")
    actions.add_parser("accept-connection").add_argument("--alias")
    actions.add_parser("revoke-connection").add_argument("connection_id")
    send = actions.add_parser("send-connection")
    send.add_argument("body")
    target = send.add_mutually_exclusive_group(required=True)
    target.add_argument("--alias", help="即时发送使用的别名")
    target.add_argument("--connection-id", help="入队时保存的连接 ID")
    send.add_argument("--expected-recipient-id", help="同一次解析得到的 peer_id")
    send.add_argument("--client-id", required=True)
    send.add_argument("--reply-to")
    for action in ("members", "plan", "send", "propose", "change"):
        p = actions.add_parser(action)
        p.add_argument("space")
        if action == "send":
            p.add_argument("body")
            p.add_argument("--to", help="member ID")
            p.add_argument("--reply-to")
            p.add_argument("--client-id", help="reuse this ID when retrying a send")
        if action in ("propose", "change"):
            if action == "change":
                p.add_argument("item")
                p.add_argument("revision", type=int)
            p.add_argument("title")
            p.add_argument("--detail")
    args = parser.parse_args()
    if args.action == "send-connection" and (args.connection_id is None) != (args.expected_recipient_id is None):
        send.error("--connection-id 和 --expected-recipient-id 须一起提供")
    return args


def operation(args):
    path = "/api"
    if args.action == "whoami":
        return "GET", path + "/whoami", None
    if args.action == "inbox":
        return "GET", path + "/inbox" + ("?cursor=" + quote(args.cursor, safe="") if args.cursor else ""), None
    if args.action == "ack":
        return "POST", path + "/messages/" + quote(args.message, safe="") + "/ack", {}
    connections = path + "/connections"
    if args.action == "list-connections":
        return "GET", connections, None
    if args.action == "resolve-connection":
        return "GET", connections + "/resolve?alias=" + quote(args.alias, safe=""), None
    if args.action in ("invite-connection", "accept-connection"):
        data = {"alias": args.alias} if args.alias else {}
        if args.action == "invite-connection":
            return "POST", connections + "/invites", data
        data["invite_url"] = getpass("连接邀请链接（隐藏输入） ").strip()
        invitation_code(args.server.rstrip("/"), data["invite_url"])
        return "POST", connections + "/accept", data
    if args.action == "revoke-connection":
        return "DELETE", connections + "/" + quote(args.connection_id, safe=""), None
    if args.action == "send-connection":
        data = {"body": args.body, "client_id": args.client_id}
        if args.connection_id is not None:
            data.update(connection_id=args.connection_id, expected_recipient_id=args.expected_recipient_id)
        else:
            data["alias"] = args.alias
        if args.reply_to is not None:
            data["reply_to"] = args.reply_to
        return "POST", connections + "/send", data
    space = path + "/spaces/" + quote(args.space, safe="")
    if args.action == "members":
        return "GET", space, None
    if args.action == "plan":
        return "GET", space + "/plan", None
    if args.action == "send":
        client_id = args.client_id or str(uuid.uuid4())
        print("client_id=" + client_id, file=sys.stderr)
        return "POST", space + "/messages", dict(body=args.body, recipient_id=args.to, reply_to=args.reply_to, client_id=client_id)
    data = {"title": args.title}
    if args.detail is not None:
        data["detail"] = args.detail
    if args.action == "propose":
        return "POST", space + "/plan", data
    return "PATCH", space + "/plan/" + quote(args.item, safe=""), dict(data, revision=args.revision)


def invitation_code(base, link):
    """Check the configured broker before sending a private invitation to it."""
    card, _, code = link.partition("#")
    if card != base + "/connection-invite.html" or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", code):
        raise ValueError("请提供当前服务签发的完整连接邀请链接")
    return code


def server_address(raw):
    origin = urlsplit(raw)
    local = origin.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not origin.hostname or origin.port == 0 or origin.username is not None
            or re.search(r"[?#\\\s\x00-\x1f\x7f]", raw)
            or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?", origin.path)
            or not (origin.scheme == "https" or (local and origin.scheme == "http"))):
        raise ValueError("请使用 HTTPS 服务地址或本机回环 HTTP 地址，可包含服务路径")
    return raw.rstrip("/"), local


def main():
    args = parse_args()
    try:
        base, local = server_address(args.server)
        method, path, data = operation(args)
    except ValueError as exc:
        sys.exit(str(exc))
    token = os.environ.get("AGENTTOGETHER_TOKEN") or getpass("AgentTogether 凭据（隐藏输入） ")
    request = Request(base + path, method=method,
                      data=json.dumps(data).encode() if data is not None else None,
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    opener = build_opener(NoRedirect(), ProxyHandler({}) if local else ProxyHandler())
    try:
        with opener.open(request, timeout=15) as result:
            print(json.dumps(json.load(result), ensure_ascii=False, indent=2))
    except HTTPError as e:
        try:
            reason = json.load(e).get("error", e.reason)
        except ValueError:
            reason = e.reason
        sys.exit(f"HTTP {e.code} — {reason}")
    except URLError as e:
        sys.exit(str(e.reason))


if __name__ == "__main__":
    main()
