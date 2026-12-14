"""Case-scoped insurance commands, independent of clinical workflow decisions."""

import json
from datetime import date, datetime
from uuid import UUID, uuid4

from core.events import Event, utcnow
from core.insurance_case_flow import (
    CASE_CREATORS,
    STEPS,
    advance,
    can_read,
    latest,
    next_action,
    record,
    require_actor,
)
from core.insurance_claims import validate_reference
from core.insurance_policy import amount, authorization_end, evaluate, reconcile, today
from core.risk_workflow import identity
from core.scheduling import LOCAL_TZ


def text(data, key, *, optional=False):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value.strip()) > 1000 or (not value.strip() and not optional):
        raise ValueError(f"Enter {key.replace('_', ' ')} (up to 1,000 characters)")
    return value.strip()


def boolean(data, key):
    value = data.get(key)
    if type(value) is not bool:
        raise ValueError(f"Confirm {key.replace('_', ' ')}")
    return value


def day(data, key):
    value = text(data, key)
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError(f"Enter {key.replace('_', ' ')} as YYYY-MM-DD")


def entries(data, key):
    items = data.get(key, [])
    if not isinstance(items, list) or len(items) > 40:
        raise ValueError(f"Provide up to 40 {key.replace('_', ' ')}")
    return items


def documents(data):
    return [validate_reference(value) for value in entries(data, "documents")]


def scope(c, case, table, key, value, predicate="1"):
    row = c.execute(
        f"SELECT * FROM {table} WHERE {key}=? AND encounter_id=? AND patient_id=? AND {predicate}",
        (value, case["encounter_id"], case["patient_id"]),
    ).fetchone()
    if row is None:
        raise ValueError("Select evidence from this patient's linked visit")
    return dict(row)


def assessment_content(c, case, data):
    content = {
        key: text(data, key)
        for key in (
            "diagnosis",
            "condition_code",
            "severity",
            "clinical_condition",
            "admission_reason",
            "treatment_plan",
        )
    }
    content["condition_code"] = content["condition_code"].upper()
    if content["severity"] not in {"low", "moderate", "high", "critical"}:
        raise ValueError("Select a severity")
    content.update({key: boolean(data, key) for key in ("stable", "necessary", "appropriate", "preexisting")})
    content["justification"] = text(data, "justification", optional=True)
    content["alternatives"] = text(data, "alternatives", optional=True)
    content["response"] = text(data, "response", optional=True)
    stay = data.get("stay_days")
    if type(stay) is not int or not 1 <= stay <= 180:
        raise ValueError("Expected stay must be 1 to 180 days")
    content["stay_days"] = stay
    content["documents"] = documents(data)
    items = []
    for line in entries(data, "items"):
        if not isinstance(line, dict):
            raise TypeError("Each treatment item must be an object")
        category = text(line, "category")
        if category not in {"service", "procedure", "medication", "equipment", "investigation"}:
            raise ValueError("Select the category for every treatment item")
        items.append(
            {
                "code": text(line, "code").upper(),
                "label": text(line, "label"),
                "category": category,
                "estimate_sen": amount(line.get("estimate_sen"), minimum=1),
            }
        )
    if not items or len({line["code"] for line in items}) != len(items):
        raise ValueError("Enter at least one treatment item and use each item code once")
    content["estimated_sen"] = amount(sum(line["estimate_sen"] for line in items))
    content["items"] = items
    content["clinical_sources"] = [
        scope(c, case, "observations", "observation_id", validate_reference(ref))
        for ref in entries(data, "observation_ids")
    ] + [
        scope(c, case, "lab_results", "result_id", validate_reference(ref), "status='released'")
        for ref in entries(data, "lab_ids")
    ]
    return content


def selected_visit(c, patient_id, encounter_id):
    row = c.execute(
        "SELECT e.*,p.display_name,p.synthetic FROM encounters e JOIN patients p USING(patient_id) "
        "WHERE e.patient_id=? AND e.encounter_id=?",
        (patient_id, encounter_id),
    ).fetchone()
    if not row or not row["synthetic"] or row["status"] != "open":
        raise ValueError("Select an open visit for the same synthetic patient")
    return dict(row)


def require_available_visit(c, visit, policy):
    if c.execute(
        "SELECT 1 FROM insurance_cases WHERE encounter_id=? AND policy_id=? AND stage<>'closed'",
        (visit, policy),
    ).fetchone():
        raise ValueError("This visit already has an open insurance case for the selected policy")


def active_assignee(c, username, role):
    if not c.execute(
        "SELECT 1 FROM users u LEFT JOIN insurance_staff_roles s USING(username) "
        "WHERE u.username=? AND u.active=1 AND COALESCE(s.role,u.role)=?",
        (username, role),
    ).fetchone():
        label = "insurance officer" if role == "insurance" else role
        raise ValueError(f"Select an active {label}")
    return username


def local_day(timestamp):
    return datetime.fromisoformat(timestamp).astimezone(LOCAL_TZ).date().isoformat()


def claim_items(c, claim_id):
    return [
        dict(row)
        for row in c.execute(
            "SELECT position,item_code,service_date,billed_sen,evidence_ref FROM insurance_claim_items "
            "WHERE claim_id=? ORDER BY position",
            (claim_id,),
        )
    ]


class InsuranceCaseServices:
    def create_insurance_case(self, token, case_id, details):
        UUID(case_id)
        with self.authorised(token, "read") as (c, actor):
            if actor["role"] not in CASE_CREATORS:
                raise PermissionError("Only insurance officers, nurses and administrators can open cases")
            username = actor["username"]
            if self._case_replay(c, case_id, case_id, username, "case_created", details):
                return case_id
            if not boolean(details, "identity_verified"):
                raise ValueError("Verify the synthetic patient identity")
            patient_id = validate_reference(details.get("patient_id"))
            intake = text(details, "intake")
            if intake not in {"planned", "admitted", "emergency"}:
                raise ValueError("Select the intake route")
            visit = text(details, "encounter_id", optional=True) or None
            patient = c.execute(
                "SELECT * FROM patients WHERE patient_id=? AND synthetic=1", (patient_id,)
            ).fetchone()
            if intake == "planned":
                if visit:
                    raise ValueError("Use the admitted intake route for an existing visit")
                admission = day(details, "admission_date")
                name = patient["display_name"] if patient else text(details, "patient_name")
                other = c.execute(
                    "SELECT patient_name FROM insurance_cases WHERE patient_id=? LIMIT 1", (patient_id,)
                ).fetchone()
                if other and other[0] != name:
                    raise ValueError("Patient reference already uses a different name")
            else:
                existing = selected_visit(c, patient_id, visit)
                name, admission = existing["display_name"], local_day(existing["started_at"])
            policy = text(details, "policy_id").upper()
            if not policy.startswith("SYN-POL-"):
                raise ValueError("Use a synthetic policy reference")
            version = c.execute(
                "SELECT MAX(version) FROM insurance_policies WHERE policy_id=?", (policy,)
            ).fetchone()[0]
            if visit:
                require_available_visit(c, visit, policy)
            doctor = active_assignee(c, text(details, "doctor"), "doctor")
            if actor["role"] == "insurance":
                if details.get("officer") not in (None, "", username):
                    raise PermissionError("An insurance officer can only open a case assigned to themselves")
                officer = username
            else:
                officer = active_assignee(c, text(details, "officer"), "insurance")
            appointment_id = text(details, "appointment_id", optional=True) or None
            if appointment_id:
                scope(
                    c,
                    {"patient_id": patient_id, "encounter_id": visit},
                    "appointments",
                    "appointment_id",
                    appointment_id,
                )
                if intake == "emergency":
                    raise ValueError("Link authorization only to elective appointments")
            c.execute(
                "INSERT INTO insurance_cases(case_id,patient_id,patient_name,encounter_id,policy_id,policy_version,"
                "member_ref,intake,admission_date,hospital,created_by,doctor,officer,appointment_id,stage,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'verifying',?)",
                (
                    case_id,
                    patient_id,
                    name,
                    visit,
                    policy,
                    version,
                    text(details, "member_ref"),
                    intake,
                    admission,
                    text(details, "hospital").upper(),
                    username,
                    doctor,
                    officer,
                    appointment_id,
                    utcnow(),
                ),
            )
            record(c, case_id, case_id, username, "coordinator", "case_created", {"command": details})
            self._queue(c, case_id, case_id, "verify_policy")
            self.repo.audit(c, username, "insurance_case_created", f"Insurance case {case_id}")
        return case_id

    @staticmethod
    def _case_replay(c, command_id, case_id, actor, kind, details):
        previous = c.execute("SELECT * FROM insurance_case_events WHERE event_id=?", (command_id,)).fetchone()
        if previous and (
            previous["actor"],
            previous["case_id"],
            previous["kind"],
            json.loads(previous["payload"]).get("command"),
        ) != (actor, case_id, kind, details):
            raise ValueError("Case command ID reused with different content or actor")
        return previous is not None

    @staticmethod
    def _queue(c, case_id, source, kind):
        record(
            c, str(uuid4()), case_id, "coordinator", "insurance", kind, {}, source=source, status="pending"
        )

    def update_insurance_case(self, token, case_id, revision, action, details, command_id):
        UUID(case_id)
        UUID(command_id)
        if type(revision) is not int or revision < 1:
            raise ValueError("Review the case revision")
        with self.authorised(token, "read") as (c, actor):
            row = c.execute("SELECT * FROM insurance_cases WHERE case_id=?", (case_id,)).fetchone()
            if not row or not can_read(actor, row):
                raise PermissionError("This insurance case is unavailable")
            case = dict(row)
            username = actor["username"]
            command = {"revision": revision, "details": details}
            if self._case_replay(c, command_id, case_id, username, action, command):
                return case_id
            if case["revision"] != revision:
                raise ValueError("Insurance case changed. Refresh and review before submitting again")
            phase = case["stage"]
            if phase == "closed":
                raise ValueError("This insurance case is closed")
            if not case["officer"]:
                if action != "assign_officer" or actor["role"] != "admin":
                    raise PermissionError("An administrator must assign an insurance officer first")
                officer = active_assignee(c, text(details, "officer"), "insurance")
                c.execute("UPDATE insurance_cases SET officer=? WHERE case_id=?", (officer, case_id))
                advance(c, case_id, phase)
                record(c, command_id, case_id, username, officer, action, {"command": command})
                self.repo.audit(
                    c, username, "insurance_assign_officer", f"Assigned {officer} to case {case_id}"
                )
                return case_id
            owner, primary, _ = STEPS[phase]
            if action in {"link_visit", "cancel_letter", "no_claim"}:
                owner = "officer"
            else:
                alternatives = {
                    "save_assessment": "submit_assessment",
                    "revise_assessment": "finalize_assessment",
                    "refresh_application": "decide_application",
                    "refresh_claim": "decide_claim",
                }
                if primary is None or alternatives.get(action, action) != primary:
                    raise ValueError("This action is no longer available for the case")
            require_actor(actor, case, owner)
            recipients = {
                "submit_application": case["officer"],
                "decide_application": case["officer"],
                "decide_claim": case["officer"],
                "explain": case["patient_id"],
                "patient_choice": case["doctor"],
                "confirm_alternative": case["doctor"],
                "submit_assessment": case["officer"],
                "finalize_assessment": case["officer"],
            }
            record(
                c,
                command_id,
                case_id,
                username,
                recipients.get(action, "coordinator"),
                action,
                {"command": command},
            )
            stage, outcome = self._apply_case_action(c, case, action, details, command_id, username)
            advance(c, case_id, stage)
            self._case_notifications(c, case, action, command_id, outcome, stage)
            self.repo.audit(c, username, f"insurance_{action}", f"Insurance case {case_id}")
        return case_id

    @staticmethod
    def _case_notifications(c, case, action, source, outcome, stage):
        case_id = case["case_id"]
        if outcome:
            c.execute(
                "UPDATE insurance_case_events SET payload=json_set(payload,'$.result',json(?)) WHERE event_id=?",
                (json.dumps(outcome), source),
            )
        if action == "decide_application":
            record(
                c,
                str(uuid4()),
                case_id,
                "coordinator",
                case["doctor"],
                "coverage_decision",
                {"decision": outcome["decision"], "uncovered_items": outcome["uncovered_items"]},
                source=source,
            )
            if outcome["uncovered_medications"]:
                record(
                    c,
                    str(uuid4()),
                    case_id,
                    "coordinator",
                    "pharmacy",
                    "medication_coverage",
                    {"items": outcome["uncovered_medications"]},
                    source=source,
                )
            if case["appointment_id"]:
                record(
                    c,
                    str(uuid4()),
                    case_id,
                    "coordinator",
                    "scheduler",
                    "procedure_coverage",
                    {"appointment_id": case["appointment_id"], "status": outcome["decision"]},
                    source=source,
                )
        step = next_action({**case, "stage": stage, "updated_at": utcnow()})
        if action == "cancel_letter" and case["appointment_id"]:
            record(
                c,
                str(uuid4()),
                case_id,
                "coordinator",
                "scheduler",
                "procedure_coverage",
                {"appointment_id": case["appointment_id"], "status": "cancelled"},
                source=source,
            )
        if step and step["action"] and stage != case["stage"]:
            record(
                c,
                str(uuid4()),
                case_id,
                "coordinator",
                step["owner"],
                "action_assigned",
                {"label": step["label"]},
                source=source,
            )
        if stage == "closed":
            record(c, str(uuid4()), case_id, "coordinator", case["officer"], "case_closed", {}, source=source)

    def _apply_case_action(self, c, case, action, data, command_id, username):
        case_id, phase = case["case_id"], case["stage"]
        if action in {"save_assessment", "submit_assessment", "revise_assessment", "finalize_assessment"}:
            prior = latest(c, "insurance_medical_assessments", case_id, "version")
            content = (
                json.loads(prior["content"])
                if action == "finalize_assessment"
                else assessment_content(c, case, data)
            )
            if phase == "information" and action == "submit_assessment" and not content["response"]:
                raise ValueError("Describe how you addressed the information request")
            if action == "revise_assessment" and not content["response"]:
                content["response"] = json.loads(prior["content"])["response"]
            state = {"save_assessment": "draft", "finalize_assessment": "finalized"}.get(action, "submitted")
            c.execute(
                "INSERT INTO insurance_medical_assessments VALUES (?,?,?,?,?)",
                (command_id, case_id, prior["version"] + 1 if prior else 1, state, json.dumps(content)),
            )
            if state == "finalized":
                self._queue(c, case_id, command_id, "assemble_application")
            return {"draft": phase, "submitted": "finalize_assessment", "finalized": "prepare_application"}[
                state
            ], None
        if action == "stabilize":
            text(data, "reason")
            c.execute("UPDATE insurance_cases SET stabilized_at=? WHERE case_id=?", (utcnow(), case_id))
            return "assessment", None
        if action == "link_visit":
            return self._link_case_visit(c, case, data, command_id, username)
        if action in {"submit_application", "refresh_application", "decide_application", "cancel_letter"}:
            return self._application_action(c, case, action, data, command_id, username)
        if action in {"explain", "patient_choice", "propose_alternative", "confirm_alternative"}:
            return self._patient_action(c, case, action, data)
        if action == "complete_treatment":
            text(data, "reason")
            c.execute(
                "UPDATE insurance_cases SET treatment_completed_at=? WHERE case_id=?", (utcnow(), case_id)
            )
            return "prepare_claim", None
        if action == "no_claim":
            if phase not in {"prepare_claim", "await_admission", "treatment", "elective_deferred"}:
                raise ValueError("Resolve the current case action before closing without a claim")
            text(data, "reason")
            self._cancel_active_letters(c, case_id, data["reason"])
            return "closed", None
        if action == "retry":
            failed = c.execute(
                "SELECT kind FROM insurance_case_events WHERE case_id=? AND status='failed' ORDER BY sequence DESC",
                (case_id,),
            ).fetchone()
            kind = failed["kind"]
            self._queue(c, case_id, command_id, kind)
            return {
                "verify_policy": "verifying",
                "assemble_application": "prepare_application",
                "evaluate_application": "evaluating",
                "reconcile_claim": "reconciling",
            }[kind], None
        return self._claim_action(c, case, action, data, command_id, username)

    def _link_case_visit(self, c, case, data, command_id, username):
        if case["encounter_id"]:
            raise ValueError("This case already has a linked visit")
        patient_id, case_id = case["patient_id"], case["case_id"]
        if data.get("create_first") is True:
            visit = "ENC-" + identity(command_id, "first_visit")
            if c.execute("SELECT 1 FROM patients WHERE patient_id=?", (patient_id,)).fetchone():
                raise ValueError("Patient already exists. Select their registered visit")
            event = Event.new(
                patient_id,
                visit,
                "patient.registered",
                username,
                {"display_name": case["patient_name"]},
                command_id,
            )
            c.execute(
                "INSERT INTO patients(patient_id,display_name,created_at) VALUES (?,?,?)",
                (patient_id, case["patient_name"], event.received_at),
            )
            c.execute(
                "INSERT INTO encounters(encounter_id,patient_id,status,started_at) VALUES (?,?,?,?)",
                (visit, patient_id, "open", event.received_at),
            )
            self.repo.enqueue(c, event)
            self.repo.audit(
                c, username, "submit_registration", "Synthetic admission from insurance case", event=event
            )
        else:
            visit = text(data, "encounter_id")
        existing = selected_visit(c, patient_id, visit)
        if existing["display_name"] != case["patient_name"]:
            raise ValueError("The registered patient identity differs from the verified intake")
        require_available_visit(c, visit, case["policy_id"])
        c.execute(
            "UPDATE insurance_cases SET encounter_id=?,admission_date=? WHERE case_id=?",
            (visit, local_day(existing["started_at"]), case_id),
        )
        return "treatment" if case["stage"] == "await_admission" else case["stage"], {"encounter_id": visit}

    @staticmethod
    def _cancel_active_letters(c, case_id, reason):
        clock = today()
        c.execute(
            "UPDATE insurance_letters SET cancelled_on=?,cancellation_reason=? "
            "WHERE case_id=? AND cancelled_on IS NULL AND valid_through>=?",
            (clock, reason, case_id, clock),
        )

    def _application_action(self, c, case, action, data, command_id, username):
        case_id = case["case_id"]
        if action == "cancel_letter":
            prior = c.total_changes
            self._cancel_active_letters(c, case_id, text(data, "reason"))
            if c.total_changes == prior:
                raise ValueError("There is no active GL to cancel")
            return case["stage"], None
        app = latest(c, "insurance_applications", case_id, "round")
        if action in {"submit_application", "refresh_application"}:
            if data.get("confirmed") is not True:
                raise ValueError("Confirm review of the application")
            c.execute(
                "UPDATE insurance_applications SET status='submitted' WHERE application_id=?",
                (app["application_id"],),
            )
            self._queue(c, case_id, command_id, "evaluate_application")
            return "evaluating", None
        reason = text(data, "reason")
        decision = text(data, "decision")
        assessment = json.loads(
            c.execute(
                "SELECT content FROM insurance_medical_assessments WHERE assessment_id=?",
                (app["assessment_id"],),
            ).fetchone()[0]
        )
        current = evaluate(c, case, app, assessment, today())
        reviewed = json.loads(app["evaluation"])
        if current != reviewed:
            raise ValueError("Policy balance changed. Refresh the application and review the new findings")
        if decision not in {reviewed["outcome"], "additional_information_required", "rejected"}:
            raise ValueError("Decision exceeds the reviewed policy findings")
        justification = {
            "decision": decision,
            "reason": reason,
            "findings": reviewed["findings"],
            "policy_version": case["policy_version"],
            "assessor": username,
            "decided_at": utcnow(),
        }
        if decision == "additional_information_required":
            justification["information_requested"] = text(data, "information_requested")
        c.execute(
            "UPDATE insurance_applications SET status=?,decision=? WHERE application_id=?",
            (decision, json.dumps(justification), app["application_id"]),
        )
        if decision in {"approved", "conditionally_approved"}:
            self._issue_letter(c, case, app, assessment, reviewed, justification)
        uncovered = [
            line
            for line in reviewed["lines"]
            if decision == "rejected" or line["authorized_sen"] + line["copay_sen"] < line["estimate_sen"]
        ]
        return ("information" if decision == "additional_information_required" else "explain"), {
            **justification,
            "uncovered_items": [line["code"] for line in uncovered],
            "uncovered_medications": [
                line["code"]
                for line in uncovered
                if line["category"] == "medication" and decision != "additional_information_required"
            ],
        }

    def _issue_letter(self, c, case, app, assessment, reviewed, decision):
        reference = "SYN-GL-" + app["application_id"].upper()
        terms = json.loads(case["verification"])["terms"]
        end = authorization_end(app["admission_date"], assessment["stay_days"], terms["end"])
        if end < today():
            raise ValueError(f"The proposed authorization ended on {end}. Refresh the findings and review the case dates")
        earlier_letter = latest(c, "insurance_letters", case["case_id"], "issued_at")
        start = max(app["admission_date"], today()) if earlier_letter else app["admission_date"]
        self._cancel_active_letters(c, case["case_id"], "Superseded by " + reference)
        letter = {
            **reviewed,
            **decision,
            **{
                key: case[key]
                for key in ("case_id", "patient_id", "patient_name", "policy_id", "hospital", "member_ref")
            },
            "reference": reference,
            "admission_date": app["admission_date"],
            "diagnosis": assessment["diagnosis"],
            "valid_from": start,
            "valid_through": end,
            "issuer": terms["insurer"],
            "terms": terms,
        }
        c.execute(
            "INSERT INTO insurance_letters(reference,case_id,application_id,issued_at,valid_from,valid_through,content)"
            " VALUES (?,?,?,?,?,?,?)",
            (
                reference,
                case["case_id"],
                app["application_id"],
                decision["decided_at"],
                start,
                end,
                json.dumps(letter),
            ),
        )

    @staticmethod
    def _patient_action(c, case, action, data):
        destination = "treatment" if case["encounter_id"] else "await_admission"
        app = latest(c, "insurance_applications", case["case_id"], "round")
        evaluation = json.loads(app["evaluation"])
        if action == "explain":
            text(data, "reason")
            estimate = amount(data.get("estimate_sen"))
            exposure = app["status"] != "approved" or any(line["copay_sen"] for line in evaluation["lines"])
            if estimate == 0 and exposure and app["status"] != "approved":
                raise ValueError("Record an out-of-pocket estimate for the uncovered treatment")
            return ("financial_choice" if exposure else destination), {"estimate_sen": estimate}
        if action == "propose_alternative":
            code = text(data, "item_code").upper()
            terms = json.loads(case["verification"])["terms"]
            return "alternative_choice", {
                "item_code": code,
                "listed_in_policy": bool(terms and code in terms["items"]),
                "doctor_rationale": text(data, "reason"),
            }
        if action == "confirm_alternative":
            text(data, "reason")
            agreed = boolean(data, "witnessed")
            return ("information" if agreed else "financial_choice"), {
                "patient_id": case["patient_id"],
                "agreed": agreed,
            }
        choice = text(data, "choice")
        statement = text(data, "reason")
        consent = boolean(data, "witnessed")
        if not consent:
            raise ValueError("Confirm the simulated patient's witnessed statement")
        choices = {
            "self_pay": destination,
            "reconsider": "information",
            "alternative": "alternative_review",
            "postpone": "elective_deferred",
        }
        if choice not in choices:
            raise ValueError("Select a patient decision")
        if choice == "postpone" and not boolean(data, "elective"):
            raise ValueError("Postponement applies only to elective treatment")
        result = {"patient_id": case["patient_id"], "choice": choice, "statement": statement}
        if choice == "self_pay":
            result["estimate_sen"] = amount(data.get("estimate_sen"), minimum=1)
            result["affected_items"] = text(data, "affected_items")
        return choices[choice], result

    def _claim_action(self, c, case, action, data, command_id, username):
        case_id = case["case_id"]
        if action == "prepare_claim":
            return self._prepare_case_claim(c, case, data, command_id, username)
        claim = latest(c, "insurance_claims", case_id, "requested_at")
        if action in {"submit_claim", "refresh_claim"}:
            if data.get("confirmed") is not True:
                raise ValueError("Confirm review of the itemized bill")
            if action == "submit_claim":
                c.execute(
                    "UPDATE insurance_claims SET status='submitted',submitted_by=?,submitted_at=?,"
                    "updated_at=?,revision=revision+1 WHERE claim_id=?",
                    (username, utcnow(), utcnow(), claim["claim_id"]),
                )
            self._queue(c, case_id, command_id, "reconcile_claim")
            return "reconciling", None
        return self._settle_case_claim(c, case, claim, data, username)

    @staticmethod
    def _prepare_case_claim(c, case, data, command_id, username):
        reference = validate_reference(data.get("claim_reference"))
        purpose = text(data, "reason")
        if len(purpose) > 500:
            raise ValueError("Keep the claim purpose within 500 characters")
        items = []
        for idx, line in enumerate(entries(data, "items"), start=1):
            if not isinstance(line, dict):
                raise TypeError("Each billed item must be an object")
            service_date = day(line, "service_date")
            if not case["admission_date"] <= service_date <= local_day(case["treatment_completed_at"]):
                raise ValueError("Enter service dates within the documented treatment period")
            items.append(
                (
                    command_id,
                    idx,
                    text(line, "item_code").upper(),
                    service_date,
                    amount(line.get("billed_sen"), minimum=1),
                    validate_reference(line.get("evidence_ref")),
                )
            )
        total = amount(sum(item[-2] for item in items), minimum=1)
        now = utcnow()
        c.execute(
            "INSERT INTO insurance_claims(claim_id,patient_id,encounter_id,policy_id,eligibility_snapshot,"
            "claim_reference,amount_sen,purpose,confirmed,requested_by,requested_at,status,updated_at,case_id)"
            " VALUES (?,?,?,?,?,?,?,?,1,?,?,'prepared',?,?)",
            (
                command_id,
                case["patient_id"],
                case["encounter_id"],
                case["policy_id"],
                case["verification"],
                reference,
                total,
                purpose,
                username,
                now,
                now,
                case["case_id"],
            ),
        )
        c.executemany("INSERT INTO insurance_claim_items VALUES (?,?,?,?,?,?)", items)
        return "submit_claim", {"claim_id": command_id}

    @staticmethod
    def _settle_case_claim(c, case, claim, data, username):
        reason = text(data, "reason")
        previous = c.execute(
            "SELECT payload FROM insurance_case_events WHERE case_id=? AND kind='claim_reconciled' "
            "ORDER BY sequence DESC LIMIT 1",
            (case["case_id"],),
        ).fetchone()
        reviewed = json.loads(previous[0])["lines"]
        items = reconcile(c, case, claim_items(c, claim["claim_id"]), today())
        if reviewed != items:
            raise ValueError("Coverage balance changed. Refresh the claim and review the new findings")
        approvals = entries(data, "approved_amounts")
        if len(approvals) != len(items):
            raise ValueError("Enter the approved amount for every line item")
        lines = []
        for item, value in zip(items, approvals, strict=True):
            approved = amount(value)
            if approved > item["maximum_sen"]:
                raise ValueError("Approved amount exceeds the policy and GL maximum")
            patient = item["billed_sen"] - approved
            reviewed_copay = item["copay_sen"]
            covered_net = item["billed_sen"] - reviewed_copay
            copay = reviewed_copay * approved // covered_net if approved else 0
            lines.append(
                {
                    **item,
                    "approved_sen": approved,
                    "copay_sen": copay,
                    "rejected_sen": patient - copay,
                    "patient_sen": patient,
                }
            )
        total = sum(line["approved_sen"] for line in lines)
        rejected = sum(line["rejected_sen"] for line in lines)
        status = "rejected" if not total else "partially_approved" if rejected else "approved"
        decision = {
            "approved_sen": total,
            "rejected_sen": rejected,
            "copay_sen": sum(line["copay_sen"] for line in lines),
            "patient_sen": claim["amount_sen"] - total,
            "reason": reason,
            "lines": lines,
        }
        c.execute(
            "UPDATE insurance_claims SET decided_at=?,updated_at=?,decided_by=?,status=?,settlement=?,"
            "revision=revision+1 WHERE claim_id=?",
            (utcnow(), utcnow(), username, status, json.dumps(decision), claim["claim_id"]),
        )
        return "closed", {**decision, "status": status}
