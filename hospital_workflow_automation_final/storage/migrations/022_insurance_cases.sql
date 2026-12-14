CREATE TABLE insurance_staff_roles (
 username TEXT PRIMARY KEY REFERENCES users(username),
 role TEXT NOT NULL CHECK(role IN ('doctor','insurer_assessor'))
);
CREATE TABLE insurance_policies (
 policy_id TEXT NOT NULL, version INTEGER NOT NULL, terms TEXT NOT NULL CHECK(json_valid(terms)),
 PRIMARY KEY(policy_id,version)
);
INSERT INTO insurance_policies VALUES
 ('SYN-POL-000',1,'{"insurer":"Synthetic Mutual","start":"2025-01-01","end":"2099-12-31","hospitalization":true,"waiting_days":30,"network":["SIM-HOSPITAL"],"exclusions":["COSMETIC"],"preexisting_exclusions":["PREEXISTING"],"items":["WARD","CONSULT","PROC-A","PROC-B","LAB-A","MED-DEMO-A","MED-DEMO-B","EQUIP-A"],"annual_sen":500000,"lifetime_sen":2000000,"copay_percent":10}'),
 ('SYN-POL-001',1,'{"insurer":"Synthetic Mutual","start":"2020-01-01","end":"2024-12-31","hospitalization":true,"waiting_days":30,"network":["SIM-HOSPITAL"],"exclusions":["COSMETIC"],"preexisting_exclusions":["PREEXISTING"],"items":["WARD","PROC-A"],"annual_sen":500000,"lifetime_sen":2000000,"copay_percent":0}'),
 ('SYN-POL-003',1,'{"insurer":"Synthetic Mutual","start":"2025-01-01","end":"2099-12-31","hospitalization":true,"waiting_days":30,"network":["SIM-HOSPITAL"],"exclusions":["COSMETIC"],"preexisting_exclusions":["PREEXISTING"],"items":["WARD","PROC-A","LAB-A"],"annual_sen":10000,"lifetime_sen":20000,"copay_percent":20}');
CREATE TABLE insurance_memberships (
 policy_id TEXT NOT NULL, policy_version INTEGER NOT NULL, patient_id TEXT NOT NULL,
 member_ref TEXT NOT NULL, enrolled_on TEXT NOT NULL,
 PRIMARY KEY(policy_id,policy_version,patient_id), UNIQUE(policy_id,policy_version,member_ref),
 FOREIGN KEY(policy_id,policy_version) REFERENCES insurance_policies(policy_id,version)
);
CREATE TABLE insurance_cases (
 case_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL, patient_name TEXT NOT NULL,
 encounter_id TEXT, policy_id TEXT NOT NULL, policy_version INTEGER,
 member_ref TEXT NOT NULL, intake TEXT NOT NULL CHECK(intake IN ('planned','admitted','emergency')),
 admission_date TEXT NOT NULL, hospital TEXT NOT NULL,
 liaison TEXT NOT NULL REFERENCES users(username), doctor TEXT NOT NULL REFERENCES users(username),
 assessor TEXT NOT NULL REFERENCES users(username), appointment_id TEXT REFERENCES appointments(appointment_id),
 stage TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL,
 verification TEXT CHECK(verification IS NULL OR json_valid(verification)),
 stabilized_at TEXT, treatment_completed_at TEXT,
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 FOREIGN KEY(policy_id,policy_version) REFERENCES insurance_policies(policy_id,version)
);
CREATE UNIQUE INDEX insurance_case_active_visit ON insurance_cases(encounter_id,policy_id)
 WHERE stage <> 'closed';
CREATE TABLE insurance_case_events (
 sequence INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
 case_id TEXT NOT NULL REFERENCES insurance_cases(case_id),
 source_id TEXT REFERENCES insurance_case_events(event_id),
 actor TEXT NOT NULL, recipient TEXT NOT NULL, kind TEXT NOT NULL, recorded_at TEXT NOT NULL,
 payload TEXT NOT NULL CHECK(json_valid(payload)),
 status TEXT NOT NULL CHECK(status IN ('pending','completed','failed'))
);
CREATE INDEX insurance_case_event_pending ON insurance_case_events(status,sequence);
CREATE INDEX insurance_case_event_case ON insurance_case_events(case_id,sequence);
CREATE TABLE insurance_medical_assessments (
 assessment_id TEXT PRIMARY KEY REFERENCES insurance_case_events(event_id),
 case_id TEXT NOT NULL REFERENCES insurance_cases(case_id),
 version INTEGER NOT NULL, status TEXT NOT NULL CHECK(status IN ('draft','submitted','finalized')),
 content TEXT NOT NULL CHECK(json_valid(content)), UNIQUE(case_id,version)
);
CREATE TABLE insurance_applications (
 application_id TEXT PRIMARY KEY REFERENCES insurance_case_events(event_id),
 case_id TEXT NOT NULL REFERENCES insurance_cases(case_id),
 assessment_id TEXT NOT NULL REFERENCES insurance_medical_assessments(assessment_id),
 round INTEGER NOT NULL, status TEXT NOT NULL, admission_date TEXT NOT NULL,
 evaluation TEXT CHECK(evaluation IS NULL OR json_valid(evaluation)),
 decision TEXT CHECK(decision IS NULL OR json_valid(decision)),
 UNIQUE(case_id,round)
);
CREATE TABLE insurance_letters (
 reference TEXT PRIMARY KEY,
 case_id TEXT NOT NULL REFERENCES insurance_cases(case_id),
 application_id TEXT NOT NULL UNIQUE REFERENCES insurance_applications(application_id),
 issued_at TEXT NOT NULL, valid_from TEXT NOT NULL, valid_through TEXT NOT NULL,
 cancelled_on TEXT, cancellation_reason TEXT,
 content TEXT NOT NULL CHECK(json_valid(content))
);

-- Preserve identifiers, history order, and all legacy claim columns.
ALTER TABLE insurance_claim_history RENAME TO insurance_claim_history_v21;
ALTER TABLE insurance_claims RENAME TO insurance_claims_v21;
DROP INDEX insurance_claim_encounter;
CREATE TABLE insurance_claims (
 claim_id TEXT PRIMARY KEY,
 patient_id TEXT NOT NULL REFERENCES patients(patient_id), encounter_id TEXT NOT NULL,
 eligibility_request_id TEXT REFERENCES insurance_checks(request_id),
 policy_id TEXT NOT NULL, eligibility_snapshot TEXT NOT NULL CHECK(json_valid(eligibility_snapshot)),
 claim_reference TEXT NOT NULL COLLATE NOCASE CHECK(length(trim(claim_reference)) BETWEEN 1 AND 120),
 amount_sen INTEGER NOT NULL CHECK(typeof(amount_sen)='integer' AND amount_sen BETWEEN 1 AND 9007199254740991),
 purpose TEXT NOT NULL CHECK(length(trim(purpose)) BETWEEN 1 AND 500),
 confirmed INTEGER NOT NULL CHECK(confirmed=1),
 requested_by TEXT NOT NULL REFERENCES users(username), requested_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('requested','prepared','submitted','approved','partially_approved','rejected','cancelled')),
 revision INTEGER NOT NULL DEFAULT 1 CHECK(typeof(revision)='integer' AND revision>=1), updated_at TEXT NOT NULL,
 submitted_by TEXT REFERENCES users(username), submitted_at TEXT,
 decided_by TEXT REFERENCES users(username), decided_at TEXT,
 cancelled_by TEXT REFERENCES users(username), cancelled_at TEXT,
 case_id TEXT UNIQUE REFERENCES insurance_cases(case_id),
 settlement TEXT CHECK(settlement IS NULL OR json_valid(settlement)),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 UNIQUE(encounter_id,claim_reference),
 CHECK((case_id IS NULL)=(eligibility_request_id IS NOT NULL)),
 CHECK((submitted_by IS NULL)=(submitted_at IS NULL)),
 CHECK((decided_by IS NULL)=(decided_at IS NULL)),
 CHECK((cancelled_by IS NULL)=(cancelled_at IS NULL)),
 CHECK((status='cancelled')=(cancelled_at IS NOT NULL)),
 CHECK((status IN ('approved','partially_approved','rejected'))=(decided_at IS NOT NULL)),
 CHECK((status IN ('requested','prepared') AND submitted_at IS NULL)
    OR (status IN ('submitted','approved','partially_approved','rejected') AND submitted_at IS NOT NULL)
    OR status='cancelled')
);
INSERT INTO insurance_claims SELECT old.*,NULL,NULL FROM insurance_claims_v21 old;
CREATE INDEX insurance_claim_encounter ON insurance_claims(encounter_id,status,requested_at);
CREATE TABLE insurance_claim_history (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT,
 command_id TEXT NOT NULL UNIQUE,
 claim_id TEXT NOT NULL REFERENCES insurance_claims(claim_id),
 actor TEXT NOT NULL REFERENCES users(username),
 action TEXT NOT NULL CHECK(action IN ('requested','submit','approve','reject','cancel')),
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 500), recorded_at TEXT NOT NULL,
 previous_state TEXT, new_state TEXT NOT NULL, command_payload TEXT NOT NULL
);
INSERT INTO insurance_claim_history SELECT * FROM insurance_claim_history_v21;
DROP TABLE insurance_claim_history_v21;
DROP TABLE insurance_claims_v21;
CREATE TABLE insurance_claim_items (
 claim_id TEXT NOT NULL REFERENCES insurance_claims(claim_id), position INTEGER NOT NULL,
 item_code TEXT NOT NULL, service_date TEXT NOT NULL, billed_sen INTEGER NOT NULL CHECK(billed_sen>0),
 evidence_ref TEXT NOT NULL, PRIMARY KEY(claim_id,position)
);
PRAGMA user_version = 22;
