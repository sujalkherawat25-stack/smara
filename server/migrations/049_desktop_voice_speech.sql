-- One row per answer Smara Desktop asked Smara to say out loud (voice mode or Read aloud) for a person with no speech key of
-- their own. It exists to enforce a daily cap per person and to make the cost visible. No text, no audio and no address is kept.
CREATE TABLE IF NOT EXISTS desktop_voice_speech (
    id          bigserial PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    chars       integer NOT NULL,
    ok          boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS desktop_voice_speech_tenant ON desktop_voice_speech (tenant_id, created_at);
