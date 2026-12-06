"""Local-only synchronization. The UI supplies IDs, never configuration text or executable paths."""
from contextlib import contextmanager
from datetime import datetime, timezone
import time
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

from agent import server_address
from sync_config import ABSENT, Problem, atomic, check_path, conflict, digest, parse, read, render
from sync_discovery import inventory
from sync_vault import SERVICE, account

BRIDGE = Path(__file__).resolve().with_name("sync_mcp.py")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def select(value, allowed):
    if not isinstance(value, list) or not value or any(not isinstance(i, str) or i not in allowed for i in value):
        raise Problem("invalid_selection", "请选择本次预览中的项目。")
    return list(dict.fromkeys(value))


def failure(exc):
    if isinstance(exc, Problem):
        return {"status": exc.code, "message": str(exc)}
    return {"status": "io_error", "message": "无法访问本机文件，请检查目录和写入权限。"}


def stdio_probe(entry):
    """Run our owned entry directly, never execute a command supplied by an existing host config."""
    cmd = [entry["command"], *entry["args"]]
    source = "local_adapter_stdio"
    result = dict(status="unverified", probe_source=source, checked_at=now(), verified_at=None, host_verified=False,
                  model_calls=0, host_ui="unverified", thread_return="unverified")
    try:
        packets = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25",
             "clientInfo": {"name": "AgentTogether sync", "version": "1"},
             "capabilities": {"extensions": {"io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}}}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "whoami", "arguments": {}}},
        ]
        wire = "".join(json.dumps(dict(jsonrpc="2.0", **p)) + "\n" for p in packets)
        proc = subprocess.run(cmd, input=wire.encode(), capture_output=True, timeout=22)
        if proc.returncode in (3, 6):
            code = "needs_authorization" if proc.returncode == 3 else "vault_unavailable"
            return dict(result, status=code, probe_source="local_credential_binding", tool_call=False)
        proc.check_returncode()
        replies = {r["id"]: r["result"] for r in map(json.loads, proc.stdout.splitlines())}
        tools = [t["name"] for t in replies[2]["tools"]]
        if replies[1]["serverInfo"]["name"] != "agenttogether" or "whoami" not in tools:
            return dict(result, status="probe_failed")
        identity = replies[3]
        if identity["isError"]:
            code = identity.get("_meta", {}).get("agenttogether/identityStatus")
            if code not in ("needs_authorization", "broker_unavailable"):
                code = "probe_failed"
            return dict(result, status=code, probe_source="broker_whoami", tool_call="whoami")
        actor = identity["structuredContent"]
        return dict(result, status="adapter_verified", verified_at=now(), actor=actor["agent_id"], owner=actor["owner_id"],
                    scopes=actor["permissions"], tools=tools, tool_call="whoami",
                    identity_source="broker_whoami", mcp_version=replies[1]["serverInfo"]["version"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return dict(result, status="probe_failed")


def host_configuration(row, entry):
    installed = row["installation"] or {}
    if row["adapter_id"] != "codex" or installed.get("source") != "cli_version":
        return {"source": "none", "status": "unverified"}
    try:
        proc = subprocess.run([installed["path"], "mcp", "get", "agenttogether", "--json"],
                              cwd=row["root"], env={**os.environ, "CODEX_HOME": row["root"]},
                              capture_output=True, timeout=6, check=True)
        config = json.loads(proc.stdout)
        transport = config["transport"]
        matched = config.get("enabled", True) and all(transport.get(k) == v for k, v in entry.items())
        status = "matched" if matched else "different"
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        status = "unverified"
    return {"source": "codex_mcp_get", "status": status}


class Engine:
    def __init__(self, state, homes, workspaces=(), server="http://127.0.0.1:8765", credential_dir=None, device_id=None):
        self.device_id = device_id
        self.state = Path(state).absolute()
        self.store = self.state / "sync-v1.json"
        self.homes = [Path(x).absolute() for x in homes]
        self.workspaces = [Path(x).absolute() for x in workspaces]
        self.server = server_address(server)[0]
        self.credentials = str(Path(credential_dir).absolute()) if credential_dir else None
        self.db = {}

    @contextmanager
    def lock(self):
        check_path(self.state)
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.state / "sync.lock"
        check_path(path)
        with path.open("a+b") as handle:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX)
            raw = read(self.store, None)
            self.store_hash = digest(raw)
            self.db = json.loads(raw) if raw else {"plans": {}, "owners": {}, "pending": {}, "probes": {}}
            yield

    def save(self):
        raw = json.dumps(self.db, ensure_ascii=False, allow_nan=False).encode()
        atomic(self.store, raw, self.store_hash, limit=None)
        self.store_hash = digest(raw)

    def entry(self, iid):
        args = ["-I", "-B", str(BRIDGE), "--installation", iid, "--server", self.server]
        if self.credentials:
            args.extend(["--credential-dir", self.credentials])
        return {"command": sys.executable, "args": args}

    def preview(self, row, mode, pid):
        iid = row["installation_id"]
        owner = self.db["owners"].get(iid)
        item = dict(row, action="unavailable", expected_hash=None, rollback_id=pid, diff=[],
                    prerequisites=[], scopes=["local_mcp_configuration"], needs_user=True,
                    expected_owner=owner["changed_by"] if owner else None, result=None)
        if not row["config_path"]:
            return dict(item, action="manual", prerequisites=["select_workspace" if row["adapter_id"] == "workbuddy" else "manual_connector"])
        if not row["installation"] and not (mode == "uninstall" and owner):
            return dict(item, prerequisites=["install_host"])
        path = Path(row["config_path"])
        root = Path(row["root"])
        if not root.is_dir() and not (row["adapter_id"] == "codex" and not root.exists() and root.parent.is_dir()):
            return dict(item, prerequisites=["select_existing_directory"])
        raw = read(path)
        _, _, current = parse(row["adapter_id"], raw)
        wanted = self.entry(iid) if mode == "setup" else None
        item["expected_hash"] = digest(raw)
        if current != (owner["entry"] if owner else None):
            return dict(item, action="conflict", prerequisites=["review_existing_service"])
        if mode == "uninstall" and not owner:
            return dict(item, action="unchanged")
        action = "unchanged" if wanted == current else "remove" if wanted is None else "update" if owner else "add"
        if action != "unchanged":
            render(row["adapter_id"], raw, current, wanted, owner["created_group"] if owner else False)
        return dict(item, action=action, diff=[] if action == "unchanged" else [dict(
                    op=action, field=("mcp_servers" if row["adapter_id"] == "codex" else "mcpServers") + ".agenttogether",
                    before=owner["entry"] if owner else None, after=wanted,
                    server=self.server if wanted else None, executable=sys.executable if wanted else None,
                    entrypoint=str(BRIDGE) if wanted else None)],
                    needs_user=action != "unchanged",
                    prerequisites=["host_trust", "installation_credential"] if wanted else [],
                    credential_ref={"service": SERVICE, "account": account(iid, self.server)} if wanted else None)

    def plan(self, rows, req):
        ids = select(req.get("installation_ids", list(rows)), rows)
        mode = req.get("mode", "setup")
        if mode not in ("setup", "uninstall"):
            raise Problem("invalid_request", "未知计划类型。")
        pid = uuid.uuid4().hex
        items = []
        for iid in ids:
            try:
                item = self.preview(rows[iid], mode, pid)
            except (OSError, ValueError) as exc:
                item = dict(rows[iid], action="conflict", result=failure(exc), expected_hash=None,
                            diff=[], prerequisites=["review_configuration"], needs_user=True, rollback_id=pid,
                            scopes=["local_mcp_configuration"])
            items.append(item)
        plan = dict(plan_id=pid, mode=mode, status="planned", selected=[], created_at=now(), items=items)
        self.db["plans"][pid] = {"view": plan, "server": self.server, "credentials": self.credentials,
                                 "entrypoint": str(BRIDGE), "python": sys.executable, "history": {}}
        self.save()
        return plan

    def settle(self, iid, journal):
        """Publish ownership and operation outcome in the same durable state replacement."""
        rec = self.db["plans"][journal["pid"]]
        if journal["next"]:
            self.db["owners"][iid] = journal["next"]
        else:
            self.db["owners"].pop(iid, None)
        if not journal["undo"]:
            rec["history"][iid] = journal
        else:
            rec.setdefault("undone", []).append(iid)
        item = next(i for i in rec["view"]["items"] if i["installation_id"] == iid)
        item["result"] = {"status": "rolled_back" if journal["undo"] else
                          "removed" if journal["next"] is None else "configured"}
        self.db["probes"].pop(iid, None)
        del self.db["pending"][iid]
        self.save()

    def recover(self, iid, path):
        pending = self.db["pending"].get(iid)
        if not pending:
            return
        current = digest(read(path))
        if current == pending["new_hash"]:
            self.settle(iid, pending)
        elif current == pending["old_hash"]:
            del self.db["pending"][iid]
            self.save()
        else:
            # A later edit may be unrelated. Keep the journal until we can establish which
            # version of our own field survived. External content is never restored here.
            _, _, entry = parse(pending["adapter"], read(path))
            before = pending["previous"]
            after = pending["next"]
            if entry == (after and after["entry"]):
                self.settle(iid, pending)
            elif entry == (before and before["entry"]):
                del self.db["pending"][iid]
                self.save()
            else:
                raise conflict()

    def change(self, rec, item, undo):
        plan = rec["view"]
        iid = item["installation_id"]
        path = Path(item["config_path"])
        self.recover(iid, path)
        previous = self.db["owners"].get(iid)
        history = rec["history"].get(iid)
        if undo:
            if not history:
                return {"status": "unchanged"}
            if iid in rec.get("undone", []):
                return {"status": "rolled_back"}
            if previous != history["next"]:
                raise conflict()
            next_owner = history["previous"]
        elif history:
            if iid in rec.get("undone", []):
                raise Problem("already_rolled_back", "该项已撤销，请新建计划。")
            if previous != history["next"] or parse(item["adapter_id"], read(path))[2] != (previous and previous["entry"]):
                raise conflict()
            return {"status": "configured" if previous else "removed"}
        else:
            next_owner = None
        raw = read(path)
        _, group, entry = parse(item["adapter_id"], raw)
        if entry != (previous and previous["entry"]):
            raise conflict()
        if not undo:
            if digest(raw) != item["expected_hash"] or item["expected_owner"] != (previous and previous["changed_by"]):
                raise conflict()
            if item["action"] == "unchanged":
                return {"status": "unchanged"}
            if item["action"] != "remove":
                next_owner = dict(entry=self.entry(iid), changed_by=plan["plan_id"],
                                  created_file=previous["created_file"] if previous else raw is None,
                                  created_group=previous["created_group"] if previous else not group)
        created_group = (previous or next_owner)["created_group"]
        new = render(item["adapter_id"], raw, entry, next_owner and next_owner["entry"], created_group)
        if not next_owner and previous["created_file"] and new in (b"", b"{}\n"):
            new = None
        journal = dict(pid=plan["plan_id"], previous=previous, next=next_owner, old_hash=digest(raw),
                       new_hash=digest(new), undo=undo, adapter=item["adapter_id"])
        self.db["pending"][iid] = journal
        self.save()
        atomic(path, new, journal["old_hash"])
        self.settle(iid, journal)
        return item["result"]

    def operate(self, op, req):
        rows = {i["installation_id"]: i for i in inventory(self.homes, self.workspaces, self.device_id)}
        if op == "discover":
            return {"items": list(rows.values()), "discovered_at": now()}
        with self.lock():
            if op == "plan":
                for iid, row in rows.items():
                    if row["config_path"] and iid in self.db["pending"]:
                        try:
                            self.recover(iid, Path(row["config_path"]))
                        except (Problem, OSError):
                            pass  # preview returns an item-level conflict below
                return self.plan(rows, req)
            rec = self.db["plans"].get(req.get("plan_id"))
            if not rec:
                raise Problem("unknown_plan", "找不到本机计划，请重新预览。")
            plan = rec["view"]
            if op == "status":
                return plan
            if op == "cancel":
                plan["status"] = "cancelled"
                self.save()
                return plan
            if op == "confirm":
                eligible = [i["installation_id"] for i in plan["items"] if i["action"] in
                            ("add", "update", "remove", "unchanged")]
                ids = select(req.get("installation_ids"), eligible)
                if plan["status"] == "planned":
                    plan.update(selected=ids, status="confirmed")
                    self.save()
                elif ids != plan["selected"] or plan["status"] == "cancelled":
                    raise Problem("confirmation_changed", "选择已经改变，请重新预览。")
                return plan
            if not plan["selected"] or (plan["status"] == "cancelled" and op not in ("rollback", "reconcile")):
                raise Problem("needs_confirmation", "请先确认所选配置。")
            if op in ("begin-bind", "finish-bind"):
                ids = select(req.get("installation_ids"), plan["selected"])
                if len(ids) != 1 or rec["server"] != self.server or rec["credentials"] != self.credentials:
                    raise Problem("context_changed", "请选择当前计划中的单个已安装项目。")
                iid = ids[0]
                item = next(i for i in plan["items"] if i["installation_id"] == iid)
                if iid not in rows or plan["mode"] != "setup" or (item["result"] or {}).get("status") not in ("configured", "unchanged"):
                    raise Problem("not_configured", "请先完成选定项目的配置。")
                key = account(iid, self.server)
                bindings = self.db.setdefault("bindings", {})
                saved = bindings.get(key, {})
                if op == "begin-bind":
                    current = parse(item["adapter_id"], read(Path(item["config_path"])))[2]
                    if current != self.entry(iid) or current != self.db["owners"].get(iid, {}).get("entry"):
                        raise conflict()
                    seen = self.db["probes"].get(iid, {})
                    if seen.get("status") != "needs_authorization":
                        raise Problem("verify_first", "请先核对当前绑定状态。")
                    if saved.get("status") == "pending" and time.time() < saved["started"] + 120:
                        raise Problem("binding_in_progress", "正在绑定，请稍后核对状态。")
                    if req.get("explicit") is not True and (saved or seen["probe_source"] != "local_credential_binding"
                                                            or item["action"] == "unchanged"):
                        raise Problem("needs_reauthorization", "请先核对该安装，再确认重新授权。")
                    ticket = uuid.uuid4().hex
                    bindings[key] = dict(ticket=ticket, started=time.time(), status="pending", pid=plan["plan_id"])
                    self.save()
                    return {"ticket": ticket}
                if not saved or saved.get("ticket") != req.get("ticket") or saved["pid"] != plan["plan_id"]:
                    raise Problem("binding_changed", "绑定记录已改变，请重新核对。")
                saved["status"] = "saved" if req.get("stored") is True else "uncertain"
                item["binding"] = saved["status"]
                self.save()
                return {"status": saved["status"]}
            if (op == "uninstall" and plan["mode"] != "uninstall") or (op == "apply" and plan["mode"] != "setup"):
                raise Problem("wrong_mode", "操作与已确认的计划类型不符。")
            if op not in ("apply", "uninstall", "rollback", "verify", "reconcile"):
                raise Problem("invalid_request", "未知操作。")
            ids = select(req.get("installation_ids", plan["selected"]), plan["selected"])
            for item in plan["items"]:
                iid = item["installation_id"]
                if iid not in ids:
                    continue
                try:
                    if iid not in rows or rec["server"] != self.server or rec["credentials"] != self.credentials:
                        raise Problem("context_changed", "请使用生成计划时的本机目录与服务地址。")
                    if (rec["entrypoint"], rec["python"]) != (str(BRIDGE), sys.executable) and op == "apply":
                        raise conflict()
                    if op in ("reconcile", "verify"):
                        self.recover(iid, Path(item["config_path"]))
                        owner = self.db["owners"].get(iid)
                        _, _, current = parse(item["adapter_id"], read(Path(item["config_path"])))
                        if current != (owner and owner["entry"]):
                            raise conflict()
                        observation = {"status": "configured" if owner else "not_configured",
                                       "host_verified": False, "probe_source": "configuration",
                                       "last_probe": self.db["probes"].get(iid)}
                        if op == "verify" and owner:
                            if current != self.entry(iid):
                                raise conflict()
                            observation = stdio_probe(current)
                            observation.update(host_configuration=host_configuration(rows[iid], current),
                                               device=rows[iid]["device"], installation_id=iid,
                                               adapter_id=item["adapter_id"], adapter_version=item["adapter_version"],
                                               host_version=(rows[iid]["installation"] or {}).get("version"))
                            self.db["probes"][iid] = observation
                        item["observation"] = observation
                    else:
                        item["result"] = self.change(rec, item, op == "rollback")
                except (Problem, OSError) as exc:
                    item["observation" if op in ("verify", "reconcile") else "result"] = failure(exc)
                self.save()
            if op in ("apply", "uninstall", "rollback"):
                states = [(i["result"] or {}).get("status") for i in plan["items"] if i["installation_id"] in plan["selected"]]
                good = ("rolled_back", "unchanged") if op == "rollback" else ("configured", "removed", "unchanged")
                plan["status"] = ("rolled_back" if op == "rollback" else "applied") if all(s in good for s in states) else "partial"
                self.save()
            return plan
