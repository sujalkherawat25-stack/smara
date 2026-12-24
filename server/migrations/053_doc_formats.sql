-- A person's own document formats: the look they liked (layout, colour, font, letterhead lines, footer) and their logo,
-- saved by name at their wish or learned from a sample they sent. make_document uses the default one unless told otherwise.
-- The logo is kept here (at most 1 MB) because chat files and sandbox outputs do not last.
CREATE TABLE IF NOT EXISTS doc_formats (
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    name        text NOT NULL CHECK (name ~ '^[a-z0-9-]{1,40}$'),
    look        jsonb NOT NULL DEFAULT '{}'::jsonb,
    logo        bytea CHECK (logo IS NULL OR octet_length(logo) <= 1048576),
    logo_name   text,
    is_default  boolean NOT NULL DEFAULT false,
    uses        integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, name)
);
CREATE UNIQUE INDEX IF NOT EXISTS doc_formats_one_default ON doc_formats (tenant_id) WHERE is_default;
