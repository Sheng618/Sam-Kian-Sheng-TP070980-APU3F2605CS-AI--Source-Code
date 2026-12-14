"""Dispatch bounded, local insurance case work under the existing worker lock."""

import json
from datetime import datetime, timedelta
from uuid import uuid4

from agents.coordinator import CoordinatorAgent
from agents.insurance import InsuranceAgent
from core.events import utcnow
from core.insurance_case_flow import advance, latest, record
from core.insurance_cases import claim_items
from core.insurance_policy import evaluate, reconcile, today


def verify(c, case):
    terms = c.execute(
        "SELECT terms FROM insurance_policies WHERE policy_id=? AND version=?",
        (case["policy_id"], case["policy_version"]),
    ).fetchone()
    member = None
    if terms and case["member_ref"] == "SYN-MEM-" + case["patient_id"]:
        rules = json.loads(terms[0])
        c.execute(
            "INSERT OR IGNORE INTO insurance_memberships VALUES (?,?,?,?,?)",
            (
                case["policy_id"],
                case["policy_version"],
                case["patient_id"],
                case["member_ref"],
                rules["start"],
            ),
        )
        member = c.execute(
            "SELECT enrolled_on FROM insurance_memberships WHERE policy_id=? AND policy_version=? "
            "AND patient_id=? AND member_ref=?",
            (case["policy_id"], case["policy_version"], case["patient_id"], case["member_ref"]),
        ).fetchone()
    verification = {
        "policy_id": case["policy_id"],
        "version": case["policy_version"],
        "terms": json.loads(terms[0]) if terms else None,
        "enrolled_on": member[0] if member else None,
        "verified_at": utcnow(),
    }
    c.execute(
        "UPDATE insurance_cases SET verification=? WHERE case_id=?",
        (json.dumps(verification), case["case_id"]),
    )
    return (
        "policy_verified",
        "stabilization" if case["intake"] == "emergency" else "assessment",
        {"member_verified": bool(member), "policy_version": case["policy_version"]},
    )


def assemble(c, case, event_id):
    case_id = case["case_id"]
    assessment = latest(c, "insurance_medical_assessments", case_id, "version")
    previous = latest(c, "insurance_applications", case_id, "round")
    round_number = previous["round"] + 1 if previous else 1
    c.execute(
        "INSERT INTO insurance_applications(application_id,case_id,assessment_id,round,status,admission_date)"
        " VALUES (?,?,?,?,'draft',?)",
        (event_id, case_id, assessment["assessment_id"], round_number, case["admission_date"]),
    )
    return "application_prepared", "submit_application", {"round": round_number}


def evaluate_application(c, case):
    app = latest(c, "insurance_applications", case["case_id"], "round")
    assessment = c.execute(
        "SELECT content FROM insurance_medical_assessments WHERE assessment_id=?", (app["assessment_id"],)
    ).fetchone()[0]
    result = evaluate(c, case, app, json.loads(assessment), today())
    c.execute(
        "UPDATE insurance_applications SET status='under_assessment',evaluation=? WHERE application_id=?",
        (json.dumps(result), app["application_id"]),
    )
    return "application_evaluated", "review_application", {"outcome": result["outcome"]}


def reconcile_claim(c, case):
    claim = latest(c, "insurance_claims", case["case_id"], "requested_at")
    lines = reconcile(c, case, claim_items(c, claim["claim_id"]), today())
    return "claim_reconciled", "review_claim", {"lines": lines}


def process_case_work(repository):
    with repository.read() as c:
        pending = c.execute(
            "SELECT e.* FROM insurance_case_events e JOIN insurance_cases k USING(case_id) "
            "WHERE e.status='pending' AND k.officer IS NOT NULL ORDER BY e.sequence LIMIT 1"
        ).fetchone()
    if not pending:
        return escalate_overdue(repository)
    event_id, case_id, kind = pending["event_id"], pending["case_id"], pending["kind"]
    try:
        with repository.transaction() as c:
            case = dict(c.execute("SELECT * FROM insurance_cases WHERE case_id=?", (case_id,)).fetchone())
            result_kind, stage, result = InsuranceAgent().process_case(c, case, kind, event_id)
            role = CoordinatorAgent().case_recipient(case, stage)
            record(c, str(uuid4()), case_id, "insurance", role, result_kind, result, source=event_id)
            advance(c, case_id, stage)
            c.execute("UPDATE insurance_case_events SET status='completed' WHERE event_id=?", (event_id,))
            repository.audit(c, "insurance", result_kind, f"Insurance case {case_id}")
    except Exception as error:  # noqa: BLE001 -- keep independent work available after a case failure.
        with repository.transaction() as c:
            c.execute("UPDATE insurance_case_events SET status='failed' WHERE event_id=?", (event_id,))
            advance(c, case_id, "failed")
            detail = type(error).__name__
            officer = c.execute("SELECT officer FROM insurance_cases WHERE case_id=?", (case_id,)).fetchone()[
                0
            ]
            record(
                c,
                str(uuid4()),
                case_id,
                "coordinator",
                officer,
                "processing_failed",
                {"error": detail},
                source=event_id,
            )
            repository.audit(
                c, "insurance", "case_processing_failed", f"Insurance case {case_id}: {detail}", "failed"
            )
    return True


def escalate_overdue(repository):
    cutoff = (datetime.fromisoformat(utcnow()) - timedelta(days=1)).isoformat()
    with repository.read() as c:
        case = c.execute(
            "SELECT * FROM insurance_cases k WHERE k.stage <> 'closed' AND k.officer IS NOT NULL AND k.updated_at<=? "
            "AND NOT EXISTS (SELECT 1 FROM insurance_case_events e WHERE e.case_id=k.case_id "
            "AND e.kind='action_overdue' AND e.recorded_at>=k.updated_at) ORDER BY k.updated_at LIMIT 1",
            (cutoff,),
        ).fetchone()
    if case:
        with repository.transaction() as c:
            if (
                c.execute(
                    "SELECT revision FROM insurance_cases WHERE case_id=?", (case["case_id"],)
                ).fetchone()[0]
                == case["revision"]
            ):
                record(
                    c,
                    str(uuid4()),
                    case["case_id"],
                    "coordinator",
                    case["officer"],
                    "action_overdue",
                    {"label": "Follow up on the current insurance action"},
                )
        return True
    return False
