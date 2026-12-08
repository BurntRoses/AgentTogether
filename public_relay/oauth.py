"""Authorization-code flow for remote MCP hosts, using OAuthLib's PKCE validation."""
import hmac
import json
import re
import secrets
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode, urlsplit

from oauthlib.oauth2 import RequestValidator, WebApplicationServer, OAuth2Error
from storage import Problem, digest
from . import accounts

SCHEMA="""
CREATE TABLE IF NOT EXISTS public_clients (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, redirects TEXT NOT NULL, method TEXT NOT NULL, secret TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS public_oauth_requests (
 hash TEXT PRIMARY KEY, query TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS public_codes (
 hash TEXT PRIMARY KEY, client TEXT NOT NULL, owner TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
 redirect TEXT NOT NULL, scopes TEXT NOT NULL, challenge TEXT NOT NULL, expires REAL NOT NULL);
"""
SCOPES=sorted(accounts.SCOPES)


def metadata(base,resource=False):
    if resource:
        return {"resource":base+"/mcp","authorization_servers":[base],"scopes_supported":SCOPES,
                "bearer_methods_supported":["header"],"resource_name":"AgentTogether"}
    return {"issuer":base,"authorization_endpoint":base+"/authorize","token_endpoint":base+"/token",
            "registration_endpoint":base+"/register","response_types_supported":["code"],
            "grant_types_supported":["authorization_code"],"code_challenge_methods_supported":["S256"],
            "scopes_supported":SCOPES,"token_endpoint_auth_methods_supported":["none","client_secret_post"]}


def params(raw):
    pairs=parse_qsl(raw,keep_blank_values=True,max_num_fields=32)
    if len(dict(pairs))!=len(pairs):
        raise Problem(400,"请求含重复字段")
    return dict(pairs)


def valid_redirect(uri):
    if not isinstance(uri,str) or len(uri)>1024 or not uri.isascii() or any(ord(ch)<=32 or ord(ch) in (92,127) for ch in uri):
        return False
    try:
        u=urlsplit(uri)
        port=u.port
        return bool(u.hostname and not u.username and not u.password and not u.fragment and (
            u.scheme=="https" or u.scheme=="http" and u.hostname in ("127.0.0.1","localhost","::1")))
    except ValueError:
        return False


class RegistrationError(Problem):
    def __init__(self, code, description):
        super().__init__(400, description)
        self.code = code


def register(s,data):
    uris=data.get("redirect_uris")
    method=data.get("token_endpoint_auth_method","none")
    if not isinstance(uris,list) or not 1<=len(uris)<=8 or not all(map(valid_redirect,uris)):
        # RFC 7591 section 3.2.2. WorkBuddy uses this code to switch to its loopback callback.
        raise RegistrationError("invalid_redirect_uri", "Use a registered HTTPS or loopback HTTP redirect_uri.")
    if method not in ("none","client_secret_post"):
        raise RegistrationError("invalid_client_metadata", "Unsupported token_endpoint_auth_method.")
    name=data.get("client_name","远程助手")
    if not isinstance(name,str) or not 1<=len(name)<=80:
        raise RegistrationError("invalid_client_metadata", "Provide a client_name of 1 to 80 characters.")
    ident=secrets.token_urlsafe(24)
    result={"client_id":ident,"client_name":name,"redirect_uris":uris,"grant_types":["authorization_code"],
            "response_types":["code"],"token_endpoint_auth_method":method,"client_id_issued_at":int(time.time())}
    secret=None
    if method=="client_secret_post":
        secret=secrets.token_urlsafe(32)
        result.update(client_secret=secret,client_secret_expires_at=0)
    s.run("INSERT INTO public_clients VALUES(?,?,?,?,?,?)",ident,name,json.dumps(uris),method,digest(secret) if secret else None,time.time())
    return result


class Validator(RequestValidator):
    def __init__(self,s):
        self.s=s

    def validate_client_id(self,client_id,request):
        row=self.s.one("SELECT * FROM public_clients WHERE id=?",client_id)
        if row:
            request.client=SimpleNamespace(client_id=client_id,info=row)
        return bool(row)

    def validate_redirect_uri(self,client_id,redirect_uri,request):
        if not valid_redirect(redirect_uri):
            return False
        for registered in json.loads(request.client.info["redirects"]):
            if registered==redirect_uri:
                return True
            r=urlsplit(registered)
            u=urlsplit(redirect_uri)
            if (r.scheme=="http" and r.hostname in ("127.0.0.1","localhost","::1") and u.scheme==r.scheme
                    and u.hostname==r.hostname and r.path==u.path and r.query==u.query):
                return True
        return False

    def get_default_redirect_uri(self,*_):
        return None

    def is_pkce_required(self,*_):
        return True

    def get_default_scopes(self,*_):
        return SCOPES

    def validate_scopes(self,client_id,scopes,client,request):
        return bool(scopes) and set(scopes)<=accounts.SCOPES

    def validate_response_type(self,client_id,response_type,client,request):
        return response_type=="code"

    def client_authentication_required(self,request):
        return not self.validate_client_id(request.client_id,request) or request.client.info["method"]!="none"

    def authenticate_client(self,request):
        return bool(request.client and request.client_secret and request.client.info["secret"] and
                    hmac.compare_digest(request.client.info["secret"],digest(request.client_secret)))

    def authenticate_client_id(self,client_id,request):
        return self.validate_client_id(client_id,request) and request.client.info["method"]=="none"

    def validate_grant_type(self,client_id,grant_type,client,request):
        return grant_type=="authorization_code"

    def save_authorization_code(self,client_id,code,request):
        self.s.run("DELETE FROM public_codes WHERE expires<=?",time.time())
        self.s.run("INSERT INTO public_codes VALUES(?,?,?,?,?,?,?)",digest(code["code"]),client_id,self.s.owner,
                   request.redirect_uri," ".join(request.scopes),request.code_challenge,time.time()+120)

    def validate_code(self,client_id,code,client,request):
        row=self.s.one("SELECT * FROM public_codes WHERE hash=? AND client=? AND expires>?",digest(code),client_id,time.time())
        if row:
            request.grant=row
            request.scopes=row["scopes"].split()
            request.user=row["owner"]
        return bool(row)

    def get_code_challenge(self,code,request):
        return request.grant["challenge"]

    def get_code_challenge_method(self,code,request):
        return "S256"

    def confirm_redirect_uri(self,client_id,code,redirect_uri,client,request):
        return redirect_uri==request.grant["redirect"]

    def save_bearer_token(self,token,request):
        self.s.user=self.s.one("SELECT * FROM users WHERE id=?",request.user)
        accounts.grant(self.s,request.client.info["name"],request.scopes,digest(token["access_token"]))

    def invalidate_authorization_code(self,client_id,code,request):
        self.s.run("DELETE FROM public_codes WHERE hash=?",digest(code))


def server(s):
    return WebApplicationServer(Validator(s),token_expires_in=90*86400,refresh_token_generator=None)


def begin(s,raw,base):
    p=params(raw)
    if (p.get("resource",base+"/mcp")!=base+"/mcp" or not p.get("redirect_uri") or
            p.get("code_challenge_method")!="S256" or not re.fullmatch(r"[A-Za-z0-9_-]{43}",p.get("code_challenge",""))):
        raise Problem(400,"授权地址或安全校验不正确")
    try:
        server(s).validate_authorization_request(base+"/authorize?"+raw)
    except OAuth2Error as exc:
        raise Problem(400,exc.error) from None
    key=secrets.token_urlsafe(32)
    s.run("DELETE FROM public_oauth_requests WHERE expires<=?",time.time())
    s.run("INSERT INTO public_oauth_requests VALUES(?,?,?)",digest(key),raw,time.time()+600)
    return base+"/#authorize="+key


def consent(s,action,data,base):
    key=digest(data["request"]) if isinstance(data.get("request"),str) else ""
    row=s.one("SELECT * FROM public_oauth_requests WHERE hash=? AND expires>?",key,time.time())
    if not row:
        raise Problem(410,"授权申请已过期")
    p=params(row["query"])
    client=s.one("SELECT name FROM public_clients WHERE id=?",p["client_id"])
    allowed=p.get("scope"," ".join(SCOPES)).split()
    if action=="oauth_info":
        return {"name":client["name"],"destination":urlsplit(p["redirect_uri"]).netloc,"scopes":allowed}
    if action=="oauth_deny":
        from oauthlib.common import add_params_to_uri
        result=add_params_to_uri(p["redirect_uri"],{"error":"access_denied",**({"state":p["state"]} if "state" in p else {})})
    else:
        scopes=accounts.permissions(data.get("scopes"))
        if not set(scopes)<=set(allowed):
            raise Problem(403,"超出该助手申请的权限")
        headers,_,status=server(s).create_authorization_response(base+"/authorize?"+row["query"],scopes=scopes)
        if status!=302 or "Location" not in headers or "error" in params(urlsplit(headers["Location"]).query):
            raise Problem(400,"无法完成这次授权")
        result=headers["Location"]
    s.run("DELETE FROM public_oauth_requests WHERE hash=?",key)
    return {"redirect":result}


def exchange(s,raw,base):
    p=params(raw)
    if (p.get("resource",base+"/mcp")!=base+"/mcp" or p.get("grant_type")!="authorization_code"
            or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}",p.get("code_verifier",""))):
        return 400,{"error":"invalid_request"}
    _,body,status=server(s).create_token_response(base+"/token",http_method="POST",body=raw)
    result=json.loads(body)
    # This service grants access until expiry or revocation; reconnect then.
    result.pop("refresh_token",None)
    return status,result
