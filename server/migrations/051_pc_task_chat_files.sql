-- Files the owner sent in the chat that go to their PC with a task: [{"token", "name", "size", "sha256"}], in the order sent.
-- The bytes stay in the shop's own file space (src/ingest/owner_files.py); the PC fetches them while the task is open.
ALTER TABLE pc_tasks ADD COLUMN IF NOT EXISTS chat_files jsonb NOT NULL DEFAULT '[]'::jsonb;
