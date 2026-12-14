"""Authenticated observation submission and optimistic staff review operations."""

import json
from uuid import UUID, uuid4

from core.events import Event, utcnow
from core.handover_refs import handover_reference_state
from core.review_freshness import (
    alert_review_state,
    displayed_review_context,
    latest_observation,
    require_current_review,
)
from core.risk_workflow import identity
from core.urgency_reference import FEATURES, LABELS

UNITS = {
    "respiratory_rate_bpm": "breaths/min",
    "spo2_pct": "%",
    "systolic_bp_mmhg": "mmHg",
    "heart_rate_bpm": "beats/min",
    "temperature_c": "C",
    "consciousness": "category",
    "supplemental_oxygen": "boolean",
}


def persist_observations(repo, c, actor, snapshot, event_id):
    """Persist one validated submission inside the caller's atomic transaction."""
    UUID(event_id)
    if not isinstance(snapshot, dict) or snapshot.get("synthetic") is not True:
        raise ValueError("A synthetic snapshot is required")
    patient_id, encounter_id = snapshot.get("patient_id"), snapshot.get("encounter_id")
    if not all(isinstance(value, str) and value.strip() for value in (patient_id, encounter_id)):
        raise ValueError("Patient and encounter IDs are required")
    snapshot = dict(snapshot)
    snapshot.pop("age_years", None)
    existing = c.execute(
        "SELECT event_type,payload FROM workflow_events WHERE event_id=?", (event_id,)
    ).fetchone()
    if existing is None:
        encounter = c.execute(
            "SELECT e.status,e.age_years,p.status patient_status FROM encounters e JOIN patients p "
            "ON p.patient_id=e.patient_id WHERE e.encounter_id=? AND e.patient_id=?",
            (encounter_id, patient_id),
        ).fetchone()
        if not encounter or encounter["status"] != "open" or encounter["patient_status"] != "active":
            raise ValueError("Select an active patient with an open encounter; process registration first")
        snapshot["age_years"] = encounter["age_years"]
    elif existing["event_type"] == "observations.submitted":
        # Retries keep the original age, including a missing field on older submissions.
        saved = json.loads(existing["payload"]).get("snapshot")
        if isinstance(saved, dict) and "age_years" in saved:
            snapshot["age_years"] = saved["age_years"]
    event = Event.new(
        patient_id,
        encounter_id,
        "observations.submitted",
        actor["username"],
        {"snapshot": snapshot},
        event_id,
    )
    if not repo.enqueue(c, event):
        return event_id
    # New observations invalidate model review evidence even when later computation
    # abstains. Identical submission replay does not bump the revision.
    c.execute(
        "UPDATE alerts SET revision=revision+1 WHERE status IN ('open','acknowledged') "
        "AND lab_review_kind IS NULL AND event_id IN "
        "(SELECT event_id FROM workflow_events WHERE patient_id=? AND encounter_id=?)",
        (patient_id, encounter_id),
    )
    c.execute(
        "INSERT INTO observation_batches VALUES (?,?,?)",
        (event_id, json.dumps(snapshot, allow_nan=False), actor["username"]),
    )
    metadata = snapshot.get("observation_meta", {})
    for feature in FEATURES:
        value = snapshot.get(feature)
        meta = metadata.get(feature, {}) if isinstance(metadata, dict) else {}
        meta = meta if isinstance(meta, dict) else {}
        status = meta.get("status", "missing")
        status = status if status in {"valid", "invalid", "missing"} else "invalid"
        c.execute(
            "INSERT INTO observations (observation_id,patient_id,encounter_id,kind,value,unit,"
            "observed_at,status,batch_event_id,value_json,available_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                identity(event_id, feature),
                patient_id,
                encounter_id,
                feature,
                value if type(value) in (int, float) else None,
                UNITS[feature],
                str(meta.get("observed_at") or event.received_at),
                status,
                event_id,
                json.dumps(value, allow_nan=False),
                meta.get("available_at"),
            ),
        )
    repo.audit(c, actor["username"], "submit_observations", "Synthetic snapshot persisted", event=event)
    return event_id


def review_command_replayed(c, command_id, alert_id, actor, action, payload):
    previous = c.execute("SELECT * FROM alert_review_commands WHERE command_id=?", (command_id,)).fetchone()
    if not previous:
        return False
    if (
        previous["alert_id"] != alert_id
        or previous["actor"] != actor
        or previous["action"] != action
        or json.loads(previous["command_payload"]) != payload
    ):
        raise ValueError("Review command ID reused with different content")
    return True


def record_review_command(c, command_id, actor, action, payload, before, event):
    fields = ("owner", "status", "revision", "urgency", "staff_urgency", "acknowledged_by", "acknowledged_at")
    after = c.execute("SELECT * FROM alerts WHERE alert_id=?", (before["alert_id"],)).fetchone()
    evidence = {
        "patient_id": event.patient_id,
        "encounter_id": event.encounter_id,
        "event_id": event.event_id,
        "correlation_id": event.correlation_id,
    }
    if before["lab_review_kind"]:
        evidence.update(lab_result_id=before["lab_result_id"], lab_review_kind=before["lab_review_kind"])
    else:
        latest = latest_observation(c, event.patient_id, event.encounter_id)
        evidence.update(
            trigger_prediction_id=event.payload.get("prediction_id"),
            reviewed_prediction_id=before["prediction_id"],
            reviewed_observation_id=before["current_observation_id"],
            latest_observation_id=latest["event_id"] if latest else None,
            trigger_forecast_id=before["forecast_prediction_id"],
        )
    if before["forecast_prediction_id"]:
        forecast = c.execute(
            "SELECT f.forecast_prediction_id,f.source_event_id,f.prediction_status FROM forecast_predictions f "
            "JOIN workflow_events s ON s.event_id=f.source_event_id "
            "JOIN forecast_predictions trigger ON trigger.forecast_prediction_id=? "
            "AND f.endpoint_version=trigger.endpoint_version AND f.horizon_minutes=trigger.horizon_minutes "
            "WHERE s.patient_id=? AND s.encounter_id=? ORDER BY s.sequence DESC LIMIT 1",
            (before["forecast_prediction_id"], event.patient_id, event.encounter_id),
        ).fetchone()
        evidence["latest_forecast"] = dict(forecast) if forecast else None
    c.execute(
        "INSERT INTO alert_review_commands (command_id,alert_id,actor,actor_role,action,recorded_at,"
        "command_payload,previous_state,new_state,evidence) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            command_id,
            before["alert_id"],
            actor["username"],
            actor["role"],
            action,
            utcnow(),
            json.dumps(payload),
            json.dumps({k: before[k] for k in fields}),
            json.dumps({k: after[k] for k in fields}),
            json.dumps(evidence),
        ),
    )


def take_review_ownership(c, repo, alert_id, username, event):
    c.execute(
        "UPDATE alerts SET status='acknowledged',owner=?,acknowledged_by=?,"
        "acknowledged_at=?,revision=revision+1 WHERE alert_id=?",
        (username, username, utcnow(), alert_id),
    )
    repo.audit(c, username, "acknowledge_alert", alert_id, event=event)


class WorkflowServices:
    def submit_observations(self, token, snapshot, event_id):
        with self.authorised(token, "observe") as (c, actor):
            if (
                isinstance(snapshot, dict)
                and isinstance(snapshot.get("encounter_id"), str)
                and c.execute(
                    "SELECT 1 FROM simulation_runs WHERE encounter_id=?", (snapshot.get("encounter_id"),)
                ).fetchone()
            ):
                raise ValueError("This encounter belongs to a simulation; use a separate manual encounter")
            return persist_observations(self.repo, c, actor, snapshot, event_id)

    def acknowledge_alert(self, token, alert_id, expected_revision):
        with self.authorised(token, "review_alert") as (c, actor):
            row = c.execute("SELECT * FROM alerts WHERE alert_id=?", (alert_id,)).fetchone()
            if row and row["status"] == "acknowledged" and row["owner"] == actor["username"]:
                if row["forecast_prediction_id"] is None and row["lab_review_kind"] is None:
                    require_current_review(alert_review_state(c, row))
                return  # Identical acknowledgement replay is a no-op.
            if not row or row["status"] != "open" or row["revision"] != expected_revision:
                raise ValueError("Alert changed; refresh before acknowledging")
            if row["forecast_prediction_id"] is None and row["lab_review_kind"] is None:
                require_current_review(alert_review_state(c, row))
            event = self.repo.event(
                c.execute("SELECT * FROM workflow_events WHERE event_id=?", (row["event_id"],)).fetchone()
            )
            take_review_ownership(c, self.repo, alert_id, actor["username"], event)
            record_review_command(
                c, str(uuid4()), actor, "acknowledge", {"expected_revision": expected_revision}, row, event
            )

    def decide_alert(
        self,
        token,
        alert_id,
        expected_revision,
        decision,
        urgency,
        reason,
        decision_id,
        claim_if_open=False,
        expected_context=None,
    ):
        UUID(decision_id)
        if type(claim_if_open) is not bool:
            raise ValueError("Choose explicitly whether to take ownership")
        if (
            decision not in {"confirmed", "overridden", "rejected"}
            or not isinstance(reason, str)
            or not reason.strip()
        ):
            raise ValueError("A supported decision and review reason are required")
        payload = {
            "expected_revision": expected_revision,
            "decision": decision,
            "urgency": urgency,
            "reason": reason.strip(),
            "claim_if_open": claim_if_open,
        }
        if expected_context is not None:
            payload["expected_context"] = expected_context
        with self.authorised(token, "review_alert") as (c, actor):
            if review_command_replayed(c, decision_id, alert_id, actor["username"], "decide", payload):
                return
            # Legacy decisions predate the command receipt and can only replay their saved fields.
            existing = c.execute(
                "SELECT * FROM staff_decisions WHERE decision_id=?", (decision_id,)
            ).fetchone()
            if existing:
                if (
                    (
                        existing["alert_id"],
                        existing["actor"],
                        existing["decision"],
                        existing["new_value"],
                        existing["reason"],
                    )
                    != (alert_id, actor["username"], decision, urgency, reason.strip())
                    or claim_if_open
                    or expected_context is not None
                ):
                    raise ValueError("Decision ID reused with different content")
                return
            row = c.execute("SELECT * FROM alerts WHERE alert_id=?", (alert_id,)).fetchone()
            if not row or row["revision"] != expected_revision:
                raise ValueError("Acknowledge ownership and refresh before deciding")
            if row["lab_review_kind"] == "recollection":
                raise ValueError("Complete recollection or cancel the request in Laboratory")
            state = (
                alert_review_state(c, row)
                if row["forecast_prediction_id"] is None and row["lab_review_kind"] is None
                else None
            )
            owned = row["status"] == "acknowledged" and row["owner"] == actor["username"]
            claim = claim_if_open and row["status"] == "open" and row["owner"] is None
            close_superseded = (
                row["status"] == "open"
                and row["owner"] is None
                and state
                and state["review_freshness"] == "superseded"
                and decision == "rejected"
            )
            if not (owned or claim or close_superseded):
                raise ValueError("Acknowledge ownership and refresh before deciding")
            if state and (decision != "rejected" or (claim and not close_superseded)):
                require_current_review(state)
            if row["kind"] == "review":
                if decision != "rejected" or urgency is not None:
                    raise ValueError(
                        "Review requests cannot be confirmed as a current urgency; record a review and close without priority"
                    )
            elif decision == "confirmed" and urgency != row["urgency"]:
                raise ValueError("Confirmation must preserve the advisory priority")
            elif decision == "overridden" and (urgency not in LABELS or urgency == row["urgency"]):
                raise ValueError("Override requires a different explicit staff priority")
            elif decision == "rejected" and urgency is not None:
                raise ValueError("Closing a recommendation does not assign urgency")
            event = self.repo.event(
                c.execute("SELECT * FROM workflow_events WHERE event_id=?", (row["event_id"],)).fetchone()
            )
            if expected_context is not None and row["lab_review_kind"]:
                raise ValueError("Laboratory review uses the verified result as its evidence")
            if expected_context is not None and expected_context != displayed_review_context(
                c, event.patient_id, event.encounter_id
            ):
                raise ValueError("Displayed review evidence changed; refresh before deciding")
            if claim:
                take_review_ownership(c, self.repo, alert_id, actor["username"], event)
            c.execute(
                "INSERT INTO staff_decisions (decision_id,event_id,actor,reason,decision,previous_value,"
                "new_value,created_at,alert_id) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    decision_id,
                    row["event_id"],
                    actor["username"],
                    reason.strip(),
                    decision,
                    row["urgency"],
                    urgency,
                    utcnow(),
                    alert_id,
                ),
            )
            c.execute(
                "UPDATE alerts SET status='resolved',staff_urgency=?,revision=revision+1 WHERE alert_id=?",
                (urgency, alert_id),
            )
            record_review_command(c, decision_id, actor, "decide", payload, row, event)
            self.repo.audit(c, actor["username"], "alert_" + decision, reason.strip(), event=event)

    def transfer_alert(
        self, token, alert_id, expected_revision, handover_id, receiving_owner, reason, command_id
    ):
        UUID(command_id)
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
            raise ValueError("Enter a transfer reason of 1 to 500 characters")
        payload = {
            "expected_revision": expected_revision,
            "handover_id": handover_id,
            "receiving_owner": receiving_owner,
            "reason": reason.strip(),
        }
        with self.authorised(token, "review_alert") as (c, actor):
            username = actor["username"]
            if review_command_replayed(c, command_id, alert_id, username, "transfer", payload):
                return
            if c.execute("SELECT 1 FROM staff_decisions WHERE decision_id=?", (command_id,)).fetchone():
                raise ValueError("Review command ID reused with different content")
            row = c.execute("SELECT * FROM alerts WHERE alert_id=?", (alert_id,)).fetchone()
            if not row or row["revision"] != expected_revision or row["status"] != "acknowledged":
                raise ValueError("Review changed; refresh before transferring ownership")
            if row["owner"] != username:
                raise PermissionError("Only the current review owner can transfer it")
            event = self.repo.event(
                c.execute("SELECT * FROM workflow_events WHERE event_id=?", (row["event_id"],)).fetchone()
            )
            handover = c.execute(
                "SELECT h.handover_id FROM handovers h JOIN users u ON u.username=h.receiving_owner "
                "WHERE h.handover_id=? AND h.status='acknowledged' AND h.outgoing_owner=? "
                "AND h.receiving_owner=? AND h.patient_id=? AND h.encounter_id=? "
                "AND u.active=1 AND u.role IN ('nurse','admin')",
                (handover_id, username, receiving_owner, event.patient_id, event.encounter_id),
            ).fetchone()
            if not handover or not any(
                alert_id in (ref["alert_id"], ref["effective_alert_id"])
                for ref in handover_reference_state(c, handover_id)
            ):
                raise ValueError("Select the linked review and named active receiver of an accepted handover")
            c.execute(
                "UPDATE alerts SET owner=?,revision=revision+1 WHERE alert_id=?", (receiving_owner, alert_id)
            )
            record_review_command(c, command_id, actor, "transfer", payload, row, event)
            self.repo.audit(
                c,
                username,
                "transfer_alert",
                f"{alert_id}: {username} to {receiving_owner}. {reason.strip()}",
                event=event,
            )
