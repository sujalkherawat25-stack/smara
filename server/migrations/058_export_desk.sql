-- The export desk (src/agent/export_desk.py), for people in India paid from abroad: their details (GSTIN, the LUT for each
-- financial year, the months whose export declaration is filed), the export invoices Smara numbered and made for them, and the
-- payments that came in with their FIRA / e-FIRC. The person's own records: erasure removes them with the account.
CREATE TABLE IF NOT EXISTS export_profile (
    tenant_id   uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    data        jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS export_invoices (
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    number      text NOT NULL CHECK (number ~ '^[A-Za-z0-9/-]{1,16}$'),
    data        jsonb NOT NULL,
    status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'cancelled')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, number)
);

CREATE TABLE IF NOT EXISTS export_receipts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    data        jsonb NOT NULL,
    dedupe      text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, dedupe)
);
