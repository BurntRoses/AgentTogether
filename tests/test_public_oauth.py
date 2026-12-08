"""Test the protocol a remote host uses for discovery, browser approval and PKCE."""
import base64
import hashlib
import json
import secrets
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs,urlencode,urlsplit
from urllib.request import Request,build_opener
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from clients.public_connect import NoRedirect,Remote
from public_relay.__main__ import serve

class OAuth(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.server=serve(Path(self.tmp.name)/"store",0,None)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever,daemon=True).start();self.addCleanup(self.server.shutdown)
        self.base=self.server.base
        self.remote=Remote(self.base)
        self.owner=self.remote.post("account/register",{"name":"Tester","username":"tester","password":secrets.token_urlsafe(12)})["session"]
        self.opener=build_opener(NoRedirect())

    def begin(self,method="none"):
        redirect="http://127.0.0.1:8177/callback"
        c=self.remote.post("register",{"client_name":"host","redirect_uris":[redirect],"token_endpoint_auth_method":method})
        verifier=secrets.token_urlsafe(60)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        p=dict(client_id=c["client_id"],redirect_uri=redirect,response_type="code",state="client-state",
               scope="read pair",code_challenge_method="S256",code_challenge=challenge,resource=self.base+"/mcp")
        with self.assertRaises(HTTPError) as e:
            self.opener.open(self.base+"/authorize?"+urlencode(p))
        with e.exception as resp:
            self.assertEqual(resp.code,302)
            key=resp.headers["Location"].split("#authorize=")[1]
        claim={k:p[k] for k in ("client_id","redirect_uri","resource")}
        claim.update(grant_type="authorization_code",code_verifier=verifier)
        if "client_secret" in c:claim["client_secret"]=c["client_secret"]
        return key,claim

    def exchange(self,claim):
        req=Request(self.base+"/token",data=urlencode(claim).encode(),headers={"Content-Type":"application/x-www-form-urlencoded"})
        try:
            with self.opener.open(req) as r:return r.status,json.load(r)
        except HTTPError as exc:
            with exc:return exc.code,json.load(exc)

    def test_public_and_confidential(self):
        for method in ("none","client_secret_post"):
            key,claim=self.begin(method)
            info=self.remote.post("account/oauth_info",{"request":key},self.owner)
            self.assertEqual(set(info["scopes"]),{"read","pair"})
            decision=self.remote.post("account/oauth_approve",{"request":key,"scopes":["read"]},self.owner)
            q=parse_qs(urlsplit(decision["redirect"]).query)
            self.assertEqual(q["state"],["client-state"])
            claim["code"]=q["code"][0]
            self.assertNotEqual(self.exchange(dict(claim,code_verifier="a"*64))[0],200)
            self.assertNotEqual(self.exchange(dict(claim,redirect_uri="http://127.0.0.1:9000/callback"))[0],200)
            if method!="none":self.assertNotEqual(self.exchange(dict(claim,client_secret="wrong"))[0],200)
            status,result=self.exchange(claim);self.assertEqual((status,result.get("scope")),(200,"read"),result)
            identity=self.remote.post("tools/identity",{},result["access_token"])
            self.assertEqual(identity["permissions"],["read"])
            self.assertNotEqual(self.exchange(claim)[0],200)
            with self.assertRaisesRegex(ValueError,"403"):
                self.remote.post("tools/invite",{},result["access_token"])

    def test_desktop_redirect_fallback_and_chat_suggestions(self):
        req = Request(self.base+"/register", data=json.dumps({
            "client_name":"WorkBuddy Connector", "redirect_uris":["workbuddy://connector/oauth/callback"],
            "token_endpoint_auth_method":"none", "grant_types":["authorization_code","refresh_token"],
        }).encode(), headers={"Content-Type":"application/json"})
        with self.assertRaises(HTTPError) as err:
            self.opener.open(req)
        with err.exception as res:
            self.assertEqual((res.code,json.load(res)["error"]),(400,"invalid_redirect_uri"))
        key,claim=self.begin()
        decision=self.remote.post("account/oauth_approve",{"request":key,"scopes":["pair","read"]},self.owner)
        claim["code"]=parse_qs(urlsplit(decision["redirect"]).query)["code"][0]
        status,result=self.exchange(claim)
        self.assertEqual(status,200)
        token=result["access_token"]
        def rpc(method,params):
            return self.remote.post("mcp",{"jsonrpc":"2.0","id":1,"method":method,"params":params},token)
        self.assertIn("prompts",rpc("initialize",{})["result"]["capabilities"])
        choices=rpc("tools/call",{"name":"identity","arguments":{}})["result"]["structuredContent"]["next_steps"]
        self.assertEqual([c["name"] for c in choices],["connect_own","invite_collaborator","review_invitation"])
        names={p["name"] for p in rpc("prompts/list",{})["result"]["prompts"]}
        self.assertNotIn("first_message",names)
        for c in choices:
            self.assertIn(c["name"],names)
            draft=rpc("prompts/get",{"name":c["name"]})["result"]["messages"]
            self.assertEqual(draft,[{"role":"user","content":{"type":"text","text":c["prompt"]}}])
        self.assertEqual(self.remote.post("tools/contacts",{},token)["connections"],[])

    def test_deny_and_bad_targets(self):
        key,_=self.begin()
        with self.assertRaisesRegex(ValueError,"403"):
            self.remote.post("account/oauth_approve",{"request":key,"scopes":["send"]},self.owner)
        decision=self.remote.post("account/oauth_deny",{"request":key},self.owner)
        self.assertIn("error=access_denied",decision["redirect"])
        with self.assertRaisesRegex(ValueError,"410"):
            self.remote.post("account/oauth_info",{"request":key},self.owner)
        with self.assertRaisesRegex(ValueError,"400"):
            self.remote.post("register",{"redirect_uris":["http://not-loopback.invalid/callback"]})

if __name__=="__main__":unittest.main()
