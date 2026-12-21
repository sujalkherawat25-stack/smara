-- Which version of Smara for Android each signed-in phone runs, from the app's own User-Agent (Smara-Android/<version>).
-- Shown on the operator dashboard next to the downloads, so the owner can see who still runs an old version.
ALTER TABLE app_devices ADD COLUMN IF NOT EXISTS app_version text;
