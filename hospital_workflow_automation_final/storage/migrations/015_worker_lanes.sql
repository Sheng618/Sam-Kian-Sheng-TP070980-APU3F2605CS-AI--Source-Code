ALTER TABLE worker_runtime ADD COLUMN lanes_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(lanes_json));
PRAGMA user_version = 15;
