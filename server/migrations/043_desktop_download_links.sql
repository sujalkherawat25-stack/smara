-- One-time links that let a person who already uses Smara in chat download the Windows app (Smara Desktop).
-- Only the hash of the random token is kept. A link works a few times at most (a download that broke half-way can be retried)
-- and for 24 hours. No address of the person's connection and no message text is kept here.
CREATE TABLE IF NOT EXISTS desktop_download_links (
    token_hash  text PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    expires_at  timestamptz NOT NULL,
    uses        integer NOT NULL DEFAULT 0,
    max_uses    integer NOT NULL DEFAULT 3,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS desktop_download_links_tenant ON desktop_download_links (tenant_id, created_at);
