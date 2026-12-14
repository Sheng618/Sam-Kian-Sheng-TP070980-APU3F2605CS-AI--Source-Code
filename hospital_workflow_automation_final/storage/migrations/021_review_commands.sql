CREATE TABLE alert_review_commands (
 command_id TEXT PRIMARY KEY, alert_id TEXT NOT NULL REFERENCES alerts(alert_id),
 actor TEXT NOT NULL REFERENCES users(username), actor_role TEXT NOT NULL,
 action TEXT NOT NULL CHECK(action IN ('acknowledge','decide','transfer')), recorded_at TEXT NOT NULL,
 command_payload TEXT NOT NULL CHECK(json_valid(command_payload)),
 previous_state TEXT NOT NULL CHECK(json_valid(previous_state)),
 new_state TEXT NOT NULL CHECK(json_valid(new_state)),
 evidence TEXT NOT NULL CHECK(json_valid(evidence))
);
CREATE INDEX alert_review_commands_by_source ON alert_review_commands(alert_id,recorded_at);
PRAGMA user_version=21;
