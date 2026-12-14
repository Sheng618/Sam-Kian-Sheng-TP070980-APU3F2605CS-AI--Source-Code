"""Authenticated scheduling decisions with optimistic revisions and exact command replay."""

import json
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from core.events import Event, utcnow
from core.review_freshness import review_observations
from core.risk_workflow import identity
from core.scheduling import (
    PRIORITIES,
    RESOURCES,
    canonical_slot,
    confirmed_bookings,
    history,
    parse_slot,
    require_active,
    saved_schedule_request,
    slot_conflict,
    valid_review_source,
    validate_priority,
    validate_reason,
)


def appointment(c, appointment_id, revision):
    row = c.execute("SELECT * FROM appointments WHERE appointment_id=?", (appointment_id,)).fetchone()
    if not row or row["request_event_id"] is None:
        raise ValueError("Select an appointment created by the scheduling workflow")
    if type(revision) is not int or row["revision"] != revision:
        raise ValueError("Appointment changed; refresh and review before submitting again")
    return row


def replay(c, command_id, appointment_id, actor, action, payload):
    UUID(command_id)
    row = c.execute("SELECT * FROM schedule_history WHERE history_id=?", (command_id,)).fetchone()
    if row:
        if (
            row["appointment_id"] != appointment_id
            or row["actor"] != actor
            or row["action"] != action
            or json.loads(row["command_payload"] or "null") != payload
        ):
            raise ValueError("Scheduling command ID reused with different content")
        return True
    return False


def record_decision(service, c, before, command_id, actor, action, reason, now, payload):
    after = c.execute(
        "SELECT * FROM appointments WHERE appointment_id=?", (before["appointment_id"],)
    ).fetchone()
    history(c, after, command_id, actor, action, reason, now, previous=before, payload=payload)
    source = c.execute(
        "SELECT * FROM workflow_events WHERE event_id=?", (before["request_event_id"],)
    ).fetchone()
    service.repo.audit(c, actor, action, reason, event=service.repo.event(source))


def check_source_alert(c, row, alert_id, priority):
    if alert_id is None:
        return
    source = c.execute(
        "SELECT a.*,e.patient_id,e.encounter_id FROM alerts a JOIN workflow_events e "
        "ON e.event_id=a.event_id WHERE a.alert_id=?",
        (alert_id,),
    ).fetchone()
    if (
        not source
        or source["kind"] != "urgency"
        or source["status"] != "resolved"
        or source["staff_urgency"] != PRIORITIES[priority]
        or source["patient_id"] != row["patient_id"]
        or source["encounter_id"] != row["encounter_id"]
    ):
        raise ValueError("Priority source must be a matching resolved staff urgency decision")


def persist_request(service, c, actor, event):
    """Commit the request, pending appointment and history together; replay has no effects."""
    if c.execute("SELECT 1 FROM workflow_events WHERE event_id=?", (event.event_id,)).fetchone():
        service.repo.enqueue(c, event)
        return False
    require_active(c, event.patient_id, event.encounter_id)
    payload = event.payload
    start, now = parse_slot(payload["requested_slot"]), datetime.fromisoformat(event.received_at)
    if not now < start <= now + timedelta(days=30):
        raise ValueError("Requested slot must be in the future and within the next 30 days")
    service.repo.enqueue(c, event)
    c.execute(
        "INSERT INTO appointments (appointment_id,patient_id,encounter_id,resource,slot,status,"
        "priority,request_event_id,requested_slot,requested_by,requested_at,request_reason,updated_at,"
        "is_simulation) VALUES (?,?,?,?,?,'pending',?,?,?,?,?,?,?,"
        "EXISTS(SELECT 1 FROM simulation_runs WHERE encounter_id=?))",
        (
            event.event_id,
            event.patient_id,
            event.encounter_id,
            payload["resource"],
            payload["requested_slot"],
            payload["priority"],
            event.event_id,
            payload["requested_slot"],
            actor["username"],
            event.received_at,
            payload["reason"],
            event.received_at,
            event.encounter_id,
        ),
    )
    row = c.execute("SELECT * FROM appointments WHERE appointment_id=?", (event.event_id,)).fetchone()
    history(
        c,
        row,
        identity(event.event_id, "schedule:requested"),
        actor["username"],
        "schedule_requested",
        payload["reason"],
        event.received_at,
    )
    service.repo.audit(c, actor["username"], "schedule_requested", payload["reason"], event=event)
    return True


class ScheduleServices:
    def request_appointment(
        self, token, patient_id, encounter_id, resource, slot, priority, reason, event_id
    ):
        UUID(event_id)
        if not isinstance(resource, str) or resource not in RESOURCES:
            raise ValueError("Select a supported simulated resource")
        slot = canonical_slot(slot)
        validate_priority(priority)
        reason = validate_reason(reason)
        with self.authorised(token, "schedule") as (c, actor):
            event = Event.new(
                patient_id,
                encounter_id,
                "schedule.requested",
                actor["username"],
                {
                    "resource": resource,
                    "requested_slot": slot,
                    "priority": priority,
                    "reason": reason,
                    "synthetic": True,
                },
                event_id,
            )
            persist_request(self, c, actor, event)
        return event_id

    def request_review_appointment(
        self,
        token,
        alert_id,
        expected_revision,
        resource,
        slot,
        reason,
        event_id,
        acknowledged_observation_id=None,
    ):
        """A staff-selected follow-up to a saved urgency decision, never a raw model booking."""
        UUID(event_id)
        if not isinstance(resource, str) or resource not in RESOURCES:
            raise ValueError("Select a supported simulated resource")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("A displayed alert revision is required")
        if acknowledged_observation_id is not None:
            UUID(acknowledged_observation_id)
        slot, reason = canonical_slot(slot), validate_reason(reason)
        with self.authorised(token, "schedule") as (c, actor):
            saved = saved_schedule_request(c, event_id)
            if saved:
                if (
                    saved["source_alert_id"] != alert_id
                    or saved["source_alert_revision"] != expected_revision
                    or saved["acknowledged_observation_id"] != acknowledged_observation_id
                ):
                    raise ValueError("Event ID reused with different content")
                # Reconstruct the original source snapshot, even after closure or cancellation.
                previous_event = self.repo.event(
                    c.execute("SELECT * FROM workflow_events WHERE event_id=?", (event_id,)).fetchone()
                )
                payload = {
                    **previous_event.payload,
                    "resource": resource,
                    "requested_slot": slot,
                    "reason": reason,
                }
                event = replace(previous_event, source_agent=actor["username"], payload=payload)
                self.repo.enqueue(c, event)
                return event_id
            source = c.execute(
                "SELECT a.*,e.patient_id,e.encounter_id,e.correlation_id FROM alerts a "
                "JOIN workflow_events e ON e.event_id=a.event_id WHERE a.alert_id=?",
                (alert_id,),
            ).fetchone()
            scheduler = actor["role"] == "scheduler"
            source_error = "Select a resolved staff review available for scheduling"
            stale_error = "Alert changed; refresh and review before arranging an appointment"
            if not source:
                raise ValueError(source_error if scheduler else stale_error)
            if not scheduler and source["revision"] != expected_revision:
                raise ValueError(stale_error)
            decision = c.execute("SELECT * FROM staff_decisions WHERE alert_id=?", (alert_id,)).fetchone()
            if (
                source["kind"] != "urgency"
                or source["status"] != "resolved"
                or source["staff_urgency"] not in PRIORITIES
                or not decision
                or decision["decision"] not in {"confirmed", "overridden"}
                or decision["new_value"] != source["staff_urgency"]
                or decision["event_id"] != source["event_id"]
            ):
                if scheduler:
                    raise ValueError(source_error)
                raise ValueError(
                    "A resolved urgency alert with a confirmed or overridden staff priority is required"
                )
            if source["revision"] != expected_revision:
                raise ValueError(stale_error)
            observations = review_observations(
                c, source["patient_id"], source["encounter_id"], source["current_observation_id"]
            )
            latest_id = observations["latest_observation_id"]
            historical = latest_id is not None and latest_id != source["current_observation_id"]
            if historical and (
                not source["current_observation_id"]
                or not valid_review_source(decision["created_at"], observations["next_observation_at"])
            ):
                raise ValueError("The source decision no longer qualifies; select a fresh staff review")
            if acknowledged_observation_id != (latest_id if historical else None):
                raise ValueError(
                    "Newer observations require acknowledgement; refresh before arranging an appointment"
                )
            existing = c.execute(
                "SELECT a.appointment_id FROM appointment_review_links l JOIN appointments a "
                "ON a.appointment_id=l.appointment_id WHERE l.source_alert_id=? AND a.status<>'cancelled'",
                (alert_id,),
            ).fetchone()
            if existing:
                raise ValueError(
                    "This reviewed alert already has a linked appointment; inspect it or cancel before replacing"
                )
            review_source = {
                "alert_id": alert_id,
                "decision_id": decision["decision_id"],
                "alert_revision": expected_revision,
                "staff_urgency": source["staff_urgency"],
            }
            if historical:
                review_source["acknowledged_observation_id"] = acknowledged_observation_id
            event = Event.new(
                source["patient_id"],
                source["encounter_id"],
                "schedule.requested",
                actor["username"],
                {
                    "resource": resource,
                    "requested_slot": slot,
                    "priority": PRIORITIES.index(source["staff_urgency"]),
                    "reason": reason,
                    "synthetic": True,
                    "review_source": review_source,
                },
                event_id,
                source["correlation_id"],
            )
            event = replace(event, causation_id=source["event_id"])
            if not persist_request(self, c, actor, event):
                raise ValueError("Event ID reused with different content")
            c.execute(
                "INSERT INTO appointment_review_links "
                "(appointment_id,source_alert_id,source_decision_id,source_alert_revision,reviewed_priority,"
                "linked_by,linked_at,acknowledged_observation_id) VALUES (?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    alert_id,
                    decision["decision_id"],
                    expected_revision,
                    source["staff_urgency"],
                    actor["username"],
                    event.received_at,
                    acknowledged_observation_id,
                ),
            )
            source_reason = f"Alert {alert_id}; staff decision {decision['decision_id']}"
            if historical:
                source_reason += f"; newer observation {acknowledged_observation_id} acknowledged"
            self.repo.audit(
                c,
                actor["username"],
                "arrange_review_appointment",
                f"{source_reason}; {reason}",
                event=event,
            )
        return event_id

    def decide_appointment(self, token, appointment_id, revision, action, reason, command_id):
        if action not in {"confirm", "cancel", "complete"}:
            raise ValueError("Select confirm, cancel or complete")
        reason = validate_reason(reason)
        payload = {"revision": revision, "action": action, "reason": reason}
        with self.authorised(token, "schedule") as (c, actor):
            if replay(c, command_id, appointment_id, actor["username"], action, payload):
                return appointment_id
            row = appointment(c, appointment_id, revision)
            now = utcnow()
            if action == "confirm":
                if row["status"] != "proposed":
                    raise ValueError("Only a proposed appointment can be confirmed")
                require_active(c, row["patient_id"], row["encounter_id"])
                if c.execute(
                    "SELECT 1 FROM schedule_priority_proposals WHERE appointment_id=? AND status='pending'",
                    (appointment_id,),
                ).fetchone():
                    raise ValueError("Review the pending priority proposal before confirming the booking")
                if parse_slot(row["slot"]) <= datetime.fromisoformat(now):
                    raise ValueError("Proposed slot has passed; cancel and request a new appointment")
                conflict = slot_conflict(
                    confirmed_bookings(c, row["is_simulation"]),
                    row["resource"],
                    row["patient_id"],
                    row["slot"],
                    appointment_id,
                )
                if conflict:
                    raise ValueError(conflict + "; cancel this proposal and request another slot")
                status, owner = "confirmed", actor["username"]
            elif action == "cancel":
                if row["status"] not in {"pending", "proposed", "unavailable", "confirmed"}:
                    raise ValueError("Only an unfinished appointment can be cancelled")
                status, owner = "cancelled", row["owner"]
            else:
                if row["status"] != "confirmed":
                    raise ValueError("Only a confirmed appointment can be completed")
                if parse_slot(row["slot"]) + timedelta(minutes=30) > datetime.fromisoformat(now):
                    raise ValueError("The simulated slot must finish before recording completion")
                status, owner = "completed", row["owner"]
            c.execute(
                "UPDATE appointments SET status=?,owner=?,updated_at=?,revision=revision+1 WHERE appointment_id=?",
                (status, owner, now, appointment_id),
            )
            if action in {"cancel", "complete"}:
                c.execute(
                    "UPDATE schedule_priority_proposals SET status='superseded',decided_by=?,decided_at=? "
                    "WHERE appointment_id=? AND status='pending'",
                    (actor["username"], now, appointment_id),
                )
            record_decision(self, c, row, command_id, actor["username"], action, reason, now, payload)
        return appointment_id

    def propose_schedule_priority(
        self, token, appointment_id, revision, priority, reason, proposal_id, source_alert_id=None
    ):
        validate_priority(priority)
        reason = validate_reason(reason)
        payload = {
            "revision": revision,
            "priority": priority,
            "reason": reason,
            "source_alert_id": source_alert_id,
        }
        with self.authorised(token, "schedule") as (c, actor):
            if replay(c, proposal_id, appointment_id, actor["username"], "priority_proposed", payload):
                return proposal_id
            row = appointment(c, appointment_id, revision)
            if row["status"] not in {"proposed", "confirmed"}:
                raise ValueError("Priority proposals require a proposed or confirmed appointment")
            require_active(c, row["patient_id"], row["encounter_id"])
            if row["priority"] == priority:
                raise ValueError("Select a different queue priority")
            if c.execute(
                "SELECT 1 FROM schedule_priority_proposals WHERE appointment_id=? AND status='pending'",
                (appointment_id,),
            ).fetchone():
                raise ValueError("Review the existing priority proposal first")
            check_source_alert(c, row, source_alert_id, priority)
            now = utcnow()
            c.execute(
                "INSERT INTO schedule_priority_proposals (proposal_id,appointment_id,base_revision,"
                "previous_priority,proposed_priority,reason,proposed_by,source_alert_id,created_at,status) "
                "VALUES (?,?,?,?,?,?,?,?,?,'pending')",
                (
                    proposal_id,
                    appointment_id,
                    revision + 1,
                    row["priority"],
                    priority,
                    reason,
                    actor["username"],
                    source_alert_id,
                    now,
                ),
            )
            c.execute(
                "UPDATE appointments SET revision=revision+1,updated_at=? WHERE appointment_id=?",
                (now, appointment_id),
            )
            record_decision(
                self, c, row, proposal_id, actor["username"], "priority_proposed", reason, now, payload
            )
        return proposal_id

    def decide_schedule_priority(self, token, proposal_id, revision, approve, reason, command_id):
        if type(approve) is not bool:
            raise ValueError("An explicit approve or reject decision is required")
        reason = validate_reason(reason)
        action = "priority_approved" if approve else "priority_rejected"
        payload = {"proposal_id": proposal_id, "revision": revision, "approve": approve, "reason": reason}
        with self.authorised(token, "schedule") as (c, actor):
            proposal = c.execute(
                "SELECT * FROM schedule_priority_proposals WHERE proposal_id=?", (proposal_id,)
            ).fetchone()
            if not proposal:
                raise ValueError("Select an existing priority proposal")
            appointment_id = proposal["appointment_id"]
            if replay(c, command_id, appointment_id, actor["username"], action, payload):
                return appointment_id
            row = appointment(c, appointment_id, revision)
            if (
                proposal["status"] != "pending"
                or proposal["base_revision"] != revision
                or row["priority"] != proposal["previous_priority"]
                or row["status"] not in {"proposed", "confirmed"}
            ):
                raise ValueError("Priority proposal is no longer current; refresh and review")
            if approve:
                require_active(c, row["patient_id"], row["encounter_id"])
                check_source_alert(c, row, proposal["source_alert_id"], proposal["proposed_priority"])
            now = utcnow()
            priority = proposal["proposed_priority"] if approve else row["priority"]
            c.execute(
                "UPDATE appointments SET priority=?,revision=revision+1,updated_at=? WHERE appointment_id=?",
                (priority, now, appointment_id),
            )
            c.execute(
                "UPDATE schedule_priority_proposals SET status=?,decided_by=?,decided_at=? WHERE proposal_id=?",
                ("approved" if approve else "rejected", actor["username"], now, proposal_id),
            )
            record_decision(self, c, row, command_id, actor["username"], action, reason, now, payload)
        return appointment_id
