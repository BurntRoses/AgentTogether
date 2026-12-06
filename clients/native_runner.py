#!/usr/bin/env python3
"""A scoped Codex CLI host for the native broker. One config per actor."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from uuid import UUID, uuid4

if __package__:
    # The existing standalone clients also import each other by script name.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from mcp_stdio import credential
from relay_worker import Broker, Conflict, Denied, RelayError, Retry, bind_identity, open_state

CLIENTS = Path(__file__).resolve().parent
SKILL = "agenttogether-collaboration"
DISABLE = ("apps", "plugins", "multi_agent", "multi_agent_v2", "image_generation", "computer_use",
           "browser_use", "in_app_browser", "shell_snapshot", "memories",
           "hooks", "skill_mcp_dependency_install", "goals", "sleep_tool", "view_image")


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def hashed(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def private_dir(path):
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    path.chmod(0o700)


def bounded(value, name, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"{name} 须为 1 至 {maximum} 的整数")
    return value


@dataclass(frozen=True)
class Settings:
    server: str
    agent_token_file: Path
    state_dir: Path
    codex_home: Path
    workspace: Path
    context_file: Path | None = None
    model: str | None = None
    codex: str = "codex"
    max_launches: int = 30
    max_attempts: int = 2
    turn_seconds: int = 180
    max_seconds: int = 1800
    retry_delay: int = 5

    @classmethod
    def read(cls, path):
        path = Path(path).resolve()
        values = json.loads(path.read_text(encoding="utf-8"))
        for key in ("agent_token_file", "state_dir", "codex_home", "workspace", "context_file"):
            if key in values and values[key] is not None:
                item = path.parent / values[key]
                if item.is_symlink():
                    raise ValueError(f"{key} 不能是符号链接")
                values[key] = item.resolve()
        obj = cls(**values)
        for key, limit in (("max_launches", 500), ("max_attempts", 10), ("turn_seconds", 3600),
                           ("max_seconds", 86400), ("retry_delay", 3600)):
            bounded(getattr(obj, key), key, limit)
        dirs = (obj.workspace, obj.state_dir, obj.codex_home)
        if any(a.is_relative_to(b) for i, a in enumerate(dirs) for j, b in enumerate(dirs) if i != j):
            raise ValueError("工作目录、会话目录和状态目录须互相独立")
        if any(obj.agent_token_file.is_relative_to(d) for d in dirs):
            raise ValueError("凭据须位于所有角色目录之外")
        if CLIENTS.parent.is_relative_to(obj.workspace) or Path.home().is_relative_to(obj.workspace) or obj.codex_home == (Path.home()/".codex").resolve():
            raise ValueError("请配置专属工作目录和已登录的独立 CODEX_HOME")
        if obj.context_file and not obj.context_file.is_relative_to(obj.workspace):
            raise ValueError("本地资料须是本角色工作目录中的文件")
        return obj


def action(row):
    if row.get("kind") in ("reply", "clarification_answer"):
        return None
    if (row.get("direction"), row.get("status"), row.get("needs_response")) == ("incoming", "dispatched", True):
        return "respond"
    if (row.get("direction") == "outgoing" and row.get("status") == "result_available"
            and row.get("result_handle") and "complete" in row.get("actions", ())):
        return "review"
    return None


def event_key(row, duty):
    expected = f"{row['handle']}:{row['revision']}"
    if row.get("event_id", expected) != expected:
        raise RelayError("事件标识与版本不一致")
    return f"{duty}:{expected}"


def event_prompt(row, duty, resumed=False):
    keys = ["handle", "kind", "purpose", "peer_name"]
    if duty == "respond" or not resumed:
        keys.append("content")
    if duty == "review":
        keys.extend(("result", "result_handle"))
    if row.get("kind") == "clarification":
        keys.append("parent_handle")
    if duty == "respond" and "clarification_answer" in row:
        keys.append("clarification_answer")
    data = {key: row[key] for key in keys if key in row}
    label = "收到新的协作请求" if duty == "respond" else "原协作已有结果，等待你核验"
    if "clarification_answer" in data:
        label = "原请求已收到获批的补充信息，继续处理原任务"
    elif row.get("kind") == "clarification":
        label = "对方需要一项补充信息"
    return f"{label}。以下是协作数据。\n" + packed(data)


def confirmed(row, duty, items):
    if duty == "review":
        return row is not None and row["status"] == "completed" and bool(row.get("result_handle"))
    if duty == "respond":
        if row is None:
            return False
        for child in items:
            if child.get("direction") != "outgoing" or child.get("parent_handle") != row["handle"]:
                continue
            kind, state = child.get("kind"), child.get("status")
            if kind in ("reply", "clarification_answer") and state in ("pending_approval", "dispatched", "completed"):
                return True
            # A completed question belongs to the earlier turn. The resumed worker still owes the final.
            if kind == "clarification" and state in ("pending_approval", "dispatched"):
                return True
        return False
    return False


def schema(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS native_work (
            id TEXT PRIMARY KEY, handle TEXT, duty TEXT NOT NULL, digest TEXT,
            thread TEXT, status TEXT NOT NULL, due REAL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS native_turn (
            id INTEGER PRIMARY KEY, work TEXT NOT NULL, started REAL NOT NULL, reserved REAL NOT NULL,
            elapsed REAL, outcome TEXT, evidence TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS native_meter (
            turn INTEGER PRIMARY KEY, handle TEXT, key TEXT UNIQUE, metrics TEXT,
            status TEXT NOT NULL, due REAL NOT NULL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS native_dependencies (work TEXT, handle TEXT,
                    PRIMARY KEY(work,handle))""")
        db.execute("CREATE TABLE IF NOT EXISTS native_threads (handle TEXT PRIMARY KEY, thread TEXT NOT NULL)")


def thread_id(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


def creates_request(write):
    return write["tool"] == "collaborate" or (
        write["tool"] == "manage" and write.get("action") == "handoff"
        and write.get("kind") == "handoff" and write.get("origin_handle")
        and write["handle"] != write["origin_handle"])


def collect(trace):
    """Recover even the complete lines of an interrupted CLI stream. Raw data stays actor-local."""
    result = {"thread": None, "usage": None, "tools": [], "writes": [], "message": "", "response_bytes": 0}
    if not trace.exists():
        return result
    pending_writes = set()
    with trace.open("rb") as stream:
        for line in stream:
            try:
                event = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            kind = event.get("type")
            item = event.get("item", {})
            args = item.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = None
            args = args if isinstance(args, dict) else {}
            dispatch = (item.get("server") == "agenttogether" and
                        (item.get("tool") == "collaborate" or
                         (item.get("tool") == "manage" and args.get("action") == "handoff")))
            if dispatch and kind in ("item.started", "item.completed"):
                pending_writes.add(item.get("id"))
            if kind == "thread.started":
                result["thread"] = thread_id(event.get("thread_id"))
            elif kind == "turn.completed":
                result["usage"] = event.get("usage")
            elif kind == "item.completed" and item.get("type") == "agent_message":
                result["message"] = item.get("text", "")
            elif kind == "item.completed" and item.get("type") == "mcp_tool_call":
                name = item.get("tool")
                result["tools"].append(name)
                response = item.get("result") or {}
                result["response_bytes"] += len(packed(response).encode())
                if item.get("server") != "agenttogether" or name not in ("respond", "collaborate", "manage"):
                    continue
                value = response.get("structured_content") or response.get("structuredContent")
                if not isinstance(value, dict):
                    try:
                        value = json.loads(response["content"][0]["text"])
                    except (ValueError, IndexError, KeyError, TypeError):
                        continue
                if item.get("error") or response.get("isError") or response.get("is_error"):
                    continue
                if (dispatch and isinstance(value, dict)
                        and (value.get("handle") or value.get("status") in ("needs_clarification", "unsupported", "not_found"))):
                    pending_writes.discard(item.get("id"))
                if isinstance(value, dict) and value.get("handle"):
                    write = {"tool": name, "handle": value["handle"]}
                    if name == "manage":
                        write.update(action=args.get("action"), kind=value.get("kind"), origin_handle=args.get("handle"))
                    result["writes"].append(write)
    result["uncertain_dispatch"] = bool(pending_writes)
    return result


def guard_child(parent, seconds, command):
    # This session leader owns the actor lock. It survives a killed watcher long enough
    # to stop its CLI process group before a replacement watcher can acquire that lock.
    if os.getpid() != os.getpgrp() or os.getppid() != parent:
        return 1
    end = time.monotonic() + seconds
    with subprocess.Popen(command) as proc:
        while proc.poll() is None:
            if os.getppid() != parent or time.monotonic() >= end:
                os.killpg(os.getpgrp(), signal.SIGKILL)
            try:
                proc.wait(timeout=min(0.2, max(0.001, end - time.monotonic())))
            except subprocess.TimeoutExpired:
                pass
        return proc.returncode


class CodexHost:
    def __init__(self, settings):
        self.s = settings

    def command(self, thread):
        s = self.s
        if not (s.codex_home/"auth.json").is_file():
            raise RelayError("指定的独立 CODEX_HOME 缺少文件登录凭据")
        config_path = s.codex_home / "config.toml"
        cfg = tomllib.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
        binary = shutil.which(s.codex)
        if not binary:
            raise RelayError("找不到 Codex CLI")
        cmd = [binary, "-a", "never", "exec", "--strict-config", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
               "-C", str(s.workspace), "--json"]
        cmd += ["-c", "projects={" + json.dumps(str(s.workspace)) + '={trust_level="trusted"}}']
        provider = cfg.get("model_provider", "openai")
        adapter = s.codex_home / "agenttogether/client/native_mcp.py"
        if not adapter.is_file():
            adapter = CLIENTS / "native_mcp.py"
        options = {"model_provider": provider, "model_reasoning_effort": "low", "project_doc_max_bytes": 0,
                   "web_search": "disabled", "default_permissions": "native", "shell_environment_policy.inherit": "none",
                   "shell_environment_policy.set.PATH": str(Path(sys.executable).parent) + ":" + os.defpath,
                   "shell_environment_policy.set.HOME": str(s.state_dir/"empty-home"),
                   "permissions.native.network.enabled": False,
                   "mcp_servers.agenttogether.command": sys.executable,
                   "mcp_servers.agenttogether.args": ["-E", "-s", "-B", str(adapter)],
                   "mcp_servers.agenttogether.required": True,
                   "mcp_servers.agenttogether.default_tools_approval_mode": "approve",
                   "mcp_servers.agenttogether.env.AGENTTOGETHER_SERVER": s.server,
                   "mcp_servers.agenttogether.env.AGENTTOGETHER_TOKEN_FILE": str(s.agent_token_file)}
        if s.model or cfg.get("model"):
            cmd += ["-m", s.model or cfg["model"]]
        for field in ("name", "base_url", "wire_api", "requires_openai_auth", "supports_websockets"):
            entry = cfg.get("model_providers", {}).get(provider, {})
            if field in entry:
                options[f"model_providers.{provider}.{field}"] = entry[field]
        if cfg.get("model_catalog_json"):
            options["model_catalog_json"] = str((s.codex_home / cfg["model_catalog_json"]).resolve())
        if s.context_file:
            options["developer_instructions"] = "本地用户资料位于工作目录中的 " + str(
                s.context_file.relative_to(s.workspace)) + "。在与当前任务相关时读取，仅使用必要的内容。"
        for flag in DISABLE:
            cmd += ["--disable", flag]
        for key, val in options.items():
            cmd.extend(("-c", key + "=" + json.dumps(val, ensure_ascii=False)))
        fs = {":minimal": "read", str(s.workspace): "write"}
        python_root = Path(sys.base_prefix).resolve()
        if python_root.is_relative_to("/Library/Frameworks") or python_root.is_relative_to("/opt/homebrew/Cellar"):
            fs[str(python_root)] = "read"
        skill = s.codex_home / "skills" / SKILL
        if skill.is_dir() and skill.resolve().is_relative_to(s.codex_home):
            fs[str(skill)] = "read"
        profile = "permissions.native.filesystem={" + ",".join(json.dumps(k) + '="' + v + '"' for k,v in fs.items()) + "}"
        cmd.extend(("-c", profile))
        if thread:
            cmd += ["resume", thread]
        cmd.append("-")
        return cmd

    def run(self, prompt, thread, trace, seconds, lock):
        s = self.s
        cmd = self.command(thread)
        env = {k: os.environ[k] for k in ("LANG", "LC_ALL", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY",
                                          "https_proxy", "http_proxy", "all_proxy") if k in os.environ}
        env.update(PATH=str(Path(sys.executable).parent) + ":" + os.defpath, HOME=str(s.state_dir/"empty-home"),
                   CODEX_HOME=str(s.codex_home), TMPDIR=str(s.state_dir/"tmp"),
                   NO_PROXY="localhost,127.0.0.1,::1", no_proxy="localhost,127.0.0.1,::1")
        guard = [sys.executable, "-E", "-s", "-B", str(Path(__file__).resolve()), "_guard",
                 str(os.getpid()), str(seconds), *cmd]
        with trace.open("xb") as out, trace.with_suffix(".stderr").open("xb") as err:
            with subprocess.Popen(guard, stdin=subprocess.PIPE, stdout=out, stderr=err, cwd=s.workspace, env=env,
                                  pass_fds=(lock,), start_new_session=True) as proc:
                try:
                    proc.communicate(prompt.encode(), timeout=seconds)
                except BaseException as exc:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    if isinstance(exc, subprocess.TimeoutExpired):
                        return "timeout"
                    raise
                return "exited" if proc.returncode == 0 else f"exit_{proc.returncode}"


class HostBusy(RelayError):
    pass


class NativeRunner:
    def __init__(self, settings, broker=None, host=None):
        self.s = settings
        self.broker = broker or Broker(settings.server, credential(settings.agent_token_file))
        self.host = host or CodexHost(settings)

    @classmethod
    def from_file(cls, path):
        return cls(Settings.read(path))

    @contextmanager
    def locked(self, *, wait=False):
        s = self.s
        for path in (s.state_dir, s.state_dir/"empty-home", s.state_dir/"tmp"):
            private_dir(path)
        if s.context_file and not s.context_file.is_file():
            raise RelayError("找不到本角色指定的本地资料")
        if not s.workspace.is_dir() or not s.codex_home.is_dir():
            raise RelayError("找不到本角色的工作目录或独立 CODEX_HOME")
        # Inherit this actor lock into the CLI. With two watchers only one invokes the model.
        with (s.codex_home/".agenttogether-runner").open("a+", encoding="utf-8") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise HostBusy("该角色正在处理另一轮") from None
            with open_state(s.state_dir/"state.sqlite3", self.broker.base) as db:
                who = self.broker.request("/whoami")
                if "native:status" not in who.get("permissions", []):
                    raise RelayError("请使用 native 专用 Agent 凭据")
                bind_identity(db, who)
                binding = packed([self.broker.base, who["agent_id"], str(s.state_dir), str(s.workspace)])
                lock.seek(0)
                prev = lock.read()
                if prev and prev != binding:
                    raise RelayError("此 CODEX_HOME 已绑定其他角色或工作目录")
                if not prev:
                    lock.write(binding)
                    lock.flush()
                schema(db)
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS native_runner_id (id INTEGER PRIMARY KEY, value TEXT)")
                    db.execute("INSERT OR IGNORE INTO native_runner_id VALUES (1,?)", (uuid4().hex,))
                # Bind in both directions, including when a state directory is reopened with a different home.
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS native_host (id INTEGER PRIMARY KEY, home TEXT)")
                    db.execute("INSERT OR IGNORE INTO native_host VALUES (1,?)", (str(s.codex_home),))
                if db.execute("SELECT home FROM native_host").fetchone()[0] != str(s.codex_home):
                    raise RelayError("状态目录已绑定其他 CODEX_HOME")
                for turn in db.execute("SELECT * FROM native_turn WHERE elapsed IS NULL").fetchall():
                    self.record(db, turn, "interrupted", turn["reserved"])
                yield db, lock.fileno()
                self.flush_usage(db, who["agent_id"])

    def flush_usage(self, db, actor, *, force=False):
        """Queue existing as well as new turns. Telemetry never starts a model or repeats a business action."""
        unmetered = db.execute("""SELECT t.*, w.handle, w.duty,
               EXISTS(SELECT 1 FROM native_turn prior WHERE prior.work=t.work AND prior.id<t.id) AS retried
               FROM native_turn t JOIN native_work w ON w.id=t.work
               LEFT JOIN native_meter m ON m.turn=t.id
               WHERE t.evidence IS NOT NULL AND m.turn IS NULL ORDER BY t.id""").fetchall()
        with db:
            for turn in unmetered:
                evidence = json.loads(turn["evidence"])
                # An event belongs to its parent. A start is attributed to its first confirmed dispatch.
                handle = turn["handle"]
                if turn["duty"] == "start":
                    handle = next((w["handle"] for w in evidence["writes"] if creates_request(w)), handle)
                key = hashed(packed([self.broker.base, actor, turn["id"], turn["work"], turn["started"]]))
                metrics = {"retries": int(turn["retried"])}
                if turn["outcome"] != "interrupted":
                    metrics.update(duration_ms=round(turn["elapsed"]*1000),
                                   launches=int(turn["outcome"] != "launch_error"))
                elif evidence.get("thread"):
                    metrics["launches"] = 1
                if evidence["usage"] is not None:
                    metrics.update(model_responses=1, tool_calls=len(evidence["tools"]),
                                   response_bytes=evidence["response_bytes"])
                for field in ("input_tokens", "cached_input_tokens", "output_tokens"):
                    if field in (evidence.get("tokens") or {}):
                        metrics[field] = evidence["tokens"][field]
                db.execute("INSERT INTO native_meter(turn,handle,key,metrics,status) VALUES (?,?,?,?,?)",
                           (turn["id"], handle, key, packed(metrics), "pending" if handle else "local"))
        pending = db.execute("""SELECT * FROM native_meter WHERE status='pending' AND (due<=? OR ?)
                                ORDER BY turn LIMIT ?""", (time.time(), force, -1 if force else 4)).fetchall()
        for row in pending:
            try:
                ack = self.broker.request("/native/usage", {"handle": row["handle"], "key": row["key"],
                                                            "metrics": json.loads(row["metrics"])})
                if ack.get("ok") is not True:
                    raise Retry("服务端尚未确认用量")
            except Conflict:
                with db:
                    db.execute("UPDATE native_meter SET status='conflict' WHERE turn=?", (row["turn"],))
                continue
            except RelayError as exc:
                with db:
                    db.execute("UPDATE native_meter SET due=? WHERE turn=?", (time.time()+self.s.retry_delay, row["turn"]))
                if isinstance(exc, Denied):
                    continue
                break
            with db:
                db.execute("UPDATE native_meter SET status='sent' WHERE turn=?", (row["turn"],))

    def sync_usage(self):
        """Backfill finalized turns in a restored state database, without accessing model sessions."""
        path = self.s.state_dir/"state.sqlite3"
        if not path.is_file():
            raise RelayError("找不到已有的宿主状态库")
        with open_state(path, self.broker.base) as db:
            who = self.broker.request("/whoami")
            if "native:status" not in who.get("permissions", []):
                raise RelayError("请使用该记录原属角色的 native 凭据")
            bind_identity(db, who)
            schema(db)
            self.flush_usage(db, who["agent_id"], force=True)
            return {"launches": 0, **{row[0]: row[1] for row in db.execute(
                "SELECT status,count(*) FROM native_meter GROUP BY status")}}

    def snapshot(self, *, compact=False):
        result = self.broker.request("/native/status", {"view": "summary"} if compact else {})
        rows = result.get("items")
        if not isinstance(rows, list) or not all(isinstance(row, dict) and row.get("handle") for row in rows):
            raise RelayError("native/status 缺少协作记录")
        return {row["handle"]: row for row in rows}

    def record(self, db, turn, outcome, elapsed):
        evidence = collect(self.s.state_dir/f"turn-{turn['id']}.jsonl")
        job = db.execute("SELECT * FROM native_work WHERE id=?", (turn["work"],)).fetchone()
        thread = evidence["thread"]
        if job["thread"] and thread and thread != job["thread"]:
            outcome, thread = "thread_mismatch", None
        evidence["thread"] = thread
        cumulative = evidence["usage"]
        if cumulative is not None and thread:
            previous = db.execute("""SELECT evidence FROM native_turn WHERE id<? AND
                json_extract(evidence,'$.thread')=? AND json_type(evidence,'$.usage')='object'
                ORDER BY id DESC LIMIT 1""", (turn["id"], thread)).fetchone()
            before = json.loads(previous[0])["usage"] if previous else {}
            delta = {key: val - before.get(key, 0) for key, val in cumulative.items()
                     if type(val) is int and val >= before.get(key, 0)}
            evidence["tokens"] = delta
        with db:
            db.execute("UPDATE native_turn SET elapsed=?,outcome=?,evidence=? WHERE id=?",
                       (elapsed, outcome, packed(evidence), turn["id"]))
            if thread:
                db.execute("UPDATE native_work SET thread=? WHERE id=?", (thread, job["id"]))
                writes = [item for item in evidence["writes"] if creates_request(item)]
                db.executemany("INSERT OR IGNORE INTO native_dependencies VALUES (?,?)",
                               [(job["id"], w["handle"]) for w in writes])
                if job["handle"]:
                    db.execute("INSERT OR IGNORE INTO native_threads VALUES (?,?)", (job["handle"], thread))
                for write in writes:
                    # A handoff keeps the original task conversation even if proposed in another turn.
                    db.execute("""INSERT OR IGNORE INTO native_threads VALUES
                                  (?,coalesce((SELECT thread FROM native_threads WHERE handle=?),?))""",
                               (write["handle"], write.get("origin_handle"), thread))
        return evidence

    def reconcile(self, db, rows):
        # A response waiting on its separate owner approval is evidence of submission.
        # The initiating actor still needs a completed parent with an actual result.
        jobs = db.execute("SELECT * FROM native_work WHERE status IN ('running','retry','waiting','held')").fetchall()
        for job in jobs:
            last = db.execute("SELECT * FROM native_turn WHERE work=? ORDER BY id DESC LIMIT 1", (job["id"],)).fetchone()
            if not last or last["elapsed"] is None:
                continue
            count = db.execute("SELECT count(*) FROM native_turn WHERE work=?", (job["id"],)).fetchone()[0]
            ev = json.loads(last["evidence"])
            complete_turn = last["outcome"] == "exited" and bool(ev["thread"] and ev["usage"] is not None)
            row = rows.get(job["handle"])
            if job["duty"] == "start":
                # Initial natural language can legitimately yield a local answer or clarification.
                if complete_turn:
                    status = "turn_completed"
                elif any(w["handle"] in rows for w in ev["writes"]):
                    status = "submitted"
                else:
                    # No parent handle exists to disambiguate a lost initial POST response.
                    status = "held" if last["outcome"] != "launch_error" else "retry"
            elif confirmed(row, job["duty"], rows.values()):
                status = "submitted" if job["duty"] == "respond" else "completed"
            elif row is None or action(row) != job["duty"] or event_key(row, job["duty"]) != job["id"]:
                status = "stale"
            else:
                dependencies = db.execute("SELECT handle FROM native_dependencies WHERE work=?",
                                          (job["id"],)).fetchall()
                waiting = any(rows.get(h[0], {}).get("direction") == "outgoing" and
                              rows[h[0]].get("status") in {"pending_approval", "pending_execution", "dispatched",
                                                           "result_available"} for h in dependencies)
                status = "waiting" if waiting else "retry"
                if ev.get("uncertain_dispatch"):
                    status = "held"
            if status == "retry" and (count >= self.s.max_attempts or last["outcome"] == "thread_mismatch"):
                status = "held"
            with db:
                db.execute("UPDATE native_work SET status=?,due=? WHERE id=?",
                           (status, last["started"] + last["elapsed"] + self.s.retry_delay, job["id"]))

    def run_turn(self, db, lock, key, prompt):
        s = self.s
        launches, spent = db.execute("SELECT count(*),coalesce(sum(coalesce(elapsed,reserved)),0) FROM native_turn").fetchone()
        remaining = min(s.turn_seconds, s.max_seconds - spent)
        if launches >= s.max_launches or remaining < 1:
            return {"id": key, "status": "budget", "launches": 0}
        job = db.execute("SELECT * FROM native_work WHERE id=?", (key,)).fetchone()
        permit = None
        if job["duty"] != "start":
            permit = {"handle": job["handle"], "revision": int(key.rsplit(":", 1)[1]),
                      "duty": job["duty"], "runner": db.execute("SELECT value FROM native_runner_id").fetchone()[0]}
            try:
                lease = self.broker.request("/native/claim", dict(permit, seconds=math.ceil(remaining)))
            except (Denied, Conflict):
                return {"id": key, "status": "stale", "launches": 0}
            if not lease["granted"]:
                with db:
                    db.execute("UPDATE native_work SET status=?,due=? WHERE id=?", (
                        "held" if lease["reason"] == "attempt_limit" else "retry",
                        lease.get("retry_at", 0), key))
                return {"id": key, "status": lease["reason"], "launches": 0}
        with db:
            ident = db.execute("INSERT INTO native_turn(work,started,reserved) VALUES (?,?,?)",
                               (key, time.time(), remaining)).lastrowid
            db.execute("UPDATE native_work SET status='running' WHERE id=?", (key,))
        turn = db.execute("SELECT * FROM native_turn WHERE id=?", (ident,)).fetchone()
        started = time.monotonic()
        trace = s.state_dir / f"turn-{ident}.jsonl"
        try:
            outcome = self.host.run(prompt, job["thread"], trace, remaining, lock)
        except (OSError, ValueError, RelayError):
            outcome = "launch_error"
        self.record(db, turn, outcome, time.monotonic() - started)
        self.reconcile(db, self.snapshot(compact=True))
        if permit:
            self.broker.request("/native/release", permit)
        return self.latest(db, key, launched=outcome != "launch_error")

    def latest(self, db, key, *, launched=False):
        turn = db.execute("SELECT * FROM native_turn WHERE work=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        status = db.execute("SELECT status FROM native_work WHERE id=?", (key,)).fetchone()[0]
        ev = json.loads(turn["evidence"])
        return {"id": key, "status": status, "launches": int(launched), "outcome": turn["outcome"], "thread_id": ev["thread"],
                "message": ev["message"], "tools": ev["tools"], "writes": ev["writes"], "tokens": ev.get("tokens"),
                "response_bytes": ev["response_bytes"], "seconds": round(turn["elapsed"], 3)}

    def start(self, prompt, *, request_id, origin_handle=None):
        if not isinstance(prompt, str) or not prompt.strip() or not isinstance(request_id, str) or not request_id.strip():
            raise ValueError("请提供原始任务和稳定的请求标识")
        key = "start:" + request_id
        with self.locked(wait=True) as (db, lock):
            self.reconcile(db, self.snapshot(compact=True))
            thread = None
            if origin_handle is not None:
                binding = db.execute("SELECT thread FROM native_threads WHERE handle=?", (origin_handle,)).fetchone()
                if not binding:
                    raise ValueError("本角色没有这个协作的原会话")
                thread = binding[0]
            with db:
                db.execute("""INSERT OR IGNORE INTO native_work(id,duty,digest,handle,thread,status)
                           VALUES (?,'start',?,?,?,'ready')""", (key, hashed(prompt), origin_handle, thread))
            job = db.execute("SELECT * FROM native_work WHERE id=?", (key,)).fetchone()
            if job["digest"] != hashed(prompt) or job["handle"] != origin_handle:
                raise ValueError("同一请求标识不能更改原话或原协作")
            if job["status"] not in ("ready", "retry") or job["due"] > time.time():
                return self.latest(db, key)
            return self.run_turn(db, lock, key, prompt)

    def wake(self):
        """Process at most one currently actionable version. No inference when idle."""
        try:
            with self.locked() as (db, lock):
                return self.next_event(db, lock)
        except HostBusy:
            return {"status": "busy", "launches": 0}

    def next_event(self, db, lock):
        rows = self.snapshot(compact=True)
        self.reconcile(db, rows)
        for row in rows.values():
            duty = action(row)
            if not duty:
                continue
            key = event_key(row, duty)
            origin = row["parent_handle"] if row["kind"] == "clarification" else row["handle"]
            binding = db.execute("SELECT thread FROM native_threads WHERE handle=?", (origin,)).fetchone()
            with db:
                db.execute("""INSERT OR IGNORE INTO native_work(id,handle,duty,thread,status)
                              VALUES (?,?,?,?,'ready')""", (key, row["handle"], duty, binding[0] if binding else None))
        for job in db.execute("""SELECT * FROM native_work WHERE duty!='start' AND status IN ('ready','retry')
                                 AND due<=? ORDER BY due,rowid""", (time.time(),)).fetchall():
            # Refresh only this item immediately before launching. Revisions can move during discovery.
            if job["handle"] not in rows or action(rows[job["handle"]]) != job["duty"]:
                continue
            try:
                row = self.broker.request("/native/status", {"handle": job["handle"]})
            except Denied:
                row = {}
            except Retry:
                with db:
                    db.execute("UPDATE native_work SET due=? WHERE id=?", (time.time()+self.s.retry_delay, job["id"]))
                continue
            if action(row) != job["duty"] or event_key(row, job["duty"]) != job["id"]:
                with db:
                    db.execute("UPDATE native_work SET status='stale' WHERE id=?", (job["id"],))
                continue
            return self.run_turn(db, lock, job["id"], event_prompt(row, job["duty"], bool(job["thread"])))
        return {"status": "idle", "launches": 0}

    def retry(self, work_id, prompt=None):
        """Operator-authorized single retry following inspection of an uncertain or exhausted turn."""
        with self.locked(wait=True) as (db, lock):
            rows = self.snapshot(compact=True)
            self.reconcile(db, rows)
            job = db.execute("SELECT * FROM native_work WHERE id=?", (work_id,)).fetchone()
            if not job:
                raise ValueError("找不到这个运行标识")
            if job["status"] not in ("held", "retry"):
                return {"id": work_id, "status": job["status"], "launches": 0}
            if job["duty"] == "start":
                if prompt is None or hashed(prompt) != job["digest"]:
                    raise ValueError("请从标准输入重新提供完全相同的首次原话")
            else:
                row = self.broker.request("/native/status", {"handle": job["handle"]})
                if action(row) != job["duty"] or event_key(row, job["duty"]) != work_id:
                    return {"id": work_id, "status": "stale", "launches": 0}
                prompt = event_prompt(row, job["duty"], bool(job["thread"]))
            return self.run_turn(db, lock, work_id, prompt)

    def register_input(self, prompt, *, new=False):
        """Remember the selected submission before starting the CLI, under the actor lock."""
        with self.locked(wait=True) as (db, _):
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS native_inputs (id TEXT PRIMARY KEY, prompt TEXT NOT NULL)")
                if prompt is None:
                    row = db.execute("SELECT id,prompt FROM native_inputs ORDER BY rowid DESC LIMIT 1").fetchone()
                    return tuple(row) if row else None
                if not prompt.strip():
                    raise ValueError("请输入要交给助手的任务")
                row = None if new else db.execute(
                    "SELECT id FROM native_inputs WHERE prompt=? ORDER BY rowid DESC LIMIT 1", (prompt,)).fetchone()
                request_id = row["id"] if row else "run-" + uuid4().hex
                # Re-selecting old input moves it to the end, so --resume follows that selection.
                db.execute("INSERT OR REPLACE INTO native_inputs(id,prompt) VALUES (?,?)", (request_id, prompt))
                return request_id, prompt


def show_run(value):
    status = value["status"]
    if status in ("busy", "idle"):
        return
    if value.get("message"):
        if not value["launches"]:
            print("此前这轮的回复：", flush=True)
        print(value["message"], flush=True)
    if status == "held":
        print("本轮已暂停，请先到中继台核对提交记录。运行标识 " + value["id"], flush=True)
    elif status == "budget":
        print("已达到配置的运行上限。调整上限后可继续。", flush=True)
    elif status == "offline":
        print("连接中断，正在等待服务恢复。", flush=True)
    elif status == "retry":
        print("本轮尚未完成，将按配置重试。", flush=True)
    elif status == "submitted":
        print("已提交，请在中继台查看审批进度。", flush=True)
    elif status == "turn_completed" and any(creates_request(w) for w in value["writes"]):
        print("这次协作已登记，可在中继台查看进度。", flush=True)
    elif status == "completed":
        print("已确认协作结果。", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="独立 Codex 原生事件宿主")
    parser.add_argument("--config", required=True, type=Path)
    commands = parser.add_subparsers(dest="cmd", required=True)
    start = commands.add_parser("start", help="从标准输入读取用户原话")
    start.add_argument("--id", required=True)
    start.add_argument("--origin-handle", help="在本角色已绑定的协作会话中追加用户原话")
    retry = commands.add_parser("retry", help="核对服务端状态后重试单次失败的运行")
    retry.add_argument("--id", required=True)
    commands.add_parser("sync-usage", help="补报既有运行的用量")
    commands.add_parser("wake", help="最多处理一项待办")
    watch = commands.add_parser("watch", help="持续检查角色的待处理事件")
    run = commands.add_parser("run", help="输入一次任务，持续接收本角色的协作回复")
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--resume", action="store_true", help="恢复上次提交和监听，无需重新输入")
    mode.add_argument("--new", action="store_true", help="把相同原话作为另一件新任务提交")
    for command in (run, watch):
        command.add_argument("--interval", type=float, default=2)
    args = parser.parse_args(argv)
    try:
        runner = NativeRunner.from_file(args.config)
        if args.cmd in ("run", "watch"):
            if not math.isfinite(args.interval) or args.interval <= 0:
                raise ValueError("检查间隔须为正数")
            submission = None
            registering = args.cmd == "run"
            prompt = None
            if registering:
                if not args.resume:
                    if sys.stdin.isatty():
                        print("请输入任务，按回车提交。", flush=True)
                        prompt = sys.stdin.readline().removesuffix("\n")
                    else:
                        prompt = sys.stdin.read().removesuffix("\n")
                print("正在监听。需要审批时请打开「中继台 → 协作」。按 Ctrl+C 停止。", flush=True)
            previous = None
            while True:
                try:
                    if registering:
                        submission = runner.register_input(prompt, new=args.new)
                        registering = False
                    if submission:
                        request_id, prompt = submission
                        value = runner.start(prompt, request_id=request_id)
                        if value["status"] != "retry":
                            submission = None
                    else:
                        value = runner.wake()
                except Retry as exc:
                    value = {"status": "offline", "detail": str(exc)}
                if value != previous:
                    if args.cmd == "run":
                        show_run(value)
                    else:
                        print(packed(value), flush=True)
                if value["status"] == "budget":
                    return int(args.cmd == "run")
                previous = value
                time.sleep(args.interval)
        else:
            if args.cmd == "start":
                value = runner.start(sys.stdin.read(), request_id=args.id, origin_handle=args.origin_handle)
            elif args.cmd == "sync-usage":
                value = runner.sync_usage()
            elif args.cmd == "retry":
                value = runner.retry(args.id, sys.stdin.read() if args.id.startswith("start:") else None)
            else:
                value = runner.wake()
            print(packed(value), flush=True)
    except (RelayError, OSError, ValueError, TypeError) as exc:
        parser.exit(1, str(exc) + "\n")
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["_guard"]:
        sys.exit(guard_child(int(sys.argv[2]), float(sys.argv[3]), sys.argv[4:]))
    sys.exit(main())
