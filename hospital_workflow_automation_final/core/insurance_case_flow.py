"""The case stage drives the single outstanding action and its assigned staff member."""

import json
from datetime import datetime, timedelta

from core.events import utcnow

STEPS = {
    "verifying": ("worker", None, "Verify policy"),
    "stabilization": ("doctor", "stabilize", "Record stabilization"),
    "assessment": ("doctor", "submit_assessment", "Complete medical assessment"),
    "finalize_assessment": ("doctor", "finalize_assessment", "Finalize medical assessment"),
    "prepare_application": ("worker", None, "Assemble GL request"),
    "submit_application": ("officer", "submit_application", "Submit GL request"),
    "evaluating": ("worker", None, "Check policy terms"),
    "review_application": ("officer", "decide_application", "Review GL request"),
    "information": ("doctor", "submit_assessment", "Provide additional information"),
    "explain": ("officer", "explain", "Explain coverage decision"),
    "financial_choice": ("officer", "patient_choice", "Record patient decision"),
    "alternative_review": ("doctor", "propose_alternative", "Review alternative treatment"),
    "alternative_choice": ("officer", "confirm_alternative", "Record patient agreement"),
    "await_admission": ("officer", "link_visit", "Link admission"),
    "treatment": ("doctor", "complete_treatment", "Record treatment completion"),
    "elective_deferred": ("officer", "no_claim", "Close the deferred elective case"),
    "prepare_claim": ("officer", "prepare_claim", "Prepare final claim"),
    "submit_claim": ("officer", "submit_claim", "Submit final claim"),
    "reconciling": ("worker", None, "Reconcile claim"),
    "review_claim": ("officer", "decide_claim", "Review final claim"),
    "failed": ("officer", "retry", "Retry insurance processing"),
}
CASE_CREATORS = {"nurse", "insurance", "admin"}


def can_read(actor, case):
    role = actor["role"]
    if role in {"admin", "viewer"}:
        return True
    username = actor["username"]
    if role in CASE_CREATORS:
        return username == case["created_by"] or (role == "insurance" and username == case["officer"])
    if role == "doctor":
        return username == case["doctor"]
    return (
        role == "insurer_assessor"
        and case["stage"] == "closed"
        and case["officer"] is None
        and username == case["historical_assessor"]
    )


def require_actor(actor, case, owner):
    role = "insurance" if owner == "officer" else "doctor"
    if actor["role"] != role or case[owner] != actor["username"]:
        raise PermissionError("Only the assigned participant can perform this case action")


def next_action(case):
    if case["stage"] == "closed":
        return None
    if not case["officer"]:
        return {
            "action": "assign_officer",
            "label": "Assign insurance officer",
            "owner": "Administrator",
            "overdue": False,
        }
    owner, action, label = STEPS[case["stage"]]
    staff = case[owner] if owner != "worker" else "Insurance Agent"
    due = datetime.fromisoformat(case["updated_at"]) + timedelta(days=1)
    return {"action": action, "label": label, "owner": staff, "overdue": utcnow() >= due.isoformat()}


def summary(case):
    return {
        **{
            key: case[key]
            for key in (
                "case_id",
                "patient_id",
                "encounter_id",
                "patient_name",
                "created_by",
                "officer",
                "policy_id",
                "stage",
                "updated_at",
                "revision",
                "intake",
            )
        },
        "next_action": next_action(case),
    }


def record(c, event_id, case_id, actor, recipient, kind, payload, *, source=None, status="completed"):
    c.execute(
        "INSERT INTO insurance_case_events(event_id,case_id,source_id,actor,recipient,kind,recorded_at,payload,status) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (event_id, case_id, source, actor, recipient, kind, utcnow(), json.dumps(payload), status),
    )


def advance(c, case_id, stage):
    c.execute(
        "UPDATE insurance_cases SET stage=?,revision=revision+1,updated_at=? WHERE case_id=?",
        (stage, utcnow(), case_id),
    )


def latest(c, table, case_id, order):
    row = c.execute(
        f"SELECT * FROM {table} WHERE case_id=? ORDER BY {order} DESC LIMIT 1", (case_id,)
    ).fetchone()
    return dict(row) if row else None
