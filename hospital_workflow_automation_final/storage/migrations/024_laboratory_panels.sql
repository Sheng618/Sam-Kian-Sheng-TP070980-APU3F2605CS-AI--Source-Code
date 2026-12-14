CREATE TEMP TABLE saved_lab_history AS SELECT * FROM lab_history;
DROP TABLE lab_history;

CREATE TABLE lab_results_v24 (
 result_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 encounter_id TEXT NOT NULL, test_name TEXT NOT NULL, value REAL, unit TEXT,
 status TEXT NOT NULL, updated_at TEXT NOT NULL,
 request_event_id TEXT UNIQUE REFERENCES workflow_events(event_id),
 requested_by TEXT REFERENCES users(username), requested_at TEXT, completed_at TEXT,
 failure_reason TEXT, simulation_outcome TEXT CHECK(simulation_outcome IN ('released','failed')),
 panel_code TEXT CHECK(panel_code IN ('fbc','rft','crp','glucose')),
 lab_priority TEXT CHECK(lab_priority IN ('routine','urgent')),
 revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),
 specimen TEXT CHECK(specimen IS NULL OR json_type(specimen)='object'),
 measurements TEXT CHECK(measurements IS NULL OR json_type(measurements)='object'),
 sample_scenario TEXT CHECK(sample_scenario IN ('normal','abnormal','critical')),
 verified_by TEXT REFERENCES users(username),
 release_event_id TEXT UNIQUE REFERENCES workflow_events(event_id),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 CHECK((panel_code IS NULL AND status IN ('pending','released','failed')
   AND lab_priority IS NULL AND revision=0 AND specimen IS NULL AND measurements IS NULL
   AND sample_scenario IS NULL AND verified_by IS NULL AND release_event_id IS NULL
   AND (request_event_id IS NULL OR (
     result_id=request_event_id AND requested_by IS NOT NULL AND requested_at IS NOT NULL
     AND simulation_outcome IS NOT NULL AND unit IS NOT NULL
     AND ((status='pending' AND value IS NULL AND completed_at IS NULL AND failure_reason IS NULL)
       OR (status='released' AND value IS NOT NULL AND completed_at IS NOT NULL AND failure_reason IS NULL)
       OR (status='failed' AND value IS NULL AND completed_at IS NOT NULL
           AND failure_reason IS NOT NULL AND length(trim(failure_reason))>0))
   ))) OR (panel_code IS NOT NULL AND lab_priority IS NOT NULL AND revision>0
   AND request_event_id IS NOT NULL AND result_id=request_event_id AND requested_by IS NOT NULL
   AND requested_at IS NOT NULL AND simulation_outcome IS NULL AND value IS NULL AND unit IS NULL
   AND failure_reason IS NULL
   AND status IN ('requested','specimen_collected','specimen_received','processing',
                  'pending_verification','released','rejected','cancelled')
   AND (status IN ('requested','cancelled') OR specimen IS NOT NULL)
   AND (status NOT IN ('pending_verification','released') OR measurements IS NOT NULL)
   AND (status IN ('released','cancelled'))=(completed_at IS NOT NULL)
   AND (status='released')=(verified_by IS NOT NULL)
   AND (status='released')=(release_event_id IS NOT NULL)))
);
INSERT INTO lab_results_v24 (result_id,patient_id,encounter_id,test_name,value,unit,status,updated_at,
 request_event_id,requested_by,requested_at,completed_at,failure_reason,simulation_outcome)
 SELECT result_id,patient_id,encounter_id,test_name,value,unit,status,updated_at,request_event_id,
 requested_by,requested_at,completed_at,failure_reason,simulation_outcome FROM lab_results;
DROP TABLE lab_results;
ALTER TABLE lab_results_v24 RENAME TO lab_results;
CREATE INDEX lab_encounter ON lab_results(encounter_id,requested_at);

CREATE TABLE lab_history (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, history_id TEXT NOT NULL UNIQUE,
 result_id TEXT NOT NULL REFERENCES lab_results(result_id),
 event_id TEXT REFERENCES workflow_events(event_id), previous_status TEXT, status TEXT NOT NULL,
 value REAL, unit TEXT, failure_reason TEXT, recorded_at TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
 action TEXT, revision INTEGER, specimen TEXT CHECK(specimen IS NULL OR json_type(specimen)='object'),
 measurements TEXT CHECK(measurements IS NULL OR json_type(measurements)='object'), sample_scenario TEXT,
 CHECK((action IS NULL AND revision IS NULL AND (previous_status IS NULL OR previous_status='pending')
   AND status IN ('pending','released','failed')) OR (action IS NOT NULL AND revision IS NOT NULL AND revision>0
   AND event_id IS NOT NULL AND status IN ('requested','specimen_collected','specimen_received','processing',
                                           'pending_verification','released','rejected','cancelled')))
);
INSERT INTO lab_history (sequence,history_id,result_id,event_id,previous_status,status,value,unit,
 failure_reason,recorded_at,actor,reason) SELECT * FROM saved_lab_history ORDER BY sequence;
DROP TABLE saved_lab_history;
CREATE UNIQUE INDEX lab_legacy_history_status ON lab_history(result_id,status) WHERE action IS NULL;
CREATE UNIQUE INDEX lab_history_command ON lab_history(event_id) WHERE action IS NOT NULL;
CREATE UNIQUE INDEX lab_history_revision ON lab_history(result_id,revision);

ALTER TABLE alerts ADD COLUMN lab_result_id TEXT REFERENCES lab_results(result_id);
ALTER TABLE alerts ADD COLUMN lab_review_kind TEXT CHECK(lab_review_kind IN ('finding','recollection'));
ALTER TABLE alerts ADD COLUMN lab_severity TEXT CHECK(lab_severity IN ('high','critical'));
CREATE INDEX lab_reviews_by_result ON alerts(lab_result_id,lab_review_kind) WHERE lab_result_id IS NOT NULL;
PRAGMA user_version = 24;
