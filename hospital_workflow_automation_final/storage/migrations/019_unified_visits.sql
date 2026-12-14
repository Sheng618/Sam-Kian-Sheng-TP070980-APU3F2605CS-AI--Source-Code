ALTER TABLE appointments ADD COLUMN is_simulation INTEGER NOT NULL DEFAULT 0 CHECK(is_simulation IN (0,1));
UPDATE appointments SET is_simulation=1 WHERE EXISTS (
 SELECT 1 FROM simulation_runs r WHERE r.encounter_id=appointments.encounter_id
);
DROP INDEX confirmed_slot;
CREATE UNIQUE INDEX confirmed_slot ON appointments(is_simulation,resource,slot) WHERE status='confirmed';
PRAGMA user_version=19;
