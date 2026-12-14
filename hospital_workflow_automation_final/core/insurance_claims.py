"""Staff-recorded synthetic claims; no insurer, payment or clinical mutation."""

import json
from uuid import UUID

from core.events import utcnow
from core.scheduling import require_active, validate_reason

MAX_AMOUNT_SEN = 9007199254740991
TERMINAL = frozenset({"approved", "rejected", "cancelled"})


def validate_reference(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 120:
        raise ValueError("Enter a fictional claim reference of 1 to 120 characters")
    return value.strip()


def replay(c, command_id, claim_id, actor, action, payload):
    UUID(command_id)
    previous = c.execute("SELECT * FROM insurance_claim_history WHERE command_id=?", (command_id,)).fetchone()
    if previous:
        if (
            previous["claim_id"] != claim_id
            or previous["actor"] != actor
            or previous["action"] != action
            or json.loads(previous["command_payload"]) != payload
        ):
            raise ValueError("Insurance claim command ID reused with different content or actor")
        return True
    return False


def record(service, c, claim_id, command_id, actor, action, reason, payload, before=None):
    current = dict(c.execute("SELECT * FROM insurance_claims WHERE claim_id=?", (claim_id,)).fetchone())
    c.execute(
        "INSERT INTO insurance_claim_history(command_id,claim_id,actor,action,reason,recorded_at,"
        "previous_state,new_state,command_payload) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            command_id,
            claim_id,
            actor,
            action,
            reason,
            current["updated_at"],
            json.dumps(before) if before else None,
            json.dumps(current),
            json.dumps(payload),
        ),
    )
    service.repo.audit(c, actor, "insurance_claim_" + action, f"Claim {claim_id}: {reason}")


class InsuranceClaimServices:
    def create_insurance_claim(
        self,
        token,
        patient_id,
        encounter_id,
        eligibility_request_id,
        claim_reference,
        amount_sen,
        purpose,
        confirmed,
        claim_id,
    ):
        UUID(claim_id)
        if confirmed is not True:
            raise ValueError("Confirm staff review of this synthetic claim")
        if type(amount_sen) is not int or not 1 <= amount_sen <= MAX_AMOUNT_SEN:
            raise ValueError("Enter a positive whole-sen MYR amount within the safe integer range")
        reference = validate_reference(claim_reference)
        saved_purpose = validate_reason(purpose)
        payload = {
            "patient_id": patient_id,
            "encounter_id": encounter_id,
            "eligibility_request_id": eligibility_request_id,
            "claim_reference": claim_reference,
            "amount_sen": amount_sen,
            "purpose": purpose,
            "confirmed": True,
        }
        with self.authorised(token, "request_insurance_claim") as (c, actor):
            username = actor["username"]
            if replay(c, claim_id, claim_id, username, "requested", payload):
                return claim_id
            require_active(c, patient_id, encounter_id)
            check = c.execute(
                "SELECT * FROM insurance_checks WHERE request_id=? AND patient_id=? AND encounter_id=?",
                (eligibility_request_id, patient_id, encounter_id),
            ).fetchone()
            if (
                not check
                or check["status"] not in {"eligible", "ineligible", "unknown", "failed"}
                or not check["completed_at"]
            ):
                raise ValueError("Select a completed eligibility check for the same patient and encounter")
            if any(
                r["claim_reference"].casefold() == reference.casefold()
                for r in c.execute(
                    "SELECT claim_reference FROM insurance_claims WHERE encounter_id=?", (encounter_id,)
                )
            ):
                raise ValueError("Claim reference already has a record for this encounter")
            now = utcnow()
            c.execute(
                "INSERT INTO insurance_claims(claim_id,patient_id,encounter_id,eligibility_request_id,"
                "policy_id,eligibility_snapshot,claim_reference,amount_sen,purpose,confirmed,requested_by,"
                "requested_at,status,updated_at) VALUES (?,?,?,?,?,?,?,?,?,1,?,?,'requested',?)",
                (
                    claim_id,
                    patient_id,
                    encounter_id,
                    eligibility_request_id,
                    check["policy_id"],
                    json.dumps(dict(check)),
                    reference,
                    amount_sen,
                    saved_purpose,
                    username,
                    now,
                    now,
                ),
            )
            record(self, c, claim_id, claim_id, username, "requested", saved_purpose, payload)
        return claim_id

    def decide_insurance_claim(self, token, claim_id, revision, action, reason, command_id):
        if type(revision) is not int or revision < 1:
            raise ValueError("Enter a positive whole-number claim revision")
        if not isinstance(action, str) or action not in {"submit", "approve", "reject", "cancel"}:
            raise ValueError("Select a supported insurance claim action")
        saved_reason = validate_reason(reason)
        payload = {"revision": revision, "action": action, "reason": reason}
        permission = "request_insurance_claim" if action == "cancel" else "manage_insurance_claim"
        with self.authorised(token, permission) as (c, actor):
            username = actor["username"]
            if replay(c, command_id, claim_id, username, action, payload):
                return claim_id
            row = c.execute("SELECT * FROM insurance_claims WHERE claim_id=?", (claim_id,)).fetchone()
            if not row:
                raise ValueError("Select a saved insurance claim")
            if row["case_id"]:
                raise PermissionError("Review case-linked claims in the Insurance case")
            if revision != row["revision"]:
                raise ValueError("Insurance claim changed; refresh and review before submitting again")
            if row["status"] in TERMINAL:
                raise ValueError("This insurance claim is already closed")
            if action == "cancel":
                if actor["role"] == "nurse" and (
                    username != row["requested_by"] or row["status"] != "requested"
                ):
                    raise PermissionError("Nurses can cancel only their own unsubmitted claims")
                target, prefix = "cancelled", "cancelled"
            else:
                expected, target, prefix = {
                    "submit": ("requested", "submitted", "submitted"),
                    "approve": ("submitted", "approved", "decided"),
                    "reject": ("submitted", "rejected", "decided"),
                }[action]
                if row["status"] != expected:
                    raise ValueError(f"Only a {expected} claim can move to {target}")
            now = utcnow()
            # Fixed local column names; claims may finish after encounter closure.
            c.execute(
                f"UPDATE insurance_claims SET status=?,{prefix}_by=?,{prefix}_at=?,revision=revision+1,"
                "updated_at=? WHERE claim_id=?",
                (target, username, now, now, claim_id),
            )
            record(self, c, claim_id, command_id, username, action, saved_reason, payload, dict(row))
        return claim_id
