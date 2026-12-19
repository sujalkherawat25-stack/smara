-- Files from the owner's PC to their own chat: after a PC task, a 'files' ask holds what was offered (name, size,
-- fingerprint and what happened to each). The file's contents are never stored here.
ALTER TABLE pc_task_asks DROP CONSTRAINT pc_task_asks_kind_check;
ALTER TABLE pc_task_asks ADD CONSTRAINT pc_task_asks_kind_check CHECK (kind IN ('approval', 'otp', 'files'));
ALTER TABLE pc_task_asks ADD COLUMN files jsonb;
