-- One row per voice clip that Smara Desktop sent to Smara to be turned into text (the person had no speech key of their own).
-- It exists to enforce a daily cap per person and to make the cost visible. No audio, no text and no address is kept here.
CREATE TABLE IF NOT EXISTS desktop_voice_clips (
    id          bigserial PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    audio_bytes integer NOT NULL,
    ok          boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS desktop_voice_clips_tenant ON desktop_voice_clips (tenant_id, created_at);
