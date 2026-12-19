-- Two things Smara may add to an answer by itself, each with a limit kept here so it never turns into nagging.
-- `suggest`: the person allows one short next-step suggestion after a finished task ('suggestions off' stops them).
-- `suggest_at`: how many messages the person had sent when a suggestion was last allowed, so they come at most every few messages.
-- `skill_offer_at` / `skill_offers`: when Smara last offered to remember how it did a task the person asked for again, and how
-- many times; offers stop after a few that were never taken up.
ALTER TABLE owner_prefs ADD COLUMN IF NOT EXISTS suggest boolean NOT NULL DEFAULT true;
ALTER TABLE owner_prefs ADD COLUMN IF NOT EXISTS suggest_at integer NOT NULL DEFAULT 0;
ALTER TABLE owner_prefs ADD COLUMN IF NOT EXISTS skill_offer_at timestamptz;
ALTER TABLE owner_prefs ADD COLUMN IF NOT EXISTS skill_offers integer NOT NULL DEFAULT 0;
