"""Two paired device clients and two independent owners on a disposable HTTP broker."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing

from connector_scope import start, ORIGIN
from http_acceptance import Transport


class ProductDevices(unittest.TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        self.database = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "合成协作.sqlite"
        self.servers = self.stack.enter_context(ExitStack())
        self.base = f"http://127.0.0.1:{start(self.servers, self.database)}"
        self.a, self.b = [self.owner(n) for n in ("青", "叶")]

    def req(self, client, method, path, data=None, status=200):
        actual, body = client.request(method, "/api/" + path, data, False)
        self.assertEqual(actual, status, (path, actual, body.get("error")))
        return body

    def owner(self, name):
        client = Transport(self.base)
        self.req(client, "POST", "register", dict(username=secrets.token_hex(8), name=name,
                                                 password=secrets.token_hex(14)))
        return client

    def pair(self, owner=None, platform="macos"):
        code = self.req(owner or self.a, "POST", "devices/pair", dict(name="隔离试验", platform=platform))
        result = self.req(Transport(self.base), "POST", "device/redeem", dict(code=code["code"]))
        return Transport(self.base, result["token"]), result["device_id"]

    def setup_question(self):
        a = self.req(self.a, "POST", "relay/native/credential", {"name": "甲助手"})
        self.req(self.b, "POST", "relay/native/credential", {"name": "乙助手"})
        invite = self.req(self.a, "POST", "relay/native/setup/invite", {"alias": "审阅者"})
        self.req(self.b, "POST", "relay/native/setup/accept", {"code": invite["code"], "alias": "发起人"})
        return self.req(Transport(self.base, a["token"]), "POST", "native/collaborate",
                        dict(target="审阅者", kind="ask", purpose="校对", content="仅用于这次授权的合成字段"))

    def test_single_use_pairing_and_expiration(self):
        code = self.req(self.a, "POST", "devices/pair", dict(name="设备", platform="windows"))["code"]
        def redeem(_):
            return Transport(self.base).request("POST", "/api/device/redeem", {"code": code}, False)[0]
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(redeem, range(2))), [200, 403])
        code = self.req(self.a, "POST", "devices/pair", dict(name="设备", platform="macos"))["code"]
        with closing(sqlite3.connect(self.database)) as con, con:
            con.execute("UPDATE device_pairings SET expires=0")
        self.assertEqual(redeem(None), 403)
        self.assertEqual(len(self.req(self.a, "GET", "devices")["devices"]), 1)

    def test_token_scope_and_revocation(self):
        d, ident = self.pair()
        self.req(d, "GET", "me", status=401)
        self.req(d, "POST", "relay/native/decision", {}, 401)
        self.req(self.a, "GET", "device/snapshot", status=401)
        self.req(self.b, "DELETE", "devices/" + ident, {}, 404)
        self.req(d, "GET", "device/snapshot")
        self.req(self.a, "DELETE", "devices/" + ident, {})
        self.req(d, "GET", "device/events", status=401)
        self.req(d, "POST", "device/read", {"cursor": 1}, 401)

    def test_device_stream_restart_and_shared_read_state(self):
        first, _ = self.pair()
        second, _ = self.pair(platform="windows")
        peer, _ = self.pair(self.b)
        initial = self.req(first, "GET", "device/snapshot")
        question = self.setup_question()
        stream = self.req(second, "GET", f"device/events?after={initial['cursor']}")
        event, = stream["events"]
        self.assertEqual(event["object_id"], question["handle"])
        self.assertEqual(self.req(peer, "GET", "device/events")["events"], [])
        self.assertEqual(self.req(peer, "GET", "device/snapshot")["approvals"], [])
        self.assertNotIn("仅用于这次授权", json.dumps(self.req(first, "GET", "device/snapshot"), ensure_ascii=False))
        self.servers.close()
        self.base = f"http://127.0.0.1:{start(self.servers, self.database)}"
        first.base = second.base = self.base
        self.assertEqual(self.req(first, "GET", "device/events"), stream)
        stamp = self.req(first, "POST", "device/read", {"cursor": event["cursor"]})
        self.assertEqual(self.req(second, "POST", "device/read", {"cursor": event["cursor"]}), stamp)
        self.assertEqual(self.req(second, "GET", "device/events")["events"][0]["read_at"], stamp["read_at"])
        receipts = self.req(first, "GET", f"device/events?after={stream['cursor']}")
        self.assertEqual([e["read_of"] for e in receipts["events"]], [event["cursor"]])
        self.assertEqual(self.req(second, "GET", f"device/events?after={receipts['cursor']}")["events"], [])

    def test_stale_notifications_are_checked_again_after_revoke(self):
        peer, _ = self.pair(self.b)
        ask = self.setup_question()
        def decide(action, row):
            data = {k: row[k] for k in ("handle", "digest", "revision")}
            return self.req(self.a, "POST", "relay/native/decision", dict(data, action=action))
        sent = decide("once", ask)
        item, = self.req(peer, "GET", "device/events")["events"]
        self.assertEqual(item["revision"], sent["revision"])
        decide("revoke", sent)
        self.assertEqual(self.req(peer, "GET", "device/events")["events"], [])
        self.req(peer, "POST", "device/read", {"cursor": item["cursor"]}, 404)

    def test_connector_public_listener_stays_isolated(self):
        public = Transport(f"http://127.0.0.1:{start(self.stack, self.database, '--public-url', ORIGIN)}")
        self.req(public, "POST", "device/redeem", {}, 404)
        self.req(public, "GET", "devices", status=404)

    def test_real_probe_and_invalid_cursor(self):
        issued = self.req(self.a, "POST", "relay/native/credential", {"name": "测试助手"})
        def actor():
            return self.req(self.a, "GET", "product/agents")["agents"][0]
        self.assertIsNone(actor()["first_success_at"])
        self.req(Transport(self.base, issued["token"]), "GET", "whoami")
        self.assertIsNotNone(actor()["first_success_at"])
        self.assertIsNone(actor()["verified_platform"])
        d, _ = self.pair()
        self.req(d, "GET", "device/events?after=-1", status=400)
        self.req(d, "GET", "device/events?after=5", status=409)

    def test_installation_requires_human_and_matching_device(self):
        d, device_id = self.pair()
        other, _ = self.pair(platform="windows")
        iid = "a" * 32
        path = "devices/" + device_id + "/installations"
        self.req(self.b, "POST", path, {"installation_id": iid, "name": "工作助手"}, 404)
        self.req(d, "POST", path, {"installation_id": iid, "name": "工作助手"}, 401)
        code = self.req(self.a, "POST", path, {"installation_id": iid, "name": "工作助手"})["code"]
        claim = {"code": code, "installation_id": iid}
        self.req(other, "POST", "device/bind", claim, 403)
        self.req(d, "POST", "device/bind", dict(claim, installation_id="b" * 32), 403)
        auth = self.req(d, "POST", "device/bind", claim)
        self.req(d, "POST", "device/bind", claim, 403)
        host = Transport(self.base, auth["token"])
        self.assertEqual(self.req(host, "GET", "whoami")["agent_id"], auth["agent_id"])
        self.req(host, "GET", "device/snapshot", status=401)
        self.req(host, "POST", "relay/native/decision", {}, 403)
        self.assertIsNotNone(self.req(self.a, "GET", "product/agents")["agents"][0]["last_seen"])
        self.req(self.a, "DELETE", "devices/" + device_id, {})
        self.req(host, "GET", "whoami", status=401)

    def test_revoked_installation_stops_unapproved_outgoing(self):
        self.setup_question()
        d, device_id = self.pair()
        iid = "c" * 32
        code = self.req(self.a, "POST", "devices/" + device_id + "/installations",
                        {"installation_id": iid, "name": "安装"})["code"]
        key = self.req(d, "POST", "device/bind", {"code": code, "installation_id": iid})["token"]
        row = self.req(Transport(self.base, key), "POST", "native/collaborate",
                       dict(target="审阅者", kind="ask", purpose="额外问题", content="第二个问题"))
        installations = self.req(self.a, "GET", "product/agents")["agents"]
        epoch = next(i["epoch"] for a in installations for i in a.get("installations", []) if i["installation_id"] == iid)
        self.req(self.a, "POST", f"devices/{device_id}/installations/{iid}/revoke", {"epoch": epoch})
        data = {k: row[k] for k in ("handle", "digest", "revision")}
        self.req(self.a, "POST", "relay/native/decision", dict(data, action="once"), 409)
        self.assertFalse(self.req(self.b, "GET", "relay/native")["items"])

    def test_owner_can_revoke_one_installation_and_keep_sibling(self):
        device, device_id = self.pair()
        base = f"devices/{device_id}/installations"
        def ticket(i):
            return self.req(self.a, "POST", base, {"installation_id": i, "name": "测试安装"})["code"]
        def bind(i):
            result = self.req(device, "POST", "device/bind", {"installation_id": i, "code": ticket(i)})
            return Transport(self.base, result["token"])
        def epoch(i):
            agents = self.req(self.a, "GET", "product/agents")["agents"]
            return next(x["epoch"] for a in agents for x in a.get("installations", []) if x["installation_id"] == i)

        iid = "d" * 32
        original, sibling = bind(iid), bind("e" * 32)
        url = f"{base}/{iid}/revoke"
        version = {"epoch": epoch(iid)}
        pending = ticket(iid)
        self.req(self.b, "POST", url, version, 404)
        self.req(original, "POST", url, version, 403)
        self.req(self.a, "POST", url, version)
        self.req(self.a, "POST", url, version)
        self.req(original, "GET", "whoami", status=401)
        self.req(device, "POST", "device/bind", {"installation_id": iid, "code": pending}, 403)
        self.req(sibling, "GET", "whoami")
        replacement = bind(iid)
        self.req(self.a, "POST", url, version, 409)
        self.req(replacement, "GET", "whoami")
