"""Optional Codex plugin hooks. Only the originating thread can consume a result notice."""
import hashlib
import hmac
import json
import os
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
import re
import sqlite3
import sys
import time
from contextlib import closing
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

# The manifest runs Python in isolated mode. Import only from the installed bundle.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent import NoRedirect, server_address
from mcp_stdio import UUID, credential
from plugin_platform import check_private_dir, check_private_file, ensure_private_dir, ensure_private_file, hook_command

PLUGIN_ID = "agenttogether-collaboration@agenttogether-private"
PROOF = "agenttogether/turnBinding"
READ_PROOF = "agenttogether/resultRead"
SERVICE = "agenttogether-panel"
TOOL = "mcp__agenttogether_panel__collaborate"
READ_TOOL = "mcp__agenttogether_panel__status"
PROBE_PATH = "/api/native/result-probe"
PROBE_FIELDS = {"handle", "digest", "status", "revision", "direction", "result_available", "result_handle"}
MAX_OFFERS = 3
MAX_FAILURES = 3
LEASE_SECONDS = 4
NOTICE = "本对话发起的同频协作已有获准查看的回复。可用原协作编号查看。"
PENDING_NOTICE = "本对话有协作提醒已转为待恢复。可在这里说“查看待恢复提醒”，再选择要恢复的一项。"
LIST_PENDING = "turn_return_pending"
RESUME = "turn_return_resume"
KINDS = ("ask", "delegate", "review")
ACTIVE = ("pending_approval", "pending_execution", "dispatched")
RETIRED = ("completed", "cancelled", "denied", "expired", "revoked", "result_unavailable")
CAP = 2 * 1024 * 1024
TABLE = """CREATE TABLE IF NOT EXISTS watch (
    scope TEXT NOT NULL, handle TEXT NOT NULL, session TEXT NOT NULL, digest TEXT NOT NULL,
    expires REAL NOT NULL, bound_turn TEXT NOT NULL, checked_turn TEXT NOT NULL DEFAULT '',
    checked REAL NOT NULL DEFAULT 0, retired INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (scope,handle))"""


def hook_manifest(python_executable):
    """Return JSON-ready hooks/hooks.json. Call only for the opt-in bundle."""
    handler = {"type": "command", "command": hook_command(python_executable), "timeout": 4}
    return {"hooks": {"PostToolUse": [{"matcher": "^(" + TOOL + "|" + READ_TOOL + ")$", "hooks": [handler]}],
                      "UserPromptSubmit": [{"hooks": [handler.copy()]}]}}


def uuid(value):
    return isinstance(value, str) and UUID.fullmatch(value) is not None


def root_item(row):
    return (isinstance(row, dict) and uuid(row.get("handle"))
            and row.get("kind") in KINDS and row.get("direction") == "outgoing"
            and "parent_handle" in row and row["parent_handle"] is None
            and isinstance(row.get("digest"), str) and re.fullmatch(r"[0-9a-f]{64}", row["digest"])
            and type(row.get("revision")) is int and row["revision"] > 0)


def signature(token, origin, session, turn, call, row, purpose=PROOF):
    fields = [purpose, origin, session, turn, call, row["handle"], row["digest"], row["kind"],
              row["status"], row["revision"], row["expires_at"]]
    if purpose == READ_PROOF:
        fields.extend([row["result_handle"], row["result"]])
    message = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(token.encode(), message, "sha256").hexdigest()


def proof_purpose(tool, args, response):
    row = response.get("structuredContent")
    if response.get("isError") is not False or not root_item(row) or not isinstance(args, dict):
        return
    if tool == TOOL and args.get("kind") == row["kind"] and row["status"] in ACTIVE:
        return PROOF
    if (tool == READ_TOOL and args == {"handle": row["handle"]}
            and row["status"] in ("result_available", "completed") and uuid(row.get("result_handle"))
            and row["result_handle"] != row["handle"] and row.get("result") is not None):
        # Only the model-facing exact detail carries the approved result as tool content.
        for block in response.get("content", []):
            if block.get("type") == "text" and json.loads(block["text"]) == row:
                return READ_PROOF


def host_call(params):
    meta = params.get("_meta")
    host = meta.get("x-codex-turn-metadata") if isinstance(meta, dict) else None
    if not isinstance(host, dict) or meta.get("plugin_id") != PLUGIN_ID:
        return
    session, turn, call = host.get("thread_id"), host.get("turn_id"), meta.get("callId")
    if (uuid(session) and uuid(turn) and session == host.get("session_id") == meta.get("threadId")
            == meta.get("sessionId") and isinstance(call, str) and 0 < len(call) <= 256
            and all(data.get(key) is None for data in (host, meta) for key in ("agent_id", "agent_type"))):
        return session, turn, call


def mcp_data(bundle):
    # Codex provides PLUGIN_DATA to hooks. A stdio server instead runs from the installed cache.
    plugin, market = PLUGIN_ID.split("@")
    if (bundle.parent.name, bundle.parents[1].name, bundle.parents[2].name,
            bundle.parents[3].name) != (plugin, market, "cache", "plugins"):
        raise ValueError
    return bundle.parents[3] / "data" / (plugin + "-" + market)


def serve_mcp():
    import native_mcp
    from mcp_stdio import tool_error

    definitions = [
        {"name": LIST_PENDING, "description": "查看本对话待恢复的本地协作提醒。",
         "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
         "annotations": {"readOnlyHint": True}},
        {"name": RESUME, "description": "用户选择一项待恢复提醒后，原样传回该项的编号和恢复票据。"
         "重新核对权限并恢复原对话提醒。",
         "inputSchema": {"type": "object", "properties": {"handle": {"type": "string", "format": "uuid"},
                         "ticket": {"type": "string", "pattern": "^[0-9a-f]{64}$"}},
                         "required": ["handle", "ticket"], "additionalProperties": False},
         "annotations": {"readOnlyHint": False}},
    ]

    class OriginSession(native_mcp.NativeSession):
        def handle(self, message):
            reply = super().handle(message)
            if not reply or not isinstance(message, dict):
                return reply
            if message.get("method") == "tools/list" and "result" in reply:
                reply["result"]["tools"].extend({**tool, "_meta": {"ui": {"visibility": ["model"]}}}
                                                for tool in definitions)
            if message.get("method") != "tools/call":
                return reply
            params = message.get("params", {})
            if not isinstance(params, dict):
                return reply
            name = params.get("name")
            context = host_call(params)
            # The native dispatcher has validated the envelope and lifecycle. These two
            # local tools intentionally have no Broker operation in its registry.
            if self.phase == "ready" and name in (LIST_PENDING, RESUME) and reply.get("error", {}).get("code") == -32602:
                try:
                    if context is None:
                        raise ValueError
                    bundle = Path(__file__).resolve().parents[1]
                    value = recovery(name, params.get("arguments", {}), context[0], mcp_data(bundle),
                                     bundle / ".mcp.json", self.broker.origin, self.broker.token)
                    result = {"isError": False, "structuredContent": value,
                              "content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
                except (ValueError, OSError, KeyError, TypeError, IndexError, sqlite3.Error):
                    result = tool_error("当前对话无法使用这项提醒，请在原对话重新查看待恢复提醒。")
                return {"jsonrpc": "2.0", "id": reply["id"], "result": result}
            result = reply.get("result", {})
            tool = {"collaborate": TOOL, "status": READ_TOOL}.get(name) if isinstance(name, str) else None
            if tool is None or not (purpose := proof_purpose(tool, params.get("arguments"), result)):
                return reply
            row = result.get("structuredContent")
            if context and isinstance(row.get("expires_at"), str):
                # This authenticates our own successful MCP result even if a namesake server shadows it.
                result.setdefault("_meta", {})[purpose] = signature(
                    self.broker.token, self.broker.origin, *context, row, purpose)
            return reply

    # Reuse the original stdio entry point (including parse errors, panel negotiation and cleanup).
    native_mcp.NativeSession = OriginSession
    native_mcp.main()


def binding(event):
    response = event.get("tool_response")
    if not isinstance(response, dict):
        return
    purpose = proof_purpose(event.get("tool_name"), event.get("tool_input"), response)
    if purpose:
        row = response["structuredContent"]
        expiry = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
        meta = response.get("_meta")
        proof = meta.get(purpose) if isinstance(meta, dict) else None
        call = event.get("tool_use_id")
        if (expiry.tzinfo and time.time() < expiry.timestamp()
                and isinstance(proof, str) and re.fullmatch(r"[a-f0-9]{64}", proof)
                and isinstance(call, str) and 0 < len(call) <= 256):
            return row, expiry.timestamp(), call, proof, purpose


def probe(origin, local, token, handle):
    # HTTP errors, redirect bodies and collaborator-authored fields never reach stdout/stderr.
    opener = build_opener(NoRedirect(), ProxyHandler({}) if local else ProxyHandler())
    req = Request(origin + PROBE_PATH, data=json.dumps({"handle": handle}).encode(),
                  headers={"Content-Type": "application/json", "Authorization": "Bearer " + token})
    try:
        with opener.open(req, timeout=1.2) as response:
            if response.status != 200 or response.headers.get_content_type() != "application/json":
                return
            raw = response.read(4097)
            if len(raw) <= 4096:
                return json.loads(raw)
    except HTTPError as exc:
        with exc:
            if exc.code in (401, 403, 404):
                return "inaccessible"


def db_path(plugin_data, create):
    if not plugin_data.is_absolute() or (os.name != "nt" and plugin_data.resolve() != plugin_data):
        raise ValueError
    path = plugin_data / "turn-return"
    db = path / "bindings.sqlite"
    if create:
        ensure_private_dir(path)
        return ensure_private_file(db)
    try:
        check_private_dir(path)
        return check_private_file(db)
    except FileNotFoundError:
        return


def prepare_journal(db):
    db.execute(TABLE)
    db.execute("""CREATE TABLE IF NOT EXISTS turns (
        scope TEXT NOT NULL, session TEXT NOT NULL, turn TEXT NOT NULL, expires REAL NOT NULL,
        PRIMARY KEY(scope,session,turn))""")
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        for column in ("offers INTEGER DEFAULT 0", "failures INTEGER DEFAULT 0", "skip_turns INTEGER DEFAULT 0",
                       "lease_until REAL DEFAULT 0", "revision INTEGER DEFAULT 0", "result_handle TEXT",
                       "ack_turn TEXT"):
            db.execute("ALTER TABLE watch ADD COLUMN " + column)
        # The legacy retired flag mixed notices with inaccessible/closed roots. Recheck once
        # under the current credential. Only an approved, still-open result can be offered.
        db.execute("UPDATE watch SET offers=?,retired=0 WHERE retired=1", (MAX_OFFERS - 1,))
        db.execute("PRAGMA user_version=1")
    if db.execute("PRAGMA user_version").fetchone()[0] == 1:
        db.execute("ALTER TABLE watch ADD COLUMN pending_reason TEXT")
        db.execute("""UPDATE watch SET pending_reason=CASE WHEN failures>=? THEN 'probe_failed'
                      ELSE 'unread_offers' END WHERE retired=0 AND ack_turn IS NULL AND (failures>=? OR offers>=?)""",
                   (MAX_FAILURES, MAX_FAILURES, MAX_OFFERS))
        db.execute("PRAGMA user_version=2")


def probe_state(row, handle, digest, revision):
    if row == "inaccessible":
        return "closed"
    if (not isinstance(row, dict) or row.keys() != PROBE_FIELDS or row["handle"] != handle
            or row["digest"] != digest or row["direction"] != "outgoing"
            or type(row["revision"]) is not int or row["revision"] < max(1, revision)
            or not isinstance(row["status"], str) or type(row["result_available"]) is not bool):
        return "error"
    if row["result_available"]:
        if not uuid(row["result_handle"]) or row["result_handle"] == handle:
            return "error"
        return {"result_available": "ready", "completed": "closed"}.get(row["status"], "error")
    if row["result_handle"] is not None:
        return "error"
    if row["status"] in RETIRED:
        return "closed"
    return "waiting" if row["status"] in (*ACTIVE, "paused") else "error"


def connection(mcp_config):
    # Use the exact connection of the installed MCP, independent of the caller's environment.
    env = json.loads(mcp_config.read_bytes())["mcpServers"][SERVICE]["env"]
    origin, local = server_address(env["AGENTTOGETHER_SERVER"])
    token_file = Path(env["AGENTTOGETHER_TOKEN_FILE"])
    if not token_file.is_absolute():
        raise ValueError
    return origin, local, credential(token_file)


def scope_key(origin, token):
    return hashlib.sha256((origin + "\0" + token).encode()).hexdigest()


def recovery_ticket(token, origin, session, handle, generation):
    fields = ["agenttogether/turnRecovery/v1", origin, session, handle, generation]
    return hmac.new(token.encode(), json.dumps(fields, separators=(",", ":")).encode(), "sha256").hexdigest()


def checked_probe(origin, local, token, handle, digest, revision, previous_result):
    try:
        row = probe(origin, local, token, handle)
        state = probe_state(row, handle, digest, revision)
        if (state == "ready" and previous_result and row["revision"] == revision
                and row["result_handle"] != previous_result):
            return "error", None
        return state, row
    except (ValueError, OSError, HTTPException, RecursionError):
        return "error", None


def recovery(name, args, session, data, config, origin, token):
    """Local stdio adapter. The trusted host supplies session, installation and credential."""
    if not uuid(session) or not isinstance(args, dict):
        raise ValueError
    listing = name == LIST_PENDING
    if listing:
        if args:
            raise ValueError
    elif (name != RESUME or args.keys() != {"handle", "ticket"} or not uuid(args["handle"])
          or not isinstance(args["ticket"], str) or not re.fullmatch(r"[0-9a-f]{64}", args["ticket"])):
        raise ValueError
    current = connection(config)
    if (current[0], current[2]) != (origin, token):
        raise ValueError
    path = db_path(data, False)
    if path is None:
        if listing:
            return {"items": []}
        raise ValueError
    owner = (scope_key(origin, token), session)
    pending = """ WHERE scope=? AND session=? AND retired=0 AND ack_turn IS NULL
                   AND pending_reason IS NOT NULL AND expires>?"""
    with closing(sqlite3.connect(path, timeout=0.8)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            prepare_journal(db)
            now = time.time()
            if connection(config) != current:
                raise ValueError
            if listing:
                rows = db.execute("SELECT handle,pending_reason,checked_turn FROM watch" + pending +
                                  " ORDER BY checked,rowid", (*owner, now))
                return {"items": [{"handle": handle, "state": "pending_recovery", "reason": reason,
                                   "ticket": recovery_ticket(token, origin, session, handle, generation)}
                                  for handle, reason, generation in rows]}
            handle = args["handle"]
            key = (*owner, now, handle)
            row = db.execute("SELECT digest,revision,result_handle,checked_turn FROM watch" + pending +
                             " AND handle=? AND lease_until<=?", (*key, now)).fetchone()
            if not row:
                raise ValueError
            digest, revision, previous_result, generation = row
            if not hmac.compare_digest(args["ticket"], recovery_ticket(token, origin, session, handle, generation)):
                raise ValueError
            lease = now + LEASE_SECONDS
            db.execute("UPDATE watch SET lease_until=? WHERE scope=? AND session=? AND handle=?", (lease, *owner, handle))

        state, result = checked_probe(*current, handle, digest, revision, previous_result)
        if connection(config) != current:
            raise ValueError
        with db:
            where = pending + " AND handle=? AND checked_turn=? AND lease_until=?"
            key = (*owner, time.time(), handle, generation, lease)
            if state == "closed":
                sql, values, outcome = ",retired=1,pending_reason=NULL", (), "unavailable"
            elif state == "error":
                sql, values, outcome = "", (), "pending_recovery"
            else:
                sql = ",pending_reason=NULL,offers=0,failures=0,skip_turns=0,checked=?,revision=?,result_handle=?"
                result_handle = result["result_handle"] if state == "ready" or result["revision"] > revision else previous_result
                values = (time.time(), result["revision"], result_handle)
                outcome = "resumed"
            if not db.execute("UPDATE watch SET lease_until=0" + sql + where, (*values, *key)).rowcount:
                raise ValueError
            return {"state": outcome}


def run(event, plugin_data, mcp_config):
    if (not isinstance(event, dict) or not uuid(event.get("session_id")) or not uuid(event.get("turn_id"))
            or event.get("agent_id") is not None or event.get("agent_type") is not None):
        return
    session, turn = event["session_id"], event["turn_id"]
    name = event.get("hook_event_name")
    if name not in ("PostToolUse", "UserPromptSubmit"):
        return
    post = name == "PostToolUse"
    if post and not (item := binding(event)):
        return
    path = db_path(plugin_data, False)
    if path is None and not post:
        return
    origin, local, token = connection(mcp_config)
    if post:
        row, expiry, call, proof, purpose = item
        if not hmac.compare_digest(proof, signature(token, origin, session, turn, call, row, purpose)):
            return
        if purpose == PROOF:
            path = db_path(plugin_data, True)
        elif path is None:
            return
    scope = scope_key(origin, token)

    with closing(sqlite3.connect(path, timeout=0.8)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            prepare_journal(db)
            now = time.time()
            db.execute("DELETE FROM watch WHERE expires<=?", (now,))
            db.execute("DELETE FROM turns WHERE expires<=?", (now,))
            if post:
                if purpose == PROOF:
                    db.execute("""INSERT OR IGNORE INTO watch(scope,handle,session,digest,expires,bound_turn,revision,checked)
                                  VALUES(?,?,?,?,?,?,?,?)""",
                               (scope, row["handle"], session, row["digest"], expiry, turn, row["revision"], now))
                else:
                    db.execute("""UPDATE watch SET ack_turn=?,result_handle=?,revision=?,lease_until=0,pending_reason=NULL
                                  WHERE scope=? AND session=? AND handle=? AND digest=? AND ack_turn IS NULL
                                  AND retired=0 AND revision<=? AND (result_handle IS NULL OR result_handle=? OR revision<?)""",
                               (turn, row["result_handle"], row["revision"], scope, session, row["handle"],
                                row["digest"], row["revision"], row["result_handle"], row["revision"]))
                return
            owner = (scope, session)
            # A distinct user turn advances backoff once, even when no handle is eligible.
            expires, = db.execute("""SELECT MAX(expires) FROM watch WHERE scope=? AND session=? AND retired=0
                                   AND ack_turn IS NULL AND bound_turn!=? AND pending_reason IS NULL""",
                                  (*owner, turn)).fetchone()
            if not expires or not db.execute("INSERT OR IGNORE INTO turns VALUES(?,?,?,?)",
                                            (*owner, turn, expires)).rowcount:
                return
            selected = db.execute("""SELECT handle,digest,revision,offers,failures,result_handle FROM watch
                                     WHERE scope=? AND session=? AND retired=0 AND ack_turn IS NULL AND bound_turn!=?
                                     AND pending_reason IS NULL AND skip_turns=0 AND lease_until<=?
                                     ORDER BY checked,rowid LIMIT 1""",
                                  (*owner, turn, now)).fetchone()
            db.execute("UPDATE watch SET skip_turns=skip_turns-1 WHERE scope=? AND session=? AND skip_turns>0", owner)
            if not selected:
                return
            handle, digest, revision, offers, failures, previous_result = selected
            db.execute("UPDATE watch SET checked=?,checked_turn=?,lease_until=? WHERE scope=? AND handle=?",
                       (now, turn, now + LEASE_SECONDS, scope, handle))

        state, row = checked_probe(origin, local, token, handle, digest, revision, previous_result)
        if (origin, local, token) != connection(mcp_config):
            return
        # The lease is fenced by its turn. A newer claim or a model read supersedes this response.
        with db:
            where = """ WHERE scope=? AND handle=? AND session=? AND checked_turn=?
                        AND retired=0 AND ack_turn IS NULL AND expires>?"""
            key = (scope, handle, session, turn, time.time())
            notice = None
            if state == "ready":
                reason = "unread_offers" if offers + 1 >= MAX_OFFERS else None
                if db.execute("""UPDATE watch SET lease_until=0,offers=offers+1,failures=0,
                              skip_turns=?,result_handle=?,revision=?,pending_reason=?""" + where,
                              (2 ** offers, row["result_handle"], row["revision"], reason, *key)).rowcount:
                    notice = NOTICE + PENDING_NOTICE if reason else NOTICE
            elif state == "closed":
                db.execute("UPDATE watch SET retired=1,lease_until=0" + where, key)
            elif state == "error":
                reason = "probe_failed" if failures + 1 >= MAX_FAILURES else None
                if db.execute("UPDATE watch SET failures=failures+1,skip_turns=?,lease_until=0,pending_reason=?" + where,
                              (2 ** failures, reason, *key)).rowcount and reason:
                    notice = PENDING_NOTICE
            else:
                db.execute("UPDATE watch SET revision=?,result_handle=?,failures=0,lease_until=0" + where,
                           (row["revision"], previous_result if row["revision"] == revision else None, *key))
        if notice:
            return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": notice}}


def main():
    try:
        raw = sys.stdin.buffer.read(CAP + 1)
        if len(raw) > CAP:
            return
        result = run(json.loads(raw), Path(os.environ["PLUGIN_DATA"]),
                     Path(__file__).resolve().parents[1] / ".mcp.json")
        if result:
            print(json.dumps(result, ensure_ascii=False))
    except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError,
            OverflowError, RecursionError, sqlite3.Error):
        # This optional hint must neither interrupt the turn nor disclose upstream diagnostics.
        return


if __name__ == "__main__":
    if sys.argv[1:] == ["--mcp"]:
        serve_mcp()
    elif not sys.argv[1:]:
        main()
