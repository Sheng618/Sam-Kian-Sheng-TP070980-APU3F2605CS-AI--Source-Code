ALTER TABLE lab_results RENAME TO lab_results_v2;
CREATE TABLE lab_results (
 result_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 encounter_id TEXT NOT NULL, test_name TEXT NOT NULL, value REAL, unit TEXT,
 status TEXT NOT NULL CHECK(status IN ('pending','released','failed')), updated_at TEXT NOT NULL,
 request_event_id TEXT UNIQUE REFERENCES workflow_events(event_id),
 requested_by TEXT REFERENCES users(username), requested_at TEXT, completed_at TEXT,
 failure_reason TEXT, simulation_outcome TEXT CHECK(simulation_outcome IN ('released','failed')),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 CHECK(request_event_id IS NULL OR (
   result_id=request_event_id AND requested_by IS NOT NULL AND requested_at IS NOT NULL
   AND simulation_outcome IS NOT NULL AND unit IS NOT NULL
   AND ((status='pending' AND value IS NULL AND completed_at IS NULL AND failure_reason IS NULL)
     OR (status='released' AND value IS NOT NULL AND completed_at IS NOT NULL AND failure_reason IS NULL)
     OR (status='failed' AND value IS NULL AND completed_at IS NOT NULL
         AND failure_reason IS NOT NULL AND length(trim(failure_reason))>0))
 ))
);
INSERT INTO lab_results (result_id,patient_id,encounter_id,test_name,value,unit,status,updated_at)
 SELECT result_id,patient_id,encounter_id,test_name,value,unit,status,updated_at FROM lab_results_v2;
DROP TABLE lab_results_v2;
CREATE INDEX lab_encounter ON lab_results(encounter_id,requested_at);
CREATE TABLE lab_history (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, history_id TEXT NOT NULL UNIQUE,
 result_id TEXT NOT NULL REFERENCES lab_results(result_id),
 event_id TEXT REFERENCES workflow_events(event_id),
 previous_status TEXT CHECK(previous_status IS NULL OR previous_status='pending'),
 status TEXT NOT NULL CHECK(status IN ('pending','released','failed')),
 value REAL, unit TEXT, failure_reason TEXT, recorded_at TEXT NOT NULL,
 actor TEXT NOT NULL, reason TEXT NOT NULL,
 UNIQUE(result_id,status)
);
INSERT INTO lab_history (history_id,result_id,status,value,unit,recorded_at,actor,reason)
 SELECT 'import:' || result_id,result_id,status,value,unit,updated_at,'migration',
 'Imported existing lab state; earlier transition history is unavailable' FROM lab_results;
PRAGMA user_version = 3;

