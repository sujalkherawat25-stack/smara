-- "Connect Google" (and later other providers): a one-time link that starts the provider's own consent screen.
-- The tokens themselves are kept encrypted in tenant_secrets (vault), never here.
CREATE TABLE IF NOT EXISTS connect_links (
    id          bigserial PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    provider    text NOT NULL,
    token_hash  text NOT NULL UNIQUE,
    chat_id     text NOT NULL,
    scopes      text[] NOT NULL,
    verifier    text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    ended_at    timestamptz,
    outcome     text
);
CREATE INDEX IF NOT EXISTS connect_links_tenant ON connect_links (tenant_id, created_at DESC);
