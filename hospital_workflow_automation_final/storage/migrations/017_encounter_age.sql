ALTER TABLE encounters ADD COLUMN age_years INTEGER
 CHECK(age_years IS NULL OR (typeof(age_years)='integer' AND age_years BETWEEN 0 AND 9007199254740991));
ALTER TABLE encounters ADD COLUMN age_revision INTEGER NOT NULL DEFAULT 0 CHECK(age_revision>=0);

-- Schema 16 assigned age 50 to every generated simulation snapshot.
UPDATE encounters SET age_years=50 WHERE encounter_id IN (SELECT encounter_id FROM simulation_runs);

CREATE TABLE encounter_age_changes (
 command_id TEXT PRIMARY KEY, encounter_id TEXT NOT NULL REFERENCES encounters(encounter_id),
 actor TEXT NOT NULL REFERENCES users(username), expected_revision INTEGER NOT NULL,
 previous_age_years INTEGER, age_years INTEGER, reason TEXT NOT NULL, recorded_at TEXT NOT NULL,
 UNIQUE(encounter_id,expected_revision)
);
PRAGMA user_version=17;
