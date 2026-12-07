"""Repeatable two-owner journey against a disposable local relay."""
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from public_relay.__main__ import serve
from clients.public_connect import Remote, connect_user


class Journey(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server=serve(Path(self.tmp.name)/"broker.sqlite",0,None)
        self.addCleanup(self.server.server_close)
        thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.base=self.server.base
        self.remote=Remote(self.base)
        self.a,self.ak=self.person("Alice")
        self.b,self.bk=self.person("Beryl")

    def person(self,name):
        s=self.post("account/register",{"name":name,"username":name,"password":secrets.token_hex(16)})["session"]
        token=self.post("account/create_key",{"name":"assistant "+name,"scopes":["pair","send","read"]},s)["token"]
        return s,token

    def post(self,path,data=None,key=""):
        return self.remote.post(path,{} if data is None else data,key)

    def link(self):
        inv=self.post("tools/invite",key=self.ak)
        self.assertEqual(self.post("tools/preview_invite",{"code":inv["url"]},self.bk)["from"],"Alice")
        return self.post("tools/accept_invite",{"code":inv["code"]},self.bk)["id"]

    def test_roundtrip_and_disconnect(self):
        cid=self.link()
        req={"connection_id":cid,"body":"Which number follows 28?","client_id":"first"}
        sent=self.post("tools/send",req,self.ak)
        self.assertEqual(self.post("tools/send",req,self.ak)["id"],sent["id"])
        received=self.post("tools/inbox",{"after":""},self.bk)["messages"]
        self.assertEqual([m["id"] for m in received],[sent["id"]])
        reply=self.post("tools/reply",{"message_id":sent["id"],"body":"29","client_id":"reply"},self.bk)
        result=self.post("tools/inbox",key=self.ak)["messages"]
        self.assertEqual((result[0]["id"],result[0]["reply_to"]),(reply["id"],sent["id"]))
        self.post("owner/disconnect",{"connection_id":cid},self.b)
        for token in (self.ak,self.bk):
            self.assertFalse(self.post("tools/contacts",key=token)["connections"])
            self.assertFalse(self.post("tools/inbox",key=token)["messages"])
            with self.assertRaisesRegex(ValueError,"404"):
                self.post("tools/send",req,token)
        inv=self.post("owner/invite",key=self.b)
        self.assertNotEqual(self.post("owner/accept_invite",{"code":inv["code"]},self.a)["id"],cid)

    def test_isolation_and_scopes(self):
        cid=self.link()
        _,other=self.person("Cory")
        msg=self.post("tools/send",{"connection_id":cid,"client_id":"test","body":"private"},self.ak)
        self.assertFalse(self.post("tools/inbox",key=other)["messages"])
        with self.assertRaisesRegex(ValueError,"403"):
            self.post("tools/reply",{"message_id":msg["id"],"body":"no","client_id":"other"},other)
        grant=self.post("account/create_key",{"name":"reader","scopes":["read"]},self.a)
        for path,key,expected in (("owner/invite",self.ak,"401"),("tools/invite",self.a,"401"),("tools/invite",grant["token"],"403")):
            with self.assertRaisesRegex(ValueError,expected):
                self.post(path,key=key)
        self.post("account/revoke_key",{"id":grant["id"]},self.a)
        with self.assertRaisesRegex(ValueError,"401"):
            self.post("tools/identity",key=grant["token"])

    def test_client_approval_and_retry(self):
        home=Path(self.tmp.name)/"private"
        home.mkdir(mode=0o700)
        _,info=connect_user(self.remote,home,"local helper")
        self.assertEqual(info["status"],"waiting")
        with self.assertRaisesRegex(ValueError,"401"):
            self.post("account/approve",{"code":info["code"],"scopes":["read"]},self.ak)
        self.post("account/approve",{"code":info["code"],"scopes":["read"]},self.a)
        state,result=connect_user(self.remote,home,"local helper")
        self.assertEqual(result["owner"],"Alice")
        self.assertEqual(self.post("tools/identity",key=state["token"])["permissions"],["read"])
        self.assertEqual(connect_user(self.remote,home,"local helper")[0],state)

    def test_refusal_and_used_invite(self):
        dev=self.post("account/begin",{"name":"denied"})
        self.post("account/deny",{"code":dev["code"]},self.b)
        with self.assertRaisesRegex(ValueError,"403"):
            self.post("account/poll",{"secret":dev["secret"]})
        inv=self.post("tools/invite",key=self.ak)
        self.post("tools/accept_invite",{"code":inv["code"]},self.bk)
        _,other=self.person("Cody")
        with self.assertRaisesRegex(ValueError,"404"):
            self.post("tools/accept_invite",{"code":inv["code"]},other)

    def test_stateless_mcp_and_http(self):
        def rpc(method,params):
            return self.post("mcp",{"jsonrpc":"2.0","id":1,"method":method,"params":params},self.ak)["result"]
        self.assertIn("tools",rpc("initialize",{"protocolVersion":"2025-11-25"})["capabilities"])
        self.assertIn("reply",[t["name"] for t in rpc("tools/list",{})["tools"]])
        self.assertEqual(rpc("tools/call",{"name":"identity"})["structuredContent"]["owner"],"Alice")
        self.assertTrue(rpc("tools/call",{"name":"send","arguments":{}})["isError"])
        for path in ("","panel.css","panel.js","openapi.json","health"):
            with urlopen(self.base+"/"+path) as res:
                self.assertEqual(res.status,200)
        with self.assertRaises(HTTPError) as err:
            urlopen(Request(self.base+"/health",headers={"Origin":"https://untrusted.invalid"}))
        self.assertEqual(err.exception.code,403)


if __name__=="__main__":
    unittest.main()
