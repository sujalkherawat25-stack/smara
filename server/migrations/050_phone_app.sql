-- Smara for Android: the third channel beside WhatsApp and Telegram. The phone signs in like Smara for Windows does (the
-- person's own chat confirms a code) but gets only its own token: no browser-helper token, no approvals token, no model access.
CREATE TABLE IF NOT EXISTS app_devices (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name         text NOT NULL,
    token_hash   text NOT NULL UNIQUE,
    push_token   text,                              -- Firebase address of this phone; NULL: no push, the app asks by itself
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    revoked_at   timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_devices_tenant ON app_devices (tenant_id) WHERE revoked_at IS NULL;

ALTER TABLE desktop_logins ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'pc' CHECK (kind IN ('pc', 'phone'));

-- Kept on the account so that choosing a channel needs no extra question: is a phone signed in, and can one be woken.
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS app_linked boolean NOT NULL DEFAULT false;
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS app_push boolean NOT NULL DEFAULT false;

-- The buttons under a message, so a card sent on any channel can be answered in the app; tapped: the one that was chosen.
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS buttons jsonb;
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS tapped text;
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS file jsonb;       -- {"token", "name", "mime", "bytes"} of a file sent to the app

-- "This answer is wrong or harmful", told from inside the app (Google Play asks every AI app for this).
CREATE TABLE IF NOT EXISTS app_reports (
    id          bigserial PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    message_id  bigint NOT NULL,
    reason      text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, message_id)
);
