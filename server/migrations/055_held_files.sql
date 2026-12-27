-- A file for the owner that WhatsApp could not carry yet (their 24-hour window was closed). It waits here, next to its 'held' row
-- in outbound_messages (same msg_id), and goes out the moment they reply; then it is removed. Files older than HELD_FILE_DAYS are
-- dropped when the next one is held (src/loop/owner_channel.py).
CREATE TABLE IF NOT EXISTS held_files (
    msg_id      text PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    data        bytea NOT NULL CHECK (octet_length(data) <= 47185920),
    filename    text NOT NULL,
    mime        text NOT NULL,
    caption     text NOT NULL DEFAULT '',
    ref         text,
    created_at  timestamptz NOT NULL DEFAULT now()
);
