"""Staff-owned handovers. Progress never changes the linked clinical workflow records."""

import json
from uuid import NAMESPACE_URL, UUID, uuid5

from core.events import utcnow
from core.handover_drafts import GENERATOR_VERSION, capture_context, require_no_open_handover, source_content
from core.handover_refs import attach_legacy_matches, handover_reference_state, legacy_alert_matches
from core.scheduling import require_active


def text_field(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Enter {name} of 1 to {limit} characters")
    return value.strip()


def replay(c, command_id, handover_id, actor, action, payload):
    UUID(command_id)
    previous = c.execute("SELECT * FROM handover_history WHERE command_id=?", (command_id,)).fetchone()
    if previous:
        if (
            previous["handover_id"] != handover_id
            or previous["actor"] != actor
            or previous["action"] != action
            or json.loads(previous["command_payload"] or "null") != payload
        ):
            raise ValueError("Handover command ID reused with different content")
        return True
    return False


def saved_state(c, handover_id):
    row = dict(c.execute("SELECT * FROM handovers WHERE handover_id=?", (handover_id,)).fetchone())
    return {
        "handover": row,
        "tasks": [
            dict(r)
            for r in c.execute(
                "SELECT * FROM handover_tasks WHERE handover_id=? ORDER BY position", (handover_id,)
            )
        ],
        "alert_refs": handover_reference_state(c, handover_id),
    }


def record(service, c, identifier, command_id, actor, action, reason, payload, before=None):
    after = saved_state(c, identifier)
    after["actor_role"] = c.execute("SELECT role FROM users WHERE username=?", (actor,)).fetchone()[0]
    c.execute(
        "INSERT INTO handover_history (command_id,handover_id,actor,action,reason,recorded_at,"
        "previous_state,new_state,command_payload) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            command_id,
            identifier,
            actor,
            action,
            reason,
            utcnow(),
            json.dumps(before) if before else None,
            json.dumps(after),
            json.dumps(payload),
        ),
    )
    service.repo.audit(c, actor, "handover_" + action, f"Handover {identifier}: {reason}")


class HandoverServices:
    def create_handover(
        self,
        token,
        patient_id,
        encounter_id,
        receiving_owner,
        summary,
        tasks,
        handover_id,
        *,
        draft_id=None,
        reviewed=False,
    ):
        UUID(handover_id)
        summary = text_field(summary, "a handover summary", 2000)
        if not isinstance(tasks, list) or len(tasks) > 20:
            raise ValueError("Enter between 0 and 20 manual tasks")
        tasks = [text_field(task, "a task description", 500) for task in tasks]
        payload = {
            "patient_id": patient_id,
            "encounter_id": encounter_id,
            "receiving_owner": receiving_owner,
            "summary": summary,
            "tasks": tasks,
        }
        if draft_id is not None:
            UUID(draft_id)
            if reviewed is not True:
                raise ValueError("Review the generated summary, tasks and source records before submission")
            payload.update(draft_id=draft_id, reviewed=True)
        with self.authorised(token, "handover") as (c, actor):
            username = actor["username"]
            if replay(c, handover_id, handover_id, username, "created", payload):
                return handover_id
            require_active(c, patient_id, encounter_id)
            if draft_id is not None:
                draft = c.execute("SELECT * FROM handover_drafts WHERE draft_id=?", (draft_id,)).fetchone()
                if not draft or (draft["patient_id"], draft["encounter_id"]) != (patient_id, encounter_id):
                    raise ValueError("Select a saved draft for this patient and encounter")
                if draft["prepared_by"] != username:
                    raise PermissionError("Only the preparing staff member can review and submit this draft")
                if c.execute("SELECT 1 FROM handovers WHERE source_draft_id=?", (draft_id,)).fetchone():
                    raise ValueError("This draft has already been submitted; prepare a new draft")
                saved_context = json.loads(draft["source_snapshot"])
                context = capture_context(
                    c,
                    patient_id,
                    encounter_id,
                    include_review_links=draft["generator_version"] == GENERATOR_VERSION,
                )
                if source_content(saved_context) != source_content(context):
                    raise ValueError(
                        "Source records changed after capture; prepare a new draft and review it before submitting"
                    )
                context = saved_context
            else:
                context = capture_context(c, patient_id, encounter_id)
            receiver = c.execute(
                "SELECT role,active FROM users WHERE username=?", (receiving_owner,)
            ).fetchone()
            if not receiver or not receiver["active"] or receiver["role"] not in {"admin", "nurse"}:
                raise ValueError("Select an active nurse or administrator as receiver")
            if receiving_owner == username:
                raise ValueError("Select a receiving staff member other than yourself")
            require_no_open_handover(c, encounter_id)
            now = utcnow()
            c.execute(
                "INSERT INTO handovers (handover_id,patient_id,encounter_id,outgoing_owner,receiving_owner,"
                "summary,pending_work,status,created_at,updated_at,context_snapshot,workflow_version,source_draft_id) "
                "VALUES (?,?,?,?,?,?,?,'pending',?,?,?,1,?)",
                (
                    handover_id,
                    patient_id,
                    encounter_id,
                    username,
                    receiving_owner,
                    summary,
                    "\n".join(tasks),
                    now,
                    now,
                    json.dumps(context),
                    draft_id,
                ),
            )
            for position, task in enumerate(tasks):
                c.execute(
                    "INSERT INTO handover_tasks (task_id,handover_id,position,description) VALUES (?,?,?,?)",
                    (
                        str(uuid5(NAMESPACE_URL, f"{handover_id}:task:{position}")),
                        handover_id,
                        position,
                        task,
                    ),
                )
            if draft_id is not None:
                if draft["generator_version"] == GENERATOR_VERSION:
                    c.executemany(
                        "INSERT INTO handover_alert_refs(handover_id,alert_id,captured_revision,purpose) "
                        "VALUES (?,?,?,?)",
                        [
                            (
                                handover_id,
                                a["alert_id"],
                                a["revision"],
                                context["alert_ref_purposes"][a["alert_id"]],
                            )
                            for a in context["alerts"]
                        ],
                    )
                else:
                    attach_legacy_matches(c, legacy_alert_matches(c, handover_id))
            record(self, c, handover_id, handover_id, username, "created", summary, payload)
        return handover_id

    def decide_handover(self, token, handover_id, revision, action, reason, command_id, task_id=None):
        combined = {
            "receive_and_finish": ("acknowledge", "complete"),
            "complete_task_and_finish": ("complete_task", "complete"),
        }
        if action not in {"acknowledge", "complete_task", "complete", "cancel", "reconcile_refs", *combined}:
            raise ValueError("Select a supported handover action")
        reason = text_field(reason, "a decision reason", 500)
        if (action in {"complete_task", "complete_task_and_finish"}) != (task_id is not None):
            raise ValueError("Select a task only when completing an individual task")
        payload = {"revision": revision, "action": action, "reason": reason, "task_id": task_id}
        with self.authorised(token, "handover") as (c, actor):
            username = actor["username"]
            if replay(c, command_id, handover_id, username, action, payload):
                return
            row = c.execute("SELECT * FROM handovers WHERE handover_id=?", (handover_id,)).fetchone()
            if not row or row["workflow_version"] != 1:
                raise ValueError(
                    "Select a handover created by the current workflow; legacy records are read-only"
                )
            if type(revision) is not int or row["revision"] != revision:
                raise ValueError("Handover changed; refresh and review before submitting again")
            if row["status"] in {"completed", "cancelled"}:
                raise ValueError("This handover is already closed")
            first = saved_state(c, handover_id)
            for step in combined.get(action, (action,)):
                before = saved_state(c, handover_id) if step != action else first
                step_id = str(uuid5(UUID(command_id), step)) if action in combined else command_id
                step_payload = (
                    {
                        "parent_command_id": command_id,
                        "action": step,
                        "reason": reason,
                        "task_id": task_id if step == "complete_task" else None,
                        "revision": before["handover"]["revision"],
                    }
                    if action in combined
                    else payload
                )
                self._handover_step(c, before["handover"], actor, step, reason, task_id)
                record(self, c, handover_id, step_id, username, step, reason, step_payload, before)
            if action in combined:
                record(self, c, handover_id, command_id, username, action, reason, payload, first)

    @staticmethod
    def _handover_step(c, handover, actor, action, reason, task_id):
        handover_id = handover["handover_id"]
        status = handover["status"]
        username = actor["username"]
        now = utcnow()
        if action in {"cancel", "reconcile_refs"}:
            owner = handover["outgoing_owner"] if status == "pending" else handover["receiving_owner"]
            if username != owner and actor["role"] != "admin":
                raise PermissionError(
                    "Only the current handover owner or an administrator can cancel or link sources"
                )
            if action == "cancel":
                c.execute(
                    "UPDATE handovers SET status='cancelled',cancelled_at=? WHERE handover_id=?",
                    (now, handover_id),
                )
            else:
                require_active(c, handover["patient_id"], handover["encounter_id"])
                matches = legacy_alert_matches(c, handover_id)
                if not matches:
                    raise ValueError("No verified legacy advisory tasks are available to link")
                attach_legacy_matches(c, matches)
        else:
            if username != handover["receiving_owner"]:
                raise PermissionError(
                    "Only the named receiving staff member can acknowledge or complete work"
                )
            require_active(c, handover["patient_id"], handover["encounter_id"])
            if action == "acknowledge":
                if status != "pending":
                    raise ValueError("Only a pending handover can be acknowledged")
                c.execute(
                    "UPDATE handovers SET status='acknowledged',acknowledged_at=? WHERE handover_id=?",
                    (now, handover_id),
                )
            elif status != "acknowledged":
                raise ValueError("Acknowledge the handover before completing work")
            elif action == "complete_task":
                if any(match["task_id"] == task_id for match in legacy_alert_matches(c, handover_id)):
                    raise ValueError("Link this verified legacy advisory task and review its source")
                changed = c.execute(
                    "UPDATE handover_tasks SET status='completed',completed_by=?,completed_at=?,completion_note=? "
                    "WHERE task_id=? AND handover_id=? AND status='pending' AND NOT EXISTS "
                    "(SELECT 1 FROM handover_alert_refs WHERE legacy_task_id=handover_tasks.task_id)",
                    (username, now, reason, task_id, handover_id),
                ).rowcount
                if changed != 1:
                    raise ValueError(
                        "Select a pending task belonging to this handover; linked reviews use their source"
                    )
            else:
                if legacy_alert_matches(c, handover_id):
                    raise ValueError("Link the verified legacy advisory tasks before closing the handover")
                if c.execute(
                    "SELECT 1 FROM handover_tasks t WHERE handover_id=? AND status='pending' "
                    "AND NOT EXISTS (SELECT 1 FROM handover_alert_refs r WHERE r.legacy_task_id=t.task_id)",
                    (handover_id,),
                ).fetchone():
                    raise ValueError("Complete every pending manual task before closing the handover")
                if any(ref["blocks_completion"] for ref in handover_reference_state(c, handover_id)):
                    raise ValueError(
                        "A required advisory review is outstanding; review its current source before closing"
                    )
                c.execute(
                    "UPDATE handovers SET status='completed',completed_at=? WHERE handover_id=?",
                    (now, handover_id),
                )
        c.execute(
            "UPDATE handovers SET revision=revision+1,updated_at=? WHERE handover_id=?", (now, handover_id)
        )
