-- The original liaison was always the authenticated case creator.
ALTER TABLE insurance_cases RENAME COLUMN liaison TO created_by;
ALTER TABLE insurance_cases ADD COLUMN historical_assessor TEXT REFERENCES users(username);
UPDATE insurance_cases SET historical_assessor=assessor;
ALTER TABLE insurance_cases DROP COLUMN assessor;
ALTER TABLE insurance_cases ADD COLUMN officer TEXT REFERENCES users(username);

-- Preserve the stage and all signed records. An unassigned open case waits for an administrator.
UPDATE insurance_cases SET officer=(
    SELECT u.username FROM users u LEFT JOIN insurance_staff_roles s USING(username)
    WHERE u.username=insurance_cases.created_by AND u.active=1 AND COALESCE(s.role,u.role)='insurance'
), revision=revision+1
WHERE stage<>'closed';
PRAGMA user_version = 23;
