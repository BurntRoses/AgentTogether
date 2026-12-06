"""Human relay views. The connector-only listener never exposes these routes."""
import json

from storage import Problem, task_notice_visible
from tasks import ARTIFACT_FIELDS, TaskView, apply_owner_action, owner_actions
from native import Native


def attention(service):
    """Small owner-only index for a browser tab. Opening a detail rechecks access."""
    service.human()
    items = []
    for task in TaskView(service).list()["tasks"]:
        if task["owner_id"] != service.owner:
            continue
        status = task["status"]
        if status == "submitted":
            category = "review"
        elif (status in ("requested", "accepted") and task["pending_issue"]
              or status == "rejected" or status == "paused" and task["actor_kind"] == "broker"):
            category = "issue"
        elif status == "completed":
            category = "result"
        else:
            continue
        items.append(dict(type="task", id=task["id"], title=task["title"], category=category,
                          revision=task["revision"], at=task["updated_at"]))

    native = Native(service)
    candidates = service.all("""SELECT * FROM native_items WHERE
        (owner=? AND status IN ('pending_approval','result_available','completed','denied')) OR
        (peer_id=? AND delivered_at IS NOT NULL AND status='pending_execution')
        ORDER BY rowid DESC""", service.owner, service.owner)
    for row in candidates:
        state = native.state(row)
        if state != row["status"] or not native.visible(row):
            continue
        outgoing = row["owner"] == service.owner
        if state == "pending_approval":
            category = "send"
        elif state == "pending_execution":
            category = "execute"
        elif state == "result_available":
            reply = native.child(row["handle"], delivered=True)
            available = reply and native.visible(reply) and native.state(reply) == "dispatched"
            category = "review" if available else "issue"
        elif state == "denied":
            # A holder's own refusal does not require another notice for that holder.
            if not outgoing or not row["delivered_at"] or row["parent_handle"]:
                continue
            category = "issue"
        elif not row["parent_handle"] and row["kind"] != "subscribe":
            category = "result"
        else:
            continue
        items.append(dict(type="approval", id=row["handle"], title=row["purpose"], category=category,
                          revision=row["revision"], at=row["delivered_at"] or row["created_at"]))
    items.sort(key=lambda item: (item["at"], item["id"]), reverse=True)
    return {"owner_id": service.owner, "pending": [item for item in items if item["category"] != "result"],
            "results": [item for item in items if item["category"] == "result"][:6]}


def overview(service, connection_id=None):
    service.human()
    connections = service.all("""SELECT c.id,a.alias,a.peer_id,u.name AS peer_name,a.space_id,c.revoked_at,
                              g.name AS peer_agent,g.verified_platform AS peer_platform
                              FROM connection_aliases a JOIN connections c ON c.space_id=a.space_id
                              JOIN users u ON u.id=a.peer_id LEFT JOIN agents g
                              ON g.owner=a.peer_id AND g.hash IS NOT NULL
                              WHERE a.owner_id=? AND c.revoked_at IS NULL ORDER BY a.alias_key,c.id""",
                              service.owner)
    former = service.all("""SELECT c.id,u.name AS alias,u.id AS peer_id,u.name AS peer_name,
                            c.space_id,c.revoked_at FROM connections c JOIN users u
                            ON u.id=CASE WHEN c.inviter_id=? THEN c.acceptor_id ELSE c.inviter_id END
                            WHERE c.revoked_at IS NOT NULL AND (c.inviter_id=? OR c.acceptor_id=?)
                            ORDER BY c.revoked_at DESC""", service.owner, service.owner, service.owner)
    # The receipt is always the recipient's positive acknowledgment. Simply viewing
    # the console never records an Agent receipt or changes another party's state.
    messages = service.all(f"""SELECT m.id,m.body,m.by_name AS author,m.created_at,m.source,
                            m.sender AS sender_id,m.recipient_id,m.reply_to,
                            CASE WHEN m.sender=a.owner_id THEN 'outgoing' ELSE 'incoming' END AS direction,
                            r.read_at,p.processed_at,c.id AS connection_id FROM connection_aliases a
                            JOIN connections c ON c.space_id=a.space_id AND c.revoked_at IS NULL
                            JOIN messages m ON m.space_id=c.space_id
                            LEFT JOIN receipts r ON r.message=m.id AND r.reader=m.recipient_id
                            LEFT JOIN message_processing p ON p.message=m.id AND p.reader=m.recipient_id
                            WHERE a.owner_id=? AND (? IS NULL OR c.id=?) AND {task_notice_visible('a.owner_id')}
                            AND ((m.sender=a.owner_id AND m.recipient_id=a.peer_id)
                            OR (m.sender=a.peer_id AND m.recipient_id=a.owner_id))
                            ORDER BY m.seq DESC LIMIT 100""", service.owner, connection_id, connection_id)
    return {"connections": connections + former, "messages": messages,
            "agent": service.agent_info(service.owner), "tasks": TaskView(service).list()["tasks"]}


def task_detail(service, task_id):
    service.human()
    task = TaskView(service).get(task_id)
    events = service.all("""SELECT e.revision,e.kind,e.note,e.snapshot,u.name AS owner_name,g.name AS agent_name,
                            ref.request_id AS broker_request_id,ref.operation AS broker_operation
                            FROM task_events e LEFT JOIN users u ON u.id=json_extract(e.snapshot,'$.updated_by')
                            LEFT JOIN agents g ON g.id=json_extract(e.snapshot,'$.updated_by_agent_id')
                            LEFT JOIN task_request_refs ref ON ref.task_id=e.task_id AND ref.revision=e.revision
                            WHERE e.task_id=? ORDER BY e.revision DESC LIMIT 100""", task_id)
    # These messages were emitted by the revision. They are not evidence of which
    # tool call caused it. Never expose messages from a different private pair.
    notices = service.all(f"""SELECT m.id,m.client_id FROM messages m JOIN members x ON x.space=m.space_id
                              WHERE x.user_id=? AND m.task_id=? AND m.source='system'
                              AND (m.sender=x.user_id OR m.recipient_id=x.user_id)
                              AND {task_notice_visible('x.user_id')}
                              AND m.seq IN (SELECT seq FROM messages WHERE task_id=? ORDER BY seq DESC LIMIT 100)
                              """, service.owner, task_id, task_id)
    linked = {m["client_id"]: m["id"] for m in notices}
    for event in events:
        snapshot = json.loads(event.pop("snapshot"))
        agent_id = snapshot.get("updated_by_agent_id")
        actor_kind = snapshot.get("actor_kind") or ("host" if agent_id else "unknown")
        agent_name, owner_name = event.pop("agent_name"), event.pop("owner_name")
        event_id = f"{task_id}:{event['revision']}"
        event.update(id=event_id, task_id=task_id, action=event["kind"], actor_type=actor_kind,
                     actor_id=snapshot.get("actor_id") or agent_id or snapshot.get("updated_by"),
                     actor_name="AgentTogether" if actor_kind == "broker" else (agent_name or owner_name),
                     status=snapshot["status"], timestamp=snapshot.get("updated_at"),
                     artifact_id=snapshot.get("latest_artifact_id") if event["kind"] in
                     ("artifact_added", "submitted", "completed") else None,
                     message_ids=[linked[event_id]] if event_id in linked else [],
                     diagnostic=snapshot.get("pause_reason") or snapshot.get("pending_issue"),
                     causation_id=None, tool_call_id=None)
    artifacts = service.all(f"SELECT {ARTIFACT_FIELDS} FROM task_artifacts WHERE task_id=? ORDER BY revision",
                            task_id)
    pause_reason = task.get("pause_reason")
    pause_text = {"owner_paused": "委托方已暂停任务", "max_runtime_seconds": "已到运行时限",
                  "max_rounds": "已达自动处理轮数上限", "max_retries": "已达失败重试上限"}.get(
                      pause_reason, pause_reason)
    step, role, reason = {
        "requested": ("accept_or_reject", "recipient_id", "待执行方接单"),
        "accepted": ("work_on_delivery", "recipient_id", "待执行方提交本轮成果"),
        "submitted": ("review_delivery", "owner_id", "待委托方验收本轮成果"),
        "rejected": ("review_rejection", "owner_id", "执行方已拒绝，待委托方处理"),
        "paused": ("resume", "owner_id", pause_text or "待委托方恢复任务"),
        "blocked": ("处理阻塞", "owner_id", task.get("pending_issue") or "待委托方处理阻塞"),
        "revoked": ("重新授权或改派", "owner_id", "对执行方的授权已撤回"),
    }.get(task["status"], (None, None, None))
    if task.get("pending_issue") and task["status"] in ("accepted", "requested"):
        step, role, reason = "处理执行方的问题", "owner_id", task["pending_issue"]
    live_connection = service.one("SELECT 1 FROM connections WHERE id=? AND revoked_at IS NULL AND space_id IS NOT NULL",
                                  task["connection_id"])
    if not live_connection and role == "recipient_id":
        step, role, reason = "重新授权或改派", "owner_id", "原连接已断开"
    return {"task": task, "events": list(reversed(events)), "artifacts": artifacts,
            "available_actions": owner_actions(service, task), "next_action": step,
            "next_actor_id": task.get(role), "wait_reason": reason, "trigger_mode": "未知"}


def read_artifact(service, task_id, artifact_id):
    service.human()
    return TaskView(service).artifact(task_id, artifact_id)


def send(service, data):
    service.human()
    required = {"connection_id", "expected_recipient_id", "client_id", "body"}
    if not required <= data.keys() or data.keys() - required - {"reply_to"}:
        raise Problem(400, "请选择已连接的收件人并填写消息")
    return service.send_connection(data)
