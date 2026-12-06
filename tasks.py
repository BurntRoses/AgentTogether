"""Versioned delegated work. Each HTTP request holds the broker's write transaction."""
import json
import re
from datetime import datetime

from storage import Problem, digest, field, now, task_visible_to, uid


TEXT_LIMITS = {"title": 160, "description": 4000, "constraints": 2000, "acceptance_criteria": 2000}
TASK_FIELDS = """t.id,'task' AS type,t.owner_id,t.client_id,t.connection_id,t.recipient_id,t.title,
                 t.description,t.constraints,t.acceptance_criteria,t.status,t.revision,t.updated_by,
                 NULLIF(t.updated_by_agent_id,'') AS updated_by_agent_id,t.created_at,t.updated_at,
                 t.latest_artifact_id,t.notify,t.actor_kind,t.report_policy,t.max_rounds,t.max_runtime_seconds,
                 t.max_retries,t.rounds_used,t.retries_used,t.budget_started_at,t.paused_from,t.pause_reason,
                 t.nudge_count,t.last_nudged_at,t.pending_issue,t.input_refs"""
ARTIFACT_FIELDS = ("id,task_id,revision,name,media_type,sha256,size_bytes,created_by,created_at,"
                   "'/api/tasks/'||task_id||'/artifacts/'||id AS read_path")
ADDRESS_FIELDS = ("connection_id", "expected_recipient_id", "recipient_id")

# Ownership survives a peer's departure or account deletion. Every recipient read,
# including historical versions, uses the current assignment and its exact grant.
VISIBLE = task_visible_to("?")
LIMITS = {"max_rounds": (12, 1, 1000), "max_runtime_seconds": (1800, 1, 86400),
          "max_retries": (2, 0, 100)}
POLICIES = ("results_exceptions", "milestones", "on_demand")
ACTIVE = ("requested", "accepted", "submitted", "rejected")
ACTION_STATES = {"approve": ("submitted",), "reject": ("submitted",), "pause": ACTIVE,
                 "resume": ("paused",), "cancel": (*ACTIVE, "paused"), "nudge": ("requested", "accepted"),
                 "handoff": (*ACTIVE, "revoked", "paused")}
NEXT_ACTION = {"requested": "accept_or_reject", "accepted": "work_on_delivery",
               "submitted": "review_delivery", "rejected": "review_rejection",
               "paused": "await_resume", "completed": None, "cancelled": None, "revoked": None}
PAGE = 50


def budget_limits(data):
    result = {}
    for key, (_, low, high) in LIMITS.items():
        if key in data:
            value = data[key]
            if type(value) is not int or not low <= value <= high:
                raise Problem(400, f"{key} 须为 {low} 到 {high} 的整数")
            result[key] = value
    return result


def policy(data):
    value = data.get("report_policy", POLICIES[0])
    if value not in POLICIES:
        raise Problem(400, "无效的汇报策略")
    return value


def input_refs(data):
    refs = data.get("input_refs", [])
    if not isinstance(refs, list) or len(refs) > 16:
        raise Problem(400, "最多可提供 16 项输入引用")
    return [field({"ref": value}, "ref", 512) for value in refs]


def seconds_between(start, end):
    return (datetime.fromisoformat(end.replace("Z", "+00:00")) -
            datetime.fromisoformat(start.replace("Z", "+00:00"))).total_seconds()


def serialize_task(row):
    task = dict(row)
    task["notify"] = bool(task.get("notify"))
    # Snapshots from before the migration keep the defaults in force at that version.
    for key, (default, _, _) in LIMITS.items():
        task.setdefault(key, default)
    for key in ("rounds_used", "retries_used", "nudge_count"):
        task.setdefault(key, 0)
    for key in ("budget_started_at", "paused_from", "pause_reason", "last_nudged_at", "pending_issue"):
        task.setdefault(key, None)
    task.setdefault("report_policy", POLICIES[0])
    refs = task.get("input_refs", [])
    task["input_refs"] = json.loads(refs) if isinstance(refs, str) else refs
    task.setdefault("actor_kind", "host" if task.get("updated_by_agent_id") else "unknown")
    task["actor_id"] = "broker" if task["actor_kind"] == "broker" else (
        task.get("updated_by_agent_id") or task["updated_by"])
    return task


def action_block(service, task, action):
    if task["status"] not in ACTION_STATES[action]:
        return 409, "当前任务状态不允许此操作"
    if action == "handoff" and task["status"] == "revoked" and service.one(
            "SELECT 1 FROM task_events WHERE task_id=? AND kind IN ('completed','cancelled')", task["id"]):
        return 409, "已结束的任务无法改派"
    if action in ("nudge", "resume", "reject") and not service.one(
            service.connection_fields + " AND c.id=? AND c.revoked_at IS NULL AND a.peer_id=?",
            service.owner, task["connection_id"], task["recipient_id"]):
        return 409, "原任务连接已关闭，请先改派"
    if action == "nudge" and (task["nudge_count"] >= 3 or
            task["last_nudged_at"] and seconds_between(task["last_nudged_at"], now()) < 60):
        return 429, "每个任务最多催办三次，两次至少间隔 60 秒"
    if action == "nudge" and task["pending_issue"]:
        return 409, "请先答复执行方的问题"


def owner_actions(service, task):
    if service.agent or task["owner_id"] != service.owner:
        return []
    actions = [action for action in ACTION_STATES if not action_block(service, task, action)]
    if "handoff" in actions and not service.one(service.connection_fields +
            " AND c.revoked_at IS NULL AND (c.id != ? OR ?='revoked')",
            service.owner, task["connection_id"], task["status"]):
        actions.remove("handoff")
    return actions


def apply_owner_action(service, task_id, data):
    """Signed-in relay route, inside the request transaction. Actor comes only from the session."""
    service.human()
    if not service.user:
        raise Problem(401, "请先登录")
    return TaskOperations(service).owner_action(task_id, data)


def only(data, allowed):
    if data.keys() - set(allowed):
        raise Problem(400, "请求包含未声明的 Task 字段")


def check_revision(task, data):
    revision = data.get("revision")
    if type(revision) is not int or revision < 1:
        raise Problem(400, "请提供当前 Task 的正整数 revision")
    if revision != task["revision"]:
        raise Problem(409, f"Task 已更新到第 {task['revision']} 版，请重读后再提交")


class TaskView:
    """Both the signed-in owner and their Agent see the current assignment grant."""
    visibility = VISIBLE + " AND NOT EXISTS (SELECT 1 FROM native_tasks n WHERE n.task_id=t.id)"

    def __init__(self, service):
        self.s = service

    def list(self):
        rows = self.s.all(f"SELECT {TASK_FIELDS} FROM tasks t WHERE {self.visibility} ORDER BY t.rowid",
                          self.s.owner, self.s.owner)
        return {"tasks": [self.expire_due(serialize_task(row)) for row in rows]}

    def get(self, task_id):
        return self.expire_due(self._get(task_id))

    def expire_due(self, task):
        start = task["budget_started_at"]
        if (start and task["status"] in ACTIVE
                and seconds_between(start, now()) >= task["max_runtime_seconds"]):
            return TaskOperations(self.s).pause_budget(task, "max_runtime_seconds")
        return task

    def _get(self, task_id):
        row = self.s.one(f"SELECT {TASK_FIELDS} FROM tasks t WHERE t.id=? AND {self.visibility}",
                         task_id, self.s.owner, self.s.owner)
        if not row:
            raise Problem(403, "你没有访问这个 Task 的权限")
        return serialize_task(row)

    def artifact(self, task_id, artifact_id):
        self.get(task_id)
        row = self.s.one(f"SELECT {ARTIFACT_FIELDS},content FROM task_artifacts WHERE task_id=? AND id=?",
                         task_id, artifact_id)
        if not row:
            raise Problem(404, "找不到该任务的成果")
        return dict(row)


class TaskOperations(TaskView):
    def target(self, data):
        if "expected_recipient_id" in data and "recipient_id" in data:
            raise Problem(400, "请只提供一个预期收件身份")
        row = self.s.bound_connection({"connection_id": data.get("connection_id"),
                                       "expected_recipient_id": data.get("expected_recipient_id", data.get("recipient_id"))})
        return row["id"], row["peer_id"]

    def owner_only(self, task):
        if task["owner_id"] != self.s.owner:
            raise Problem(403, "此操作需要任务委托方授权")

    def record(self, task_id, kind, note=""):
        task = self._get(task_id)
        self.s.run("INSERT INTO task_events(task_id,revision,kind,note,snapshot) VALUES(?,?,?,?,?)",
                   task_id, task["revision"], kind, note, json.dumps(task, ensure_ascii=False))
        self.s.record_task_request(task_id, task["revision"])
        if kind == "nudged" or task["notify"]:
            if kind in ("created", "handed_off", "completed", "requested", "returned", "resumed",
                        "cancelled", "paused", "nudged", "answered", "requirements_changed"):
                self.s.task_notification(task, "reopened" if kind == "requested" else kind, task["recipient_id"])
            elif (kind in ("submitted", "rejected", "budget_paused", "question", "blocked") or
                  kind == "milestone" and task["report_policy"] == "milestones"):
                self.s.task_notification(task, kind, task["owner_id"])
        return task

    def create(self, data):
        only(data, (*ADDRESS_FIELDS, "client_id", "notify", "report_policy", "input_refs", *LIMITS, *TEXT_LIMITS))
        notify = data.get("notify", "report_policy" in data)
        if type(notify) is not bool:
            raise Problem(400, "notify 须为布尔值")
        connection_id, recipient_id = self.target(data)
        client_id = field(data, "client_id", 120)
        details = {k: field(data, k, limit, optional=k in ("constraints", "acceptance_criteria"))
                   for k, limit in TEXT_LIMITS.items()}
        limits = {k: default for k, (default, _, _) in LIMITS.items()}
        limits.update(budget_limits(data))
        report_policy = policy(data)
        refs = input_refs(data)
        identity = [connection_id, recipient_id, details]
        if report_policy != POLICIES[0] or any(limits[k] != LIMITS[k][0] for k in limits):
            identity.append([report_policy, limits])
        if refs:
            identity.append({"input_refs": refs})
        fingerprint = digest(json.dumps(identity, sort_keys=True))
        old = self.s.one("SELECT id,creation_hash,notify FROM tasks WHERE owner_id=? AND client_id=?",
                         self.s.owner, client_id)
        if old:
            if fingerprint != old["creation_hash"] or notify != old["notify"]:
                raise Problem(409, "此 client_id 已用于不同委托")
            return self.get(old["id"])
        task_id, stamp = uid(), now()
        self.s.run("""INSERT INTO tasks(id,owner_id,client_id,creation_hash,connection_id,recipient_id,
                      title,description,constraints,acceptance_criteria,status,revision,updated_by,
                      updated_by_agent_id,created_at,updated_at,notify,report_policy,max_rounds,max_runtime_seconds,
                      max_retries,input_refs) VALUES(?,?,?,?,?,?,?,?,?,?,'requested',1,?,?,?,?,?,?,?,?,?,?)""",
                   task_id, self.s.owner, client_id, fingerprint, connection_id, recipient_id,
                   details["title"], details["description"], details["constraints"], details["acceptance_criteria"],
                   self.s.owner, self.s.agent["id"], stamp, stamp, notify, report_policy,
                   limits["max_rounds"], limits["max_runtime_seconds"], limits["max_retries"], json.dumps(refs))
        return self.record(task_id, "created")

    def change(self, task, kind, changes, note="", stamp=None, broker=False):
        # Keys come from the code below. The handler serializes the version check,
        # artifact, current row and event in one transaction across broker processes.
        columns = ", ".join(k + "=?" for k in changes)
        agent_id = self.s.agent["id"] if self.s.agent and not broker else ""
        actor_kind = "broker" if broker else ("host" if agent_id else "human")
        changed = self.s.run(f"""UPDATE tasks SET {columns},revision=revision+1,updated_by=?,
                             updated_by_agent_id=?,actor_kind=?,updated_at=? WHERE id=? AND revision=?""",
                             *changes.values(), self.s.owner, agent_id, actor_kind, stamp or now(),
                             task["id"], task["revision"])
        if changed.rowcount != 1:
            raise Problem(409, "任务已更新，请重读后再提交")
        return self.record(task["id"], kind, note)

    def update(self, task_id, data):
        if "action" in data:
            return self.owner_action(task_id, data)
        task = self.get(task_id)
        if "report" in data:
            return self.report(task, data)
        only(data, ("revision", "status", "note", "report_policy", "input_refs", *TEXT_LIMITS))
        status = data.get("status")
        changes = {k: field(data, k, limit, optional=k in ("constraints", "acceptance_criteria"))
                   for k, limit in TEXT_LIMITS.items() if k in data}
        is_owner = task["owner_id"] == self.s.owner
        if "report_policy" in data:
            changes["report_policy"] = policy(data)
        if "input_refs" in data:
            changes["input_refs"] = input_refs(data)
        if changes and not is_owner:
            raise Problem(403, "仅委托方可修改任务说明")
        if status is not None or "status" in data:
            allowed = ("requested", "completed") if is_owner else ("accepted", "rejected", "submitted")
            if status not in ("requested", "accepted", "rejected", "submitted", "completed"):
                raise Problem(400, "无效的任务状态")
            if status not in allowed:
                raise Problem(403, "当前身份不能执行此状态变更")
        check_revision(task, data)
        if task["status"] in ("completed", "cancelled", "revoked", "paused"):
            raise Problem(409, "当前任务状态不允许此变更")
        if status:
            sources = {"accepted": ("requested",), "rejected": ("requested", "accepted"),
                       "submitted": ("accepted",), "completed": ("submitted",),
                       "requested": ("accepted", "submitted", "rejected")}
            if task["status"] not in sources[status]:
                raise Problem(409, "当前任务状态不允许此变更")
            if status == "submitted":
                if task["pending_issue"]:
                    raise Problem(409, "请先解决待答问题再提交")
                # A reopened or handed-off task needs a delivery from this round.
                delivered = self.s.one("""SELECT 1 FROM task_artifacts WHERE task_id=? AND created_by=?
                                       AND revision>(SELECT MAX(revision) FROM task_events
                                       WHERE task_id=? AND kind='accepted')""", task_id, self.s.owner, task_id)
                if not delivered:
                    raise Problem(409, "请先提交本轮成果")
            changes["status"] = status
        if any(k in changes for k in (*TEXT_LIMITS, "input_refs")) and (status or task["status"]) != "requested":
            raise Problem(409, "修改任务说明时请将任务恢复为待接单")
        if not changes or all(task[k] == v for k, v in changes.items()):
            raise Problem(400, "请提供任务状态或内容变更")
        if "input_refs" in changes:
            changes["input_refs"] = json.dumps(changes["input_refs"])
        kind = "requirements_changed" if any(k in changes for k in (
            "description", "constraints", "acceptance_criteria", "input_refs")) else "edited"
        return self.change(task, status or kind, changes, field(data, "note", 2000, optional=True))

    def report(self, task, data):
        only(data, ("revision", "report", "note"))
        kind = data.get("report")
        if kind not in ("question", "blocked", "milestone", "answered"):
            raise Problem(400, "无效的汇报类型")
        if (kind == "answered") != (task["owner_id"] == self.s.owner):
            raise Problem(403, "当前身份不能提交该汇报")
        check_revision(task, data)
        if task["status"] not in ("requested", "accepted"):
            raise Problem(409, "请在执行期间汇报")
        note = field(data, "note", 2000)
        issue = task["pending_issue"]
        if kind == "answered":
            if not issue:
                raise Problem(409, "当前没有待答问题")
            issue = None
        elif kind != "milestone":
            if issue:
                raise Problem(409, "请先处理现有的待答问题")
            issue = note
        return self.change(task, kind, {"pending_issue": issue}, note)

    def owner_action(self, task_id, data):
        task = self.get(task_id)
        self.owner_only(task)
        action = data.get("action")
        if not isinstance(action, str) or action not in ACTION_STATES:
            raise Problem(400, "无效的任务操作")
        extra = ADDRESS_FIELDS if action == "handoff" else LIMITS if action == "resume" else ()
        only(data, ("action", "revision", "note", *extra))
        check_revision(task, data)
        blocked = action_block(self.s, task, action)
        if blocked:
            raise Problem(*blocked)
        note = field(data, "note", 2000, optional=action != "reject")
        if action == "handoff":
            connection_id, recipient_id = self.target(data)
            if connection_id == task["connection_id"] and task["status"] != "revoked":
                raise Problem(409, "该连接已持有此任务")
            return self.change(task, "handed_off", {"connection_id": connection_id, "recipient_id": recipient_id,
                               "status": "requested", "pause_reason": None, "paused_from": None}, note)
        if action == "nudge":
            stamp = now()
            return self.change(task, "nudged", {"nudge_count": task["nudge_count"] + 1,
                                                "last_nudged_at": stamp}, note, stamp)
        if action == "pause":
            return self.change(task, "paused", {"status": "paused", "paused_from": task["status"],
                                                "pause_reason": note or "owner_paused"}, note)
        if action == "resume":
            return self.change(task, "resumed", {"status": task["paused_from"], "paused_from": None,
                               "pause_reason": None, "budget_started_at": None, "rounds_used": 0,
                               "retries_used": 0, **budget_limits(data)}, note)
        kind, status = {"approve": ("completed", "completed"), "reject": ("returned", "requested"),
                        "cancel": ("cancelled", "cancelled")}[action]
        return self.change(task, kind, {"status": status, "paused_from": None, "pause_reason": None}, note)

    def handoff(self, task_id, data):
        only(data, ("revision", *ADDRESS_FIELDS, "note"))
        return self.owner_action(task_id, dict(data, action="handoff"))

    def claim_budget(self, task_id, data):
        task = self._get(task_id)
        only(data, ("revision", "operation", "event_key"))
        operation = data.get("operation")
        if operation not in ("round", "retry"):
            raise Problem(400, "operation 须为 round 或 retry")
        key = field(data, "event_key", 160)
        if type(data.get("revision")) is not int or data["revision"] < 1:
            raise Problem(400, "请提供当前 Task 的正整数 revision")

        def result(granted, reason, remaining=0):
            return {"task_id": task_id, "revision": task["revision"], "status": task["status"],
                    "granted": granted, "reason": reason, "remaining_seconds": remaining}

        # A lost response is never a second permit. Check current grant before consulting
        # its private claim, and keep the key across restarts, budget renewals and handoffs.
        claimed = self.s.one("SELECT * FROM task_budget_claims WHERE task_id=? AND event_key=?", task_id, key)
        if claimed:
            if (claimed["connection_id"], claimed["requester_id"], claimed["operation"]) != (
                    task["connection_id"], self.s.owner, operation):
                raise Problem(409, "此 event_key 已用于另一操作")
            task = self.expire_due(task)
            return result(False, "duplicate")
        check_revision(task, data)
        if task["status"] not in ACTIVE:
            return result(False, task["pause_reason"] or task["status"])
        if self.s.owner == task["owner_id"] and not self.s.one(
                self.s.connection_fields + " AND c.id=? AND c.revoked_at IS NULL AND a.peer_id=?",
                self.s.owner, task["connection_id"], task["recipient_id"]):
            raise Problem(403, "任务连接已失效，无法继续自动执行")
        needs_owner = bool(task["pending_issue"]) or task["status"] in ("submitted", "rejected")
        if (self.s.owner == task["owner_id"]) != needs_owner:
            raise Problem(403, "当前任务的下一步由对方负责")
        stamp = now()
        start = task["budget_started_at"] or stamp
        remaining = task["max_runtime_seconds"] - max(0, seconds_between(start, stamp))
        reason = None
        if remaining <= 0:
            reason = "max_runtime_seconds"
        elif task["rounds_used"] >= task["max_rounds"]:
            reason = "max_rounds"
        elif operation == "retry" and task["retries_used"] >= task["max_retries"]:
            reason = "max_retries"
        if reason:
            task = self.pause_budget(task, reason)
            return result(False, reason)
        self.s.run("INSERT INTO task_budget_claims VALUES(?,?,?,?,?)", task_id, key, operation,
                   self.s.owner, task["connection_id"])
        task = self.change(task, "budget_claimed", {"rounds_used": task["rounds_used"] + 1,
                           "retries_used": task["retries_used"] + int(operation == "retry"),
                           "budget_started_at": start}, stamp=stamp, broker=True)
        return result(True, None, remaining)

    def pause_budget(self, task, reason):
        return self.change(task, "budget_paused", {"status": "paused", "paused_from": task["status"],
                           "pause_reason": reason}, reason, broker=True)

    def revoke(self, task_id, data):
        task = self.get(task_id)
        self.owner_only(task)
        only(data, ("revision", "note"))
        check_revision(task, data)
        if task["status"] == "revoked":
            raise Problem(409, "此任务授权已撤回")
        return self.change(task, "revoked", {"status": "revoked", "paused_from": None, "pause_reason": None},
                           field(data, "note", 2000, optional=True))

    def add_artifact(self, task_id, data):
        task = self.get(task_id)
        if self.s.owner != task["recipient_id"]:
            raise Problem(403, "仅当前接单方可写入成果")
        only(data, ("revision", "name", "content", "media_type"))
        check_revision(task, data)
        if task["status"] != "accepted":
            raise Problem(409, "请先接单再写入成果")
        name = field(data, "name", 200)
        media_type = field(data, "media_type", 120).lower() if "media_type" in data else "text/plain"
        if not re.fullmatch(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*", media_type):
            raise Problem(400, "media_type 请填写 type/subtype，例如 text/csv")
        content = field(data, "content", 8000, trim=False)
        artifact_id, stamp = uid(), now()
        self.s.run("""INSERT INTO task_artifacts(id,task_id,revision,name,media_type,content,sha256,size_bytes,created_by,
                      created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""", artifact_id, task_id, task["revision"] + 1, name,
                   media_type, content, digest(content), len(content.encode("utf-8")), self.s.owner, stamp)
        return self.change(task, "artifact_added", {"latest_artifact_id": artifact_id}, stamp=stamp)

    def _artifact_metadata(self, task_id):
        return self.s.all(f"SELECT {ARTIFACT_FIELDS} FROM task_artifacts WHERE task_id=? ORDER BY revision", task_id)

    def artifacts(self, task_id):
        self.get(task_id)
        return {"artifacts": self._artifact_metadata(task_id)}

    def recent_artifacts(self, task_id):
        rows = self.s.all(f"SELECT {ARTIFACT_FIELDS} FROM task_artifacts WHERE task_id=? "
                          "ORDER BY revision DESC LIMIT ?", task_id, PAGE + 1)
        return list(reversed(rows[:PAGE])), len(rows) > PAGE

    def checkpoint(self, task_id, query=None):
        # The same transaction covers the current grant and all reads below. Notes,
        # like the event log, follow the Task across assignments. Bodies are fetched
        # separately and checked against the grant in force at the time of that read.
        task = self.get(task_id)
        since = None
        if query and "since_revision" in query:
            values = query["since_revision"]
            if (len(values) != 1 or not re.fullmatch(r"[0-9]{1,19}", values[0])
                    or int(values[0]) > 2**63 - 1):
                raise Problem(400, "since_revision 应为非负整数")
            since = int(values[0])
            if since > task["revision"]:
                raise Problem(409, "游标超过当前任务版本，请重读快照")
        latest_handoff = self.s.one("""
            SELECT revision,kind,note FROM task_events
            WHERE task_id=? AND kind='handed_off' ORDER BY revision DESC LIMIT 1""", task_id)
        latest_note = self.s.one("""
            SELECT revision,kind,note FROM task_events
            WHERE task_id=? AND note!='' ORDER BY revision DESC LIMIT 1""", task_id)
        next_action = NEXT_ACTION[task["status"]]
        if task["pending_issue"] and task["status"] in ("requested", "accepted"):
            next_action = "answer_question"
        result = {
            "task": task,
            "revision": task["revision"],
            "next_action": next_action,
            "latest_handoff": dict(latest_handoff) if latest_handoff else None,
            "latest_note": dict(latest_note) if latest_note else None,
        }
        if since is None:
            result["artifacts"], truncated = self.recent_artifacts(task_id)
            if truncated:
                result["artifacts_truncated"] = True
            return result
        # Version always describes the current grant. The cursor only acknowledges
        # the last event on this page, even when newer terminal controls already exist.
        rows = self.s.all("""SELECT revision,kind,note FROM task_events WHERE task_id=? AND revision>?
                             ORDER BY revision LIMIT ?""", task_id, since, PAGE + 1)
        changes = rows[:PAGE]
        cursor = changes[-1]["revision"] if changes else since
        for event in changes:
            event["event_id"] = f"{task_id}:{event['revision']}"
            event["action_required"] = event["kind"] in {
                "created", "handed_off", "requested", "returned", "submitted", "rejected",
                "requirements_changed", "question", "blocked", "answered", "nudged", "resumed", "budget_paused"}
        result.update(task_id=task_id, since_revision=since, next_since_revision=cursor, has_more=len(rows) > PAGE,
                      changes=changes, artifacts=self.s.all(
                          f"SELECT {ARTIFACT_FIELDS} FROM task_artifacts WHERE task_id=? AND revision>? "
                          "AND revision<=? ORDER BY revision", task_id, since, cursor))
        if (latest_handoff and since < latest_handoff["revision"] <= cursor
                and self.s.owner == task["recipient_id"]):
            result["baseline_artifacts"], result["artifacts_truncated"] = self.recent_artifacts(task_id)
        if since == task["revision"]:
            result.update(task={k: task[k] for k in ("id", "revision", "status", "owner_id", "recipient_id",
                          "connection_id", "max_rounds")}, latest_note=None, latest_handoff=None)
        return result

    def events(self, task_id, query):
        self.get(task_id)
        values = query.get("after_revision", ["0"])
        if (len(values) != 1 or not re.fullmatch(r"[0-9]{1,19}", values[0])
                or int(values[0]) > 2**63 - 1):
            raise Problem(400, "after_revision 应为非负整数")
        rows = self.s.all("""SELECT revision,kind,note,snapshot FROM task_events WHERE task_id=? AND revision>?
                             ORDER BY revision LIMIT 100""", task_id, int(values[0]))
        for row in rows:
            row["task"] = serialize_task(json.loads(row.pop("snapshot")))
        return {"events": rows}


class Tasks(TaskOperations):
    def __init__(self, service):
        if not service.agent:
            raise Problem(403, "请使用独立的 Agent 凭据操作 Task")
        super().__init__(service)
