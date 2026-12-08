"""Repeatable two-owner journey against a disposable local relay."""
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from public_relay.__main__ import serve
from clients.public_connect import Remote, connect_user, invitation_code, save
from clients import public_connect


class ClientInvite(unittest.TestCase):
    def test_invite_payload_and_output(self):
        with tempfile.TemporaryDirectory() as home, patch.object(public_connect, "Remote") as remote:
            instance = remote.return_value
            instance.base = "https://relay.example/connect"
            save(Path(home)/"connection.json", {"base":instance.base, "token":"assistant-A"})
            invitation = {"share_text":"完整邀请"}
            for flags, payload in (([], {}), (["--own"], {"audience":"self"})):
                instance.post.reset_mock()
                instance.post.side_effect = [{"owner":"本人"}, invitation]
                output = StringIO()
                argv = ["client", "--connect", "--invite", "--state-dir", home, *flags]
                with patch.object(sys, "argv", argv), redirect_stdout(output):
                    public_connect.main()
                self.assertEqual(instance.post.call_args.args, ("tools/invite", payload, "assistant-A"))
                self.assertEqual(json.loads(output.getvalue())["invitation"], invitation)

            instance.post.reset_mock()
            instance.post.side_effect = [{"owner":"本人"}, public_connect.ServiceError(400, "不支持此参数")]
            with patch.object(sys, "argv", argv), self.assertRaisesRegex(ValueError, "HTTP 400"):
                public_connect.main()
            self.assertEqual(instance.post.call_count, 2)  # identity and the single restricted invitation

    def test_own_requires_connect_and_invite(self):
        for flags in (["--connect"], ["--call", "invite", "--invite"], ["--connect", "--join", "--invite"]):
            with self.subTest(flags=flags), patch.object(sys, "argv", ["client", "--own", *flags]), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as error:
                    public_connect.main()
                self.assertEqual(error.exception.code, 2)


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
        inv=self.post("tools/invite",key=self.bk)
        self.assertNotEqual(self.post("tools/accept_invite",{"code":inv["code"]},self.ak)["id"],cid)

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
        self.post("account/approve",{"code":info["url"].split("=")[1],"verify_code":info["code"],"scopes":["read"]},self.a)
        state,result=connect_user(self.remote,home,"local helper")
        self.assertEqual(result["owner"],"Alice")
        self.assertEqual(self.post("tools/identity",key=state["token"])["permissions"],["read"])
        self.assertEqual(connect_user(self.remote,home,"local helper")[0],state)
        second = Path(self.tmp.name)/"second"
        second.mkdir(mode=0o700)
        _, info = connect_user(self.remote, second, "review assistant")
        self.post("account/approve", {"code":info["url"].split("=")[1], "verify_code":info["code"],
                                    "scopes":["pair","read","send"]}, self.a)
        other, result = connect_user(self.remote, second, "review assistant")
        self.assertEqual(result["owner"], "Alice")
        self.assertNotEqual(other["token"], state["token"])
        self.assertEqual(self.post("tools/identity", key=other["token"])["assistant"], "review assistant")

    def test_no_account_only_or_other_assistant_delivery(self):
        inv=self.post("tools/invite",key=self.ak)
        self.assertIn(inv["url"],inv["share_text"])
        for path,data in (("owner/invite",{}),("owner/accept_invite",{"code":inv["code"]})):
            with self.assertRaisesRegex(ValueError,"403"):
                self.post(path,data,self.b)
        self.assertEqual(self.post("owner/contacts",key=self.b)["connections"],[])
        cid=self.post("tools/accept_invite",{"code":inv["code"]},self.bk)["id"]
        another=self.post("account/create_key",{"name":"Other","scopes":["pair","read","send"]},self.b)["token"]
        req={"connection_id":cid,"body":"For B only","client_id":"separate"}
        m=self.post("tools/send",req,self.ak)
        self.assertFalse(self.post("tools/inbox",key=another)["messages"])
        self.assertFalse(self.post("tools/contacts",key=another)["connections"])
        for op,args in (("send",req),("disconnect",{"connection_id":cid}),("claim_connection",{"connection_id":cid}),
                        ("reply",{"message_id":m["id"],"body":"No","client_id":"x"}),("inbox",{"after":m["id"]}),
                        ("accept_invite",{"code":inv["code"]})):
            with self.assertRaisesRegex(ValueError,"40[34]"):
                self.post("tools/"+op,args,another)
        agents=self.post("account/agents",key=self.b)["agents"]
        bound=next(a for a in agents if a["name"]=="assistant Beryl")
        self.post("account/revoke_key",{"id":bound["id"]},self.b)
        contact=self.post("tools/contacts",key=self.ak)["connections"][0]
        self.assertEqual((contact["state"],contact["can_send"]),("paused",False))
        with self.assertRaisesRegex(ValueError,"409"):
            self.post("tools/send",req,self.ak)

    def test_device_url_and_unused_key_do_not_prove_possession(self):
        self.assertIsNone(self.post("account/agents",key=self.a)["agents"][0]["first_seen"])
        dev=self.post("account/begin",{"name":"my device"});request=dev["url"].split("=")[1]
        self.assertNotIn(dev["code"],dev["url"])
        for proof in ("wrong",request[:10]):
            with self.assertRaisesRegex(ValueError,"403"):
                self.post("account/approve",{"code":request,"verify_code":proof,"scopes":["read"]},self.a)
        self.assertEqual(self.post("account/poll",{"secret":dev["secret"]})["status"],"waiting")
        self.post("account/approve",{"code":request,"verify_code":dev["code"],"scopes":["read"]},self.a)
        tok=self.post("account/poll",{"secret":dev["secret"]})["token"]
        self.assertIsNone(self.post("account/agents",key=self.a)["agents"][0]["first_seen"])
        self.post("tools/identity",key=tok)
        self.assertTrue(self.post("account/agents",key=self.a)["agents"][0]["first_seen"])

    def test_legacy_contacts_require_each_side_and_exclude_prior_mail(self):
        from storage import connect,Service
        from contextlib import closing
        with closing(connect(self.server.db)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            left=Service(db);right=Service(db)
            left.authenticate(None,self.a);right.authenticate(None,self.b)
            code=left.connection_invite({})["code"]
            row=right.accept_connection({"code":code})
            old=left.send_connection({"alias":"Beryl","body":"earlier","client_id":"past"})
        cid=row["id"]
        self.assertEqual(self.post("tools/contacts",key=self.ak)["connections"],[])
        def select(session):
            grant = self.post("account/agents", key=session)["agents"][0]["id"]
            return self.post("account/bind_connection", {"connection_id":cid, "agent_id":grant}, session)
        select(self.a)
        with self.assertRaisesRegex(ValueError,"409"):
            self.post("tools/send",{"connection_id":cid,"body":"wait","client_id":"wait"},self.ak)
        self.assertEqual(select(self.b)["state"],"ready")
        self.assertFalse(self.post("tools/inbox",key=self.bk)["messages"])
        with self.assertRaisesRegex(ValueError,"403"):
            self.post("tools/reply",{"message_id":old["id"],"body":"no","client_id":"x"},self.bk)

    def test_unused_legacy_invite_and_one_way_permissions(self):
        from contextlib import closing
        from storage import Service, connect
        with closing(connect(self.server.db)) as db, db:
            left = Service(db)
            left.authenticate(None, self.a)
            old_invite = left.connection_invite({})["code"]
        reader = self.post("account/create_key", {"name":"Receive only","scopes":["pair","read"]}, self.b)["token"]
        self.assertIsNone(self.post("tools/preview_invite", {"code":old_invite}, reader)["assistant"])
        linked = self.post("tools/accept_invite", {"code":old_invite}, reader)
        self.assertEqual(linked["state"], "needs_binding")
        target = {"connection_id":linked["id"]}
        agent_id = self.post("account/agents", key=self.a)["agents"][0]["id"]
        a_contact = self.post("account/bind_connection", dict(target, agent_id=agent_id), self.a)
        self.assertEqual((a_contact["can_send"], a_contact["can_receive"]), (True, False))
        b_contact = self.post("tools/accept_invite", {"code":old_invite}, reader)
        self.assertEqual((b_contact["id"], b_contact["can_send"], b_contact["can_receive"]),
                         (linked["id"], False, True))
        req = dict(target, body="one way", client_id="one")
        self.post("tools/send", req, self.ak)
        self.assertEqual(len(self.post("tools/inbox", key=reader)["messages"]), 1)
        with self.assertRaisesRegex(ValueError, "403"):
            self.post("tools/send", req, reader)

    def test_issuer_can_withdraw_an_unused_invite(self):
        invitation = self.post("tools/invite", key=self.ak)
        original = {"code":invitation["url"]}
        other = self.post("account/create_key", {"name":"Second","scopes":["pair","read"]}, self.a)["token"]
        for key in (other, self.bk):
            with self.assertRaisesRegex(ValueError, "404"):
                self.post("tools/cancel_invite", original, key)
        for attempt in range(2):
            self.assertTrue(self.post("tools/cancel_invite", original, self.ak)["cancelled"])
        with self.assertRaisesRegex(ValueError, "404"):
            self.post("tools/accept_invite", original, self.bk)
        fresh = {"code":self.post("tools/invite", key=self.ak)["url"]}
        self.post("tools/accept_invite", fresh, self.bk)
        with self.assertRaisesRegex(ValueError, "409"):
            self.post("tools/cancel_invite", fresh, self.ak)

    def test_refusal_and_used_invite(self):
        dev=self.post("account/begin",{"name":"denied"})
        self.post("account/deny",{"code":dev["url"].split("=")[1]},self.b)
        with self.assertRaisesRegex(ValueError,"403"):
            self.post("account/poll",{"secret":dev["secret"]})
        inv=self.post("tools/invite",key=self.ak)
        self.post("tools/accept_invite",{"code":inv["code"]},self.bk)
        _,other=self.person("Cody")
        with self.assertRaisesRegex(ValueError,"404"):
            self.post("tools/accept_invite",{"code":inv["code"]},other)

    def test_invited_account_and_ordinary_invite(self):
        address=self.post("tools/identity",key=self.bk)["receive_address"]
        invitation=self.post("tools/invite",{"recipient_address":address},self.ak)
        code={"code":invitation["url"]}
        _,other=self.person("Another")
        for op in ("preview_invite","accept_invite"):
            with self.assertRaisesRegex(ValueError,"404"):
                self.post("tools/"+op,code,other)
        preview=self.post("tools/preview_invite",code,self.bk)
        self.assertIn("邀请人：Alice",preview["confirmation_text"])
        self.assertIn("助手：assistant Alice",preview["confirmation_text"])
        self.assertEqual(self.post("tools/accept_invite",code,self.bk)["state"],"ready")
        self.assertNotIn(address,invitation["share_text"])

    def test_correlated_check_is_private_and_read_only(self):
        cid=self.link()
        def send(body):
            return self.post("tools/send",{"connection_id":cid,"client_id":body,"body":body},self.ak)["id"]
        original=send("26 minus 7?")
        another=send("second question")
        query={"message_id":original}
        self.assertEqual(self.post("tools/check_reply",query,self.ak)["status"],"waiting")
        for key in (self.bk,self.post("account/create_key",{"name":"Other","scopes":["read"]},self.a)["token"]):
            with self.assertRaisesRegex(ValueError,"404"):
                self.post("tools/check_reply",query,key)
        answer=self.post("tools/reply",{"message_id":original,"client_id":"answer","body":"19"},self.bk)
        result=self.post("tools/check_reply",query,self.ak)
        self.assertEqual((result["status"],result["replies"][0]["id"],result["replies"][0]["body"]),("replied",answer["id"],"19"))
        self.assertFalse(result["has_earlier"])
        self.assertEqual(self.post("tools/check_reply",{"message_id":another},self.ak)["status"],"waiting")
        self.post("owner/disconnect",{"connection_id":cid},self.b)
        with self.assertRaisesRegex(ValueError,"404"):
            self.post("tools/check_reply",query,self.ak)

    def test_whole_invite_and_revoked_client_first_use(self):
        invitation=self.post("tools/invite",key=self.ak)
        for text in (invitation["code"],invitation["url"],invitation["share_text"]):
            self.assertEqual(invitation_code(text,self.base),invitation["code"])
        for text in (invitation["url"].replace(self.base,self.base+"/other"),
                     invitation["url"]+"X", invitation["url"]+" "+self.post("tools/invite",key=self.ak)["url"]):
            with self.assertRaises(ValueError):
                invitation_code(text,self.base)
        with urlopen(self.base+"/start") as page:
            self.assertIn((self.base+"/mcp").encode(),page.read())
        home=Path(self.tmp.name)/"reconnect"
        home.mkdir(mode=0o700)
        save(home/"connection.json",{"base":self.base,"token":self.ak})
        ident=self.post("account/agents",key=self.a)["agents"][0]["id"]
        self.post("account/revoke_key",{"id":ident},self.a)
        new,info=connect_user(self.remote,home,"A replacement")
        self.assertNotIn("token",new)
        self.assertEqual(info["status"],"waiting")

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
