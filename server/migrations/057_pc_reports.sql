-- A report the owner's PC sent to the owner's own chat (src/bridge/pc_reports.py). The key names it, so the same report sent
-- again after a restart reaches the owner once; the rows of the last day count against the shop's daily limit.
CREATE TABLE IF NOT EXISTS pc_reports (
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    key         text NOT NULL CHECK (length(key) BETWEEN 1 AND 120),
    device_id   uuid REFERENCES bridge_devices(id) ON DELETE SET NULL,
    channel     text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, key)
);
CREATE INDEX IF NOT EXISTS pc_reports_recent ON pc_reports (tenant_id, created_at);
