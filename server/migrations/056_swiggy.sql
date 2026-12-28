-- Swiggy MCP connector: order food (Swiggy) and groceries (Instamart) from the chat on the person's own Swiggy account.
-- The person's Swiggy tokens are kept encrypted in tenant_secrets ('account_swiggy'), never here, and nothing Swiggy returns
-- (addresses, carts, orders) is stored in these tables.

-- The OAuth client Smara registered with Swiggy (dynamic client registration): one per Swiggy server and return address.
CREATE TABLE IF NOT EXISTS oauth_clients (
    provider       text NOT NULL,
    issuer         text NOT NULL,
    redirect_uri   text NOT NULL,
    client_id      text NOT NULL,
    secret_sealed  bytea,                       -- only if the server gave one; sealed with the vault master key
    created_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, issuer, redirect_uri)
);

-- Orders Smara placed or could not get a clear answer for, so an order is never placed a second time by itself. Only the
-- outcome and a fingerprint of the approved cart are kept, for two hours: no item, address or order number. A try that
-- ordered nothing is deleted at once.
CREATE TABLE IF NOT EXISTS swiggy_order_attempts (
    id          bigserial PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    service     text NOT NULL,                  -- food | instamart
    cart_hash   text NOT NULL,
    outcome     text NOT NULL,                  -- placing | placed | not_placed | unknown
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS swiggy_order_attempts_tenant ON swiggy_order_attempts (tenant_id, created_at DESC);

-- Conversations that used Swiggy, so Swiggy's answers in them (and what Smara said with them in the conversation log,
-- between since and used_at) are wiped once the chat has been quiet for a while, or at once after an order that did not happen.
CREATE TABLE IF NOT EXISTS swiggy_sessions (
    session_id  text PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    since       timestamptz NOT NULL DEFAULT now(),
    used_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS swiggy_sessions_used ON swiggy_sessions (used_at);
