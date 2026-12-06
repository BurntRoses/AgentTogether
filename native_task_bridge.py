"""Versioned Task records for native delegations. Called inside the consent transaction."""
import json

from storage import Service, digest
from tasks import TaskOperations, VISIBLE


class ApprovedTask(TaskOperations):
    # No public route instantiates this view. Native checks the current recipient,
    # execution decision and disclosure before entering it.
    visibility = VISIBLE


def operator(service, owner, actor=None):
    scoped = Service(service.con)
    scoped.user = {"id": owner}
    scoped.agent = {"id": actor} if actor else None
    scoped.request_ref = service.request_ref
    return ApprovedTask(scoped)


def begin(service, item):
    sender = operator(service, item["owner"], item["actor_id"])
    task = sender.create({"connection_id": item["connection_id"], "expected_recipient_id": item["peer_id"],
                          "client_id": "native/" + item["handle"], "title": item["purpose"][:160],
                          "description": "授权委托正文见关联协作记录。", "input_refs": [item["handle"]],
                          "notify": False})
    service.run("INSERT INTO native_tasks(handle,task_id) VALUES (?,?)", item["handle"], task["id"])
    # The receiving owner has just approved execution. Preserve the human actor in the event.
    operator(service, item["peer_id"]).update(task["id"], {"revision": task["revision"], "status": "accepted"})


def transfer(service, item):
    old = service.one("SELECT original FROM native_handoffs WHERE handle=?", item["handle"])
    link = service.one("SELECT task_id FROM native_tasks WHERE handle=?", old["original"])
    sender = operator(service, item["owner"], item["actor_id"])
    task = sender.get(link["task_id"])
    task = sender.handoff(task["id"], {"revision": task["revision"], "connection_id": item["connection_id"],
                                       "expected_recipient_id": item["peer_id"]})
    # Retarget the existing Task. Historical grants and reply handles remain under the old request.
    service.run("UPDATE native_tasks SET handle=? WHERE task_id=?", item["handle"], task["id"])
    operator(service, item["peer_id"]).update(task["id"], {"revision": task["revision"], "status": "accepted"})
    return old["original"]


def submit(service, reply):
    link = service.one("SELECT task_id FROM native_tasks WHERE handle=?", reply["parent_handle"])
    if not link:
        return
    task_id = link["task_id"]
    worker = operator(service, reply["owner"], reply["actor_id"])
    task = worker.get(task_id)
    # The native ledger is the authoritative content, including for large results.
    # Store a versioned reference, so a second read path cannot outlive a revoked disclosure.
    ref = json.dumps({"handle": reply["handle"], "payload_sha256": reply["digest"],
                      "content_sha256": digest(reply["content"])}, separators=(",", ":"))
    task = worker.add_artifact(task_id, {"revision": task["revision"], "name": "result-reference.json",
                                        "content": ref, "media_type": "application/json"})
    worker.update(task_id, {"revision": task["revision"], "status": "submitted"})


def control(service, item, action):
    link = service.one("SELECT task_id FROM native_tasks WHERE handle=?", item["handle"])
    if not link:
        return
    actor = service.agent["id"] if service.agent else None
    operations = operator(service, item["owner"], actor)
    task = operations.get(link["task_id"])
    if action == "complete":
        operations.update(task["id"], {"revision": task["revision"], "status": "completed"})
    elif action == "revoke":
        operations.revoke(task["id"], {"revision": task["revision"]})
    elif action == "stop_clarification":
        # The participant's actual choice is in native_decisions. This cascade is a broker event.
        operations.change(task, "revoked", {"status": "revoked", "paused_from": None, "pause_reason": None},
                          "关联澄清已停止", broker=True)
    else:
        operations.owner_action(task["id"], {"action": action, "revision": task["revision"]})


def checkpoint(service, handle, result_visible):
    row = service.one("""SELECT t.id,t.status,t.revision,t.latest_artifact_id FROM native_tasks n
                         JOIN tasks t ON t.id=n.task_id WHERE n.handle=?""", handle)
    if not row:
        return None
    return {"task_id": row["id"], "revision": row["revision"], "status": row["status"],
            "artifact_id": row["latest_artifact_id"] if result_visible else None}
