"""Actor-scoped case projections and departmental notices."""

import json

from core.access import Access
from core.insurance_case_flow import CASE_CREATORS, can_read, latest, next_action, summary
from core.insurance_policy import authorization_end, evaluate_terms, today


def case_summaries(c, actor, *, patient_id=None, encounter_id=None):
    sql = "SELECT * FROM insurance_cases"
    params = ()
    if encounter_id:
        sql += " WHERE patient_id=? AND encounter_id=?"
        params = patient_id, encounter_id
    return [
        summary(row)
        for row in c.execute(sql + " ORDER BY updated_at DESC,case_id", params)
        if can_read(actor, row)
    ]


def decoded(row, *fields):
    return {**row, **{field: json.loads(row[field]) for field in fields if row[field] is not None}}


def letter_status(letter, date):
    if letter["cancelled_on"]:
        return "cancelled"
    if letter["valid_through"] < date:
        return "expired"
    return letter["content"]["decision"]


def gl_outcome(application_status, status_of_letter):
    if status_of_letter:
        return status_of_letter
    if application_status in {"submitted", "under_assessment"}:
        return "pending_assessment"
    if not application_status or application_status == "draft":
        return "not_requested"
    return application_status


def case_results(c, actor):
    rows = c.execute(
        """
        SELECT k.*, a.status AS application_status,
               l.cancelled_on, l.valid_through, l.content AS letter,
               f.status AS claim_status, f.settlement
        FROM insurance_cases k
        LEFT JOIN insurance_applications a ON a.application_id=(
            SELECT application_id FROM insurance_applications
            WHERE case_id=k.case_id AND (? != 'insurer_assessor' OR status != 'draft')
            ORDER BY round DESC LIMIT 1
        )
        LEFT JOIN insurance_letters l ON l.application_id=a.application_id
        LEFT JOIN insurance_claims f ON f.case_id=k.case_id
            AND (? != 'insurer_assessor' OR f.status != 'prepared')
        ORDER BY k.updated_at DESC,k.case_id
        """,
        (actor["role"], actor["role"]),
    )
    date = today()
    results = []
    for row in rows:
        if not can_read(actor, row):
            continue
        letter = json.loads(row["letter"]) if row["letter"] else None
        status = letter_status({**row, "content": letter}, date) if letter else None
        settlement = json.loads(row["settlement"]) if row["settlement"] else {}
        results.append(
            {
                **summary(row),
                "admission_date": row["admission_date"],
                "gl_status": gl_outcome(row["application_status"], status),
                "gl_authorized_sen": letter.get("authorized_sen") if letter else None,
                "claim_status": row["claim_status"],
                "claim_approved_sen": settlement.get("approved_sen"),
                "claim_patient_sen": settlement.get("patient_sen"),
            }
        )
    return results


def timeline(c, case_id, role):
    events = []
    for row in c.execute("SELECT * FROM insurance_case_events WHERE case_id=? ORDER BY sequence", (case_id,)):
        payload = json.loads(row["payload"])
        data = payload.get("command", {}).get("details", {})
        public = {key: data[key] for key in ("reason", "choice", "response") if key in data}
        public.update({key: payload[key] for key in ("label", "error", "result") if key in payload})
        if role == "insurer_assessor" and row["kind"] in {
            "patient_choice",
            "confirm_alternative",
            "explain",
            "stabilize",
        }:
            public = {}
        events.append({**dict(row), "payload": public})
    return events


def case_detail(c, actor, case_id):
    row = c.execute("SELECT * FROM insurance_cases WHERE case_id=?", (case_id,)).fetchone()
    if not row or not can_read(actor, row):
        raise PermissionError("This insurance case is unavailable")
    role = actor["role"]
    case = decoded(dict(row), "verification")
    applications = [
        decoded(dict(app), "evaluation", "decision")
        for app in c.execute(
            "SELECT * FROM insurance_applications WHERE case_id=? ORDER BY round DESC",
            (case_id,),
        )
        if role != "insurer_assessor" or app["status"] != "draft"
    ]
    assessments = []
    allowed = {app["assessment_id"] for app in applications}
    for row in c.execute(
        "SELECT * FROM insurance_medical_assessments WHERE case_id=? ORDER BY version DESC", (case_id,)
    ):
        if role == "insurer_assessor" and row["assessment_id"] not in allowed:
            continue
        assessment = decoded(dict(row), "content")
        if role == "insurer_assessor":
            assessment["content"].pop("clinical_sources")
        assessments.append(assessment)
    letters = []
    date = today()
    for row in c.execute(
        "SELECT * FROM insurance_letters WHERE case_id=? ORDER BY issued_at DESC", (case_id,)
    ):
        letter = decoded(dict(row), "content")
        letters.append({**letter, "status": letter_status(letter, date)})
    claim = latest(c, "insurance_claims", case_id, "requested_at")
    if claim and role == "insurer_assessor" and claim["status"] == "prepared":
        claim = None
    items, review = [], None
    if claim:
        from core.insurance_cases import claim_items

        claim = decoded(claim, "settlement")
        items = claim_items(c, claim["claim_id"])
        row = c.execute(
            "SELECT payload FROM insurance_case_events WHERE case_id=? AND kind='claim_reconciled' "
            "ORDER BY sequence DESC LIMIT 1",
            (case_id,),
        ).fetchone()
        if row:
            review = json.loads(row[0])["lines"]
    visit = case["encounter_id"]
    clinical = {}
    if visit and role == "doctor":
        queries = {
            "observations": "SELECT observation_id,kind,value,unit,observed_at FROM observations "
            "WHERE encounter_id=? AND status='valid' ORDER BY observed_at DESC LIMIT 100",
            "labs": "SELECT result_id,test_name,value,unit,updated_at,measurements FROM lab_results "
            "WHERE encounter_id=? AND status='released' ORDER BY updated_at DESC LIMIT 100",
            "risk": "SELECT r.urgency,r.created_at FROM risk_predictions r JOIN workflow_events e USING(event_id) "
            "WHERE e.encounter_id=? AND r.status='available' ORDER BY r.created_at DESC LIMIT 1",
        }
        clinical = {key: [dict(row) for row in c.execute(query, (visit,))] for key, query in queries.items()}
        clinical["labs"] = [decoded(row, "measurements") for row in clinical["labs"]]
    visits = []
    if not visit and role == "insurance" and case["officer"] == actor["username"]:
        visits = [
            dict(row)
            for row in c.execute(
                "SELECT encounter_id,started_at FROM encounters "
                "WHERE patient_id=? AND status='open' ORDER BY started_at DESC",
                (case["patient_id"],),
            )
        ]
    action = next_action(case)
    if action:
        if action["action"] == "assign_officer":
            if role != "admin":
                action["action"] = None
        elif action["owner"] != actor["username"]:
            action["action"] = None
    application = applications[0] if applications else None
    gl_review_window = None
    if (
        case["stage"] == "review_application"
        and application
        and (application["evaluation"] or {}).get("outcome") in {"approved", "conditionally_approved"}
    ):
        assessment = next(
            (row["content"] for row in assessments if row["assessment_id"] == application["assessment_id"]),
            {},
        )
        terms = (case["verification"] or {}).get("terms")
        if terms and assessment.get("stay_days"):
            valid_through = authorization_end(
                application["admission_date"], assessment["stay_days"], terms["end"]
            )
            gl_review_window = {"valid_through": valid_through, "expired": valid_through < date}
    letter = next(
        (row for row in letters if application and row["application_id"] == application["application_id"]),
        None,
    )
    gl_status = gl_outcome(
        application["status"] if application else None, letter["status"] if letter else None
    )
    return {
        "case": case,
        "primary": action,
        "gl_status": gl_status,
        "gl_review_window": gl_review_window,
        "assessments": assessments,
        "applications": applications,
        "letters": letters,
        "claim": claim,
        "claim_items": items,
        "claim_review": review,
        "events": timeline(c, case_id, role),
        "clinical": clinical,
        "visits": visits,
    }


def case_list(repository, token, case_id=None):
    with repository.read() as c:
        c.execute("BEGIN")
        actor = Access.identity(c, token, "read")
        if actor["role"] not in CASE_CREATORS | {"viewer", "doctor", "insurer_assessor"}:
            raise PermissionError("The Insurance workspace is unavailable for this account")
        if case_id:
            return case_detail(c, actor, case_id)
        staff = []
        if actor["role"] in CASE_CREATORS:
            staff = [
                dict(row)
                for row in c.execute(
                    "SELECT u.username,COALESCE(i.role,u.role) AS role FROM users u "
                    "LEFT JOIN insurance_staff_roles i USING(username) "
                    "WHERE u.active=1 AND COALESCE(i.role,u.role) IN ('insurance','doctor') ORDER BY u.username"
                )
            ]
        return {"cases": case_results(c, actor), "staff": staff}


def policy_reference(repository):
    admission = "2026-11-24"
    procedure = {"code": "PROC-A", "estimate_sen": 30000}
    assessment = {
        "admission_reason": "Synthetic procedure",
        "condition_code": "INJURY",
        "preexisting": False,
        "necessary": True,
        "appropriate": True,
        "justification": "Documented synthetic procedure",
        "documents": ["SYN-DOC-1"],
        "items": [procedure],
    }
    fields = ("start", "end", "copay_percent", "annual_sen", "lifetime_sen", "waiting_days", "network")
    policies = []
    with repository.read() as c:
        for row in c.execute(
            "SELECT p.* FROM insurance_policies p WHERE p.version=("
            "SELECT MAX(v.version) FROM insurance_policies v WHERE v.policy_id=p.policy_id) ORDER BY p.policy_id"
        ):
            terms = json.loads(row["terms"])
            result = evaluate_terms(
                {"terms": terms, "enrolled_on": terms["start"]},
                "SIM-HOSPITAL",
                admission,
                assessment,
                min(terms["annual_sen"], terms["lifetime_sen"]),
            )
            authorized = result["authorized_sen"]
            policies.append(
                {
                    "policy_id": row["policy_id"],
                    "version": row["version"],
                    **{field: terms[field] for field in fields},
                    "example": {
                        "outcome": result["outcome"],
                        "policy_expired": admission > terms["end"],
                        "authorized_sen": authorized,
                        "patient_sen": procedure["estimate_sen"] - authorized,
                    },
                }
            )
    return {"policies": policies, "example": {"admission_date": admission, **procedure}}


def departmental_notices(c, role):
    kind = {"pharmacy": "medication_coverage", "scheduler": "procedure_coverage"}.get(role)
    if kind is None:
        return []
    return [
        decoded(dict(row), "payload")
        for row in c.execute(
            "SELECT e.event_id,e.case_id,e.recorded_at,e.payload,k.encounter_id FROM insurance_case_events e "
            "JOIN insurance_cases k USING(case_id) WHERE e.kind=? AND k.encounter_id IS NOT NULL ORDER BY e.sequence DESC",
            (kind,),
        )
    ]
