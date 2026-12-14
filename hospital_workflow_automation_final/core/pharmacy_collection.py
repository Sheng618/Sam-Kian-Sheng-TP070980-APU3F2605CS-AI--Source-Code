"""Atomic staff actions for synthetic collection status, independent of stock lookups."""

import json
from uuid import UUID

from core.events import utcnow
from core.pharmacy_workflow import INVENTORY
from core.scheduling import require_active, validate_reason


def reference(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        raise ValueError(f"Enter a synthetic {label} of 1 to 120 characters")
    return value.strip()


def replay(c, command_id, collection_id, actor, action, payload):
    UUID(command_id)
    previous = c.execute(
        "SELECT * FROM pharmacy_collection_history WHERE command_id=?", (command_id,)
    ).fetchone()
    if previous:
        if (
            previous["collection_id"] != collection_id
            or previous["actor"] != actor
            or previous["action"] != action
            or json.loads(previous["command_payload"]) != payload
        ):
            raise ValueError("Pharmacy collection command ID reused with different content")
        return True
    return False


def record(service, c, collection_id, command_id, actor, action, reason, payload, before=None):
    current = dict(
        c.execute("SELECT * FROM pharmacy_collections WHERE collection_id=?", (collection_id,)).fetchone()
    )
    c.execute(
        "INSERT INTO pharmacy_collection_history(command_id,collection_id,actor,action,reason,recorded_at,"
        "previous_state,new_state,command_payload) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            command_id,
            collection_id,
            actor,
            action,
            reason,
            current["updated_at"],
            json.dumps(before) if before else None,
            json.dumps(current),
            json.dumps(payload),
        ),
    )
    service.repo.audit(c, actor, "pharmacy_collection_" + action, f"Collection {collection_id}: {reason}")


class PharmacyCollectionServices:
    def create_pharmacy_collection(
        self,
        token,
        patient_id,
        encounter_id,
        medication_code,
        quantity,
        authorisation_reference,
        authorised,
        collection_id,
    ):
        UUID(collection_id)
        if authorised is not True:
            raise ValueError("Confirm staff authorisation for this synthetic collection request")
        if not isinstance(medication_code, str) or medication_code not in INVENTORY:
            raise ValueError("Select a fictional MED-DEMO-A, MED-DEMO-B or MED-DEMO-C item")
        if type(quantity) is not int or not 1 <= quantity <= 1000:
            raise ValueError("Enter a whole number of units from 1 to 1000")
        authorisation_reference = reference(authorisation_reference, "authorisation reference")
        payload = {
            "patient_id": patient_id,
            "encounter_id": encounter_id,
            "medication_code": medication_code,
            "quantity": quantity,
            "authorisation_reference": authorisation_reference,
            "authorised": True,
        }
        with self.authorised(token, "request_pharmacy_collection") as (c, actor):
            username = actor["username"]
            if replay(c, collection_id, collection_id, username, "requested", payload):
                return collection_id
            require_active(c, patient_id, encounter_id)
            if c.execute(
                "SELECT 1 FROM pharmacy_collections WHERE encounter_id=? AND authorisation_reference=?",
                (encounter_id, authorisation_reference),
            ).fetchone():
                raise ValueError(
                    "Authorisation reference already has a collection request for this encounter"
                )
            now = utcnow()
            c.execute(
                "INSERT INTO pharmacy_collections(collection_id,patient_id,encounter_id,medication_code,quantity,"
                "authorisation_reference,authorised,requested_by,requested_at,status,updated_at) "
                "VALUES (?,?,?,?,?,?,1,?,?,'requested',?)",
                (
                    collection_id,
                    patient_id,
                    encounter_id,
                    medication_code,
                    quantity,
                    authorisation_reference,
                    username,
                    now,
                    now,
                ),
            )
            record(
                self,
                c,
                collection_id,
                collection_id,
                username,
                "requested",
                "Staff confirmed a synthetic authorisation reference",
                payload,
            )
        return collection_id

    def decide_pharmacy_collection(
        self, token, collection_id, revision, action, reason, command_id, collector_reference=None
    ):
        if type(revision) is not int or revision < 1:
            raise ValueError("Enter a positive whole-number collection revision")
        if action not in {"prepare", "ready", "collect", "cancel"}:
            raise ValueError("Select a supported pharmacy collection action")
        reason = validate_reason(reason)
        if action == "collect":
            collector_reference = reference(collector_reference, "collector reference")
        elif collector_reference is not None:
            raise ValueError("Enter a collector reference only when confirming collection")
        payload = {
            "revision": revision,
            "action": action,
            "reason": reason,
            "collector_reference": collector_reference,
        }
        permission = "request_pharmacy_collection" if action == "cancel" else "manage_pharmacy_collection"
        with self.authorised(token, permission) as (c, actor):
            username = actor["username"]
            if replay(c, command_id, collection_id, username, action, payload):
                return collection_id
            row = c.execute(
                "SELECT * FROM pharmacy_collections WHERE collection_id=?", (collection_id,)
            ).fetchone()
            if not row:
                raise ValueError("Select a saved pharmacy collection request")
            if type(revision) is not int or revision != row["revision"]:
                raise ValueError("Pharmacy collection changed; refresh and review before submitting again")
            if row["status"] in {"collected", "cancelled"}:
                raise ValueError("This pharmacy collection is already closed")
            before = dict(row)
            now = utcnow()
            if action == "cancel":
                if actor["role"] == "nurse" and (
                    username != row["requested_by"] or row["status"] != "requested"
                ):
                    raise PermissionError("Nurses can cancel only their own unprepared collection requests")
                c.execute(
                    "UPDATE pharmacy_collections SET status='cancelled',cancelled_by=?,cancelled_at=? "
                    "WHERE collection_id=?",
                    (username, now, collection_id),
                )
            else:
                require_active(c, row["patient_id"], row["encounter_id"])
                expected, target = {
                    "prepare": ("requested", "preparing"),
                    "ready": ("preparing", "ready"),
                    "collect": ("ready", "collected"),
                }[action]
                if row["status"] != expected:
                    raise ValueError(f"Only a {expected} collection request can move to {target}")
                # Column names are fixed locally, never supplied by a command.
                prefix = {"prepare": "prepared", "ready": "ready", "collect": "collected"}[action]
                c.execute(
                    f"UPDATE pharmacy_collections SET status=?,{prefix}_by=?,{prefix}_at=?,collector_reference=? "
                    "WHERE collection_id=?",
                    (target, username, now, collector_reference, collection_id),
                )
            c.execute(
                "UPDATE pharmacy_collections SET revision=revision+1,updated_at=? WHERE collection_id=?",
                (now, collection_id),
            )
            record(self, c, collection_id, command_id, username, action, reason, payload, before)
        return collection_id
