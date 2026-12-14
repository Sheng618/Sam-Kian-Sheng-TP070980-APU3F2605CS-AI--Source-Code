CREATE TABLE observation_batches (
 event_id TEXT PRIMARY KEY REFERENCES workflow_events(event_id),
 snapshot TEXT NOT NULL CHECK(json_valid(snapshot)), submitted_by TEXT NOT NULL REFERENCES users(username)
);
ALTER TABLE observations ADD COLUMN batch_event_id TEXT REFERENCES observation_batches(event_id);
ALTER TABLE observations ADD COLUMN value_json TEXT CHECK(value_json IS NULL OR json_valid(value_json));
ALTER TABLE observations ADD COLUMN available_at TEXT;
CREATE UNIQUE INDEX observation_batch_kind ON observations(batch_event_id,kind);
CREATE UNIQUE INDEX prediction_event ON risk_predictions(event_id);
ALTER TABLE alerts RENAME TO alerts_v1;
CREATE TABLE alerts (
 alert_id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES workflow_events(event_id),
 alert_key TEXT NOT NULL UNIQUE, indicator TEXT NOT NULL,
 urgency TEXT CHECK(urgency IN ('low','medium','high','critical')),
 status TEXT NOT NULL CHECK(status IN ('open','acknowledged','resolved')),
 owner TEXT REFERENCES users(username), required_action TEXT NOT NULL,
 created_at TEXT NOT NULL, acknowledged_by TEXT REFERENCES users(username), acknowledged_at TEXT,
 prediction_id TEXT REFERENCES risk_predictions(prediction_id),
 kind TEXT NOT NULL DEFAULT 'urgency' CHECK(kind IN ('urgency','review')),
 revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),
 evidence TEXT CHECK(evidence IS NULL OR json_valid(evidence)),
 signature TEXT,
 staff_urgency TEXT CHECK(staff_urgency IN ('low','medium','high','critical')),
 CHECK((kind='urgency' AND urgency IS NOT NULL) OR (kind='review' AND urgency IS NULL))
);
INSERT INTO alerts (alert_id,event_id,alert_key,indicator,urgency,status,owner,required_action,
 created_at,acknowledged_by,acknowledged_at)
 SELECT alert_id,event_id,alert_key,indicator,urgency,status,owner,required_action,
 created_at,acknowledged_by,acknowledged_at FROM alerts_v1;
DROP TABLE alerts_v1;
ALTER TABLE staff_decisions ADD COLUMN alert_id TEXT REFERENCES alerts(alert_id);
CREATE UNIQUE INDEX one_final_alert_decision ON staff_decisions(alert_id);
PRAGMA user_version = 2;
