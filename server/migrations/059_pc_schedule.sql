-- What the owner's PC will do by itself and when (src/bridge/pc_schedule.py): each routine's name and next due time, and the
-- triggers it watches. The PC sends the whole list again whenever it changes. When a due time passes and the PC has not been seen
-- since, the owner gets one note that it did not run; alerted_for remembers which due time that note was for.
CREATE TABLE IF NOT EXISTS pc_schedule (
    tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    key          text NOT NULL CHECK (length(key) BETWEEN 1 AND 80),
    name         text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    kind         text NOT NULL CHECK (kind IN ('routine', 'trigger')),
    due_at       timestamptz,
    alerted_for  timestamptz,
    alerted_at   timestamptz,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, key)
);
CREATE INDEX IF NOT EXISTS pc_schedule_due ON pc_schedule (due_at) WHERE due_at IS NOT NULL;
