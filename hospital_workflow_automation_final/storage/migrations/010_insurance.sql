-- Additive eligibility storage; retain legacy generic API records and saved handovers unchanged.
CREATE TABLE insurance_checks (
 request_id TEXT PRIMARY KEY REFERENCES api_requests(request_id),
 event_id TEXT NOT NULL UNIQUE REFERENCES workflow_events(event_id),
 patient_id TEXT NOT NULL REFERENCES patients(patient_id), encounter_id TEXT NOT NULL,
 policy_id TEXT NOT NULL CHECK(policy_id GLOB 'SYN-POL-*'),
 scenario TEXT NOT NULL CHECK(scenario IN ('normal','timeout','server_error','malformed_response')),
 requested_by TEXT NOT NULL REFERENCES users(username), requested_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','eligible','ineligible','unknown','failed')),
 reason_code TEXT, result_reason TEXT, failure_code TEXT, failure_reason TEXT, completed_at TEXT,
 CHECK(request_id=event_id),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 CHECK((status='pending' AND completed_at IS NULL AND reason_code IS NULL AND result_reason IS NULL AND failure_code IS NULL AND failure_reason IS NULL)
 OR (status='failed' AND completed_at IS NOT NULL AND reason_code IS NULL AND result_reason IS NULL AND failure_code IS NOT NULL AND failure_reason IS NOT NULL)
 OR (status IN ('eligible','ineligible','unknown') AND completed_at IS NOT NULL AND reason_code IS NOT NULL AND result_reason IS NOT NULL AND failure_code IS NULL AND failure_reason IS NULL)),
 CHECK(reason_code IS NULL OR (status='eligible' AND reason_code='active_demo_policy')
 OR (status='ineligible' AND reason_code='inactive_demo_policy')
 OR (status='unknown' AND reason_code IN ('eligibility_unconfirmed','policy_not_found'))),
 CHECK(failure_code IS NULL OR failure_code IN ('timeout','connection_error','server_error','invalid_response','invalid_request','unexpected_http_status'))
);
CREATE INDEX insurance_encounter ON insurance_checks(encounter_id,requested_at);
CREATE TABLE insurance_history (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT,
 request_id TEXT NOT NULL REFERENCES insurance_checks(request_id),
 status TEXT NOT NULL CHECK(status IN ('pending','eligible','ineligible','unknown','failed')),
 recorded_at TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
 UNIQUE(request_id,status)
);
PRAGMA user_version = 10;
