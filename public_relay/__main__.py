"""Loopback HTTP origin for the self-service relay. Run behind an HTTPS reverse proxy."""
import argparse
from collections import OrderedDict
from contextlib import closing
import json
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sqlite3
from threading import Lock
import time
from urllib.parse import urlsplit

from storage import Problem, Service, connect, init_db
from . import accounts, protocol, oauth, bindings, agent_links

FILES={"":("panel.html","text/html; charset=utf-8"), "panel.js":("panel.js","text/javascript; charset=utf-8"),
       "panel.css":("panel.css","text/css; charset=utf-8")}


class Limits:
    def __init__(self):
        self.items=OrderedDict()
        self.lock=Lock()

    def check(self,key,maximum):
        minute=int(time.monotonic()//60)
        with self.lock:
            bucket=(minute,*key)
            while self.items and next(iter(self.items))[0]<minute:
                self.items.popitem(last=False)
            if len(self.items)>50000:
                raise Problem(429,"服务繁忙，请稍后再试")
            self.items[bucket]=self.items.get(bucket,0)+1
            if self.items[bucket]>maximum:
                raise Problem(429,"操作太频繁，请稍后再试")


class Handler(BaseHTTPRequestHandler):
    server_version="AgentTogether"
    sys_version=""
    def log_message(self,*_):
        pass

    def respond(self,status,value=None,mime="application/json; charset=utf-8",location=None):
        payload=value if isinstance(value,bytes) else b"" if value is None else json.dumps(value,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if location:
            self.send_header("Location",location)
        if status==401:
            self.send_header("WWW-Authenticate",'Bearer resource_metadata="'+self.server.base+'/.well-known/oauth-protected-resource"')
        if status==429:
            self.send_header("Retry-After","60")
        self.end_headers()
        if self.command!="HEAD":
            self.wfile.write(payload)

    def handle_request(self):
        try:
            base=self.server.base
            loc=urlsplit(base)
            if self.headers.get_all("Host")!=[loc.netloc] or self.headers.get("Origin") not in (None,loc.scheme+"://"+loc.netloc):
                raise Problem(403,"请从正确的服务地址访问")
            prefix=loc.path+"/"
            if not self.path.startswith(prefix):
                raise Problem(404,"入口不存在")
            path=self.path[len(prefix):]
            if self.command in ("GET","HEAD"):
                if path in (".well-known/oauth-protected-resource",".well-known/oauth-authorization-server"):
                    return self.respond(200,oauth.metadata(base,path.endswith("resource")))
                if path.startswith("authorize?"):
                    self.server.limits.check((self.headers.get("X-Real-IP",self.client_address[0]),"authorize"),40)
                    with closing(connect(self.server.db)) as con, con:
                        con.execute("BEGIN IMMEDIATE")
                        destination=oauth.begin(Service(con),path.partition("?")[2],base)
                    return self.respond(302,location=destination)
                if path=="start":
                    return self.respond(200, protocol.start_guide(base).encode(), "text/plain; charset=utf-8")
                if path in FILES:
                    file,mime=FILES[path]
                    body = Path(__file__).with_name(file).read_bytes()
                    if file == "panel.html":
                        buttons = "".join(
                            f'<button type="button" class="secondary" data-next="{escape(name)}" '
                            f'data-prompt="{escape(step["prompt"])}">{escape(step["label"])}</button>'
                            for name, step in protocol.NEXT_STEPS.items() if name in protocol.CONNECT_CHOICES)
                        body = body.replace(b"<!-- next-step-buttons -->", buttons.encode())
                    return self.respond(200,body,mime)
                if path=="health":
                    # Read schema metadata only; missing storage must not create a new database.
                    check_uri = Path(self.server.db).resolve().as_uri() + "?mode=ro"
                    with closing(sqlite3.connect(check_uri, uri=True, timeout=1)) as db:
                        db.execute("SELECT connection FROM public_endpoints LIMIT 0")
                        db.execute("SELECT recipient FROM public_invite_recipients LIMIT 0")
                        db.execute("SELECT recipient FROM public_delivery LIMIT 0")
                    return self.respond(200,{"service":"AgentTogether","status":"ready","version":protocol.VERSION})
                if path=="openapi.json":
                    return self.respond(200,protocol.openapi(base))
                raise Problem(405 if path=="mcp" else 404,"请使用助手连接此入口" if path=="mcp" else "入口不存在")
            if self.headers.get_content_type()!=("application/x-www-form-urlencoded" if path=="token" else "application/json"):
                raise Problem(415,"需要 JSON")
            count=self.headers.get("Content-Length","")
            if not count.isdigit() or len(count)>6 or int(count)>32768:
                raise Problem(413,"请求内容过大")
            ip=self.headers.get("X-Real-IP",self.client_address[0])
            self.server.limits.check((ip,"requests"),360)
            if path.startswith("account/"):
                action=path[8:]
                if action in ("begin","register","login","approve","recover","recovery_issue"):
                    self.server.limits.check((ip,action),{"begin":32,"register":10,"login":20,"approve":20,"recover":8,"recovery_issue":8}[action])
            try:
                raw=self.rfile.read(int(count)).decode("utf-8")
                data={} if path=="token" else json.loads(raw)
            except (ValueError,RecursionError,UnicodeError):
                raise Problem(400,"请求格式不正确") from None
            if not isinstance(data,dict):
                raise Problem(400,"请求格式不正确")
            auth=self.headers.get_all("Authorization") or [""]
            if len(auth)!=1 or len(auth[0])>512:
                raise Problem(401,"连接身份无效")
            token=auth[0][7:] if auth[0].startswith("Bearer ") else ""
            with closing(connect(self.server.db)) as con, con:
                con.execute("BEGIN IMMEDIATE")
                s=Service(con)
                status=200
                if path=="register":
                    self.server.limits.check((ip,"oauth-register"),30)
                    value=oauth.register(s,data)
                    status=201
                elif path=="token":
                    status,value=oauth.exchange(s,raw,base)
                elif path in ("account/oauth_info","account/oauth_approve","account/oauth_deny"):
                    accounts.owner(s,token)
                    value=oauth.consent(s,path[8:],data,base)
                elif path.startswith("account/"):
                    value=accounts.account(s,path[8:],data,token,base)
                elif path.startswith("owner/"):
                    accounts.owner(s,token)
                    value=protocol.dispatch(s,path[6:],data,base,accounts.SCOPES)
                elif path.startswith("tools/") or path=="mcp":
                    scopes=accounts.assistant(s,token)
                    if path=="mcp":
                        if self.headers.get("MCP-Protocol-Version",protocol.VERSIONS[0]) not in protocol.VERSIONS:
                            raise Problem(400,"不支持此协议版本")
                        status,value=protocol.rpc(s,data,base,scopes)
                    else:
                        value=protocol.dispatch(s,path[6:],data,base,scopes)
                else:
                    raise Problem(404,"入口不存在")
                # Reaching device poll or minting a grant is not evidence of a tool call.
                if (path.startswith("tools/") or (path=="mcp" and data.get("method")=="tools/call"
                            and isinstance(value,dict) and "result" in value and not value["result"].get("isError"))):
                    s.run("INSERT OR IGNORE INTO public_agent_activity VALUES(?,?)",s.agent["id"],time.time())
            self.respond(status,value)
        except oauth.RegistrationError as exc:
            self.respond(exc.status, {"error":exc.code, "error_description":str(exc)})
        except Problem as exc:
            self.respond(exc.status,{"error":str(exc)})
        except ValueError:
            self.respond(400,{"error":"请求格式不正确"})
        except sqlite3.OperationalError:
            self.respond(503,{"error":"服务暂时繁忙，请稍后重试"})

    do_GET=do_HEAD=do_POST=handle_request


def serve(db,port,base):
    init_db(db)
    with closing(connect(db)) as con:
        con.executescript(accounts.SCHEMA+oauth.SCHEMA+bindings.SCHEMA+agent_links.SCHEMA)
    server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    server.db=db
    server.base=(base or f"http://127.0.0.1:{server.server_port}/connect").rstrip("/")
    server.limits=Limits()
    return server


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",required=True)
    parser.add_argument("--port",type=int,default=18869)
    parser.add_argument("--base")
    args=parser.parse_args()
    with serve(args.db,args.port,args.base) as server:
        print(server.base,flush=True)
        server.serve_forever()
