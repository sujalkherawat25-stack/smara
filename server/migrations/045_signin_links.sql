-- One-time links that let a person sign in to a site themselves, in a live view of Smara's cloud browser on their phone.
-- Only a hash of the link is kept. Nothing the person types is stored anywhere; the resulting cookies are kept encrypted in
-- the vault (secret 'browser_state'), never here.
CREATE TABLE IF NOT EXISTS signin_links (
    id           bigserial PRIMARY KEY,
    tenant_id    uuid NOT NULL REFERENCES tenants(id),
    token_hash   text NOT NULL UNIQUE,
    chat_id      text NOT NULL,                 -- the agent session whose browser it opens
    site         text NOT NULL,
    device_hash  text,                          -- the phone that opened it first; no other may use it
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    opened_at    timestamptz,
    ended_at     timestamptz,
    outcome      text                           -- done | cancelled
);
CREATE INDEX IF NOT EXISTS signin_links_tenant ON signin_links (tenant_id, created_at);
