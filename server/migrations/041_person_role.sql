-- Who the person is, in a form every part of Smara can read: a role (student, job, business, ca, ...) and one short line about
-- what they do. Smara works the role out from what they ask and confirms it lightly; `role_confirmed` says whether they agreed.
-- `brief_offered` records that the opt-in brief for this role was offered once, so it is never offered again.
ALTER TABLE owner_prefs ADD COLUMN IF NOT EXISTS role text NOT NULL DEFAULT '' CHECK (char_length(role) <= 40);
ALTER TABLE owner_prefs ADD COLUMN IF NOT EXISTS about text NOT NULL DEFAULT '' CHECK (char_length(about) <= 240);
ALTER TABLE owner_prefs ADD COLUMN IF NOT EXISTS role_confirmed boolean NOT NULL DEFAULT false;
ALTER TABLE owner_prefs ADD COLUMN IF NOT EXISTS brief_offered boolean NOT NULL DEFAULT false;
