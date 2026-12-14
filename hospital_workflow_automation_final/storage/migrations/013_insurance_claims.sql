-- Staff-recorded claims retain eligibility context; no insurer or payment integration.
CREATE TABLE insurance_claims (
 claim_id TEXT PRIMARY KEY,
 patient_id TEXT NOT NULL REFERENCES patients(patient_id), encounter_id TEXT NOT NULL,
 eligibility_request_id TEXT NOT NULL REFERENCES insurance_checks(request_id),
 policy_id TEXT NOT NULL,
 eligibility_snapshot TEXT NOT NULL CHECK(json_valid(eligibility_snapshot)),
 claim_reference TEXT NOT NULL COLLATE NOCASE CHECK(length(trim(claim_reference)) BETWEEN 1 AND 120),
 amount_sen INTEGER NOT NULL CHECK(typeof(amount_sen)='integer' AND amount_sen BETWEEN 1 AND 9007199254740991),
 purpose TEXT NOT NULL CHECK(length(trim(purpose)) BETWEEN 1 AND 500),
 confirmed INTEGER NOT NULL CHECK(confirmed=1),
 requested_by TEXT NOT NULL REFERENCES users(username), requested_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('requested','submitted','approved','rejected','cancelled')),
 revision INTEGER NOT NULL DEFAULT 1 CHECK(typeof(revision)='integer' AND revision>=1), updated_at TEXT NOT NULL,
 submitted_by TEXT REFERENCES users(username), submitted_at TEXT,
 decided_by TEXT REFERENCES users(username), decided_at TEXT,
 cancelled_by TEXT REFERENCES users(username), cancelled_at TEXT,
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 UNIQUE(encounter_id,claim_reference),
 CHECK((submitted_by IS NULL)=(submitted_at IS NULL)),
 CHECK((decided_by IS NULL)=(decided_at IS NULL)),
 CHECK((cancelled_by IS NULL)=(cancelled_at IS NULL)),
 CHECK((status='cancelled')=(cancelled_at IS NOT NULL)),
 CHECK((status IN ('approved','rejected'))=(decided_at IS NOT NULL)),
 CHECK((status='requested' AND submitted_at IS NULL)
    OR (status IN ('submitted','approved','rejected') AND submitted_at IS NOT NULL)
    OR status='cancelled')
);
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
PRAGMA user_version = 13;
