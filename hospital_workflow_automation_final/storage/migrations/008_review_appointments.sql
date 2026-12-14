CREATE TABLE appointment_review_links (
 appointment_id TEXT PRIMARY KEY REFERENCES appointments(appointment_id),
 source_alert_id TEXT NOT NULL REFERENCES alerts(alert_id),
 source_decision_id TEXT NOT NULL REFERENCES staff_decisions(decision_id),
 source_alert_revision INTEGER NOT NULL CHECK(source_alert_revision>=0),
 reviewed_priority TEXT NOT NULL CHECK(reviewed_priority IN ('low','medium','high','critical')),
 linked_by TEXT NOT NULL REFERENCES users(username), linked_at TEXT NOT NULL
);
CREATE INDEX review_appointments_by_alert ON appointment_review_links(source_alert_id);
PRAGMA user_version = 8;
