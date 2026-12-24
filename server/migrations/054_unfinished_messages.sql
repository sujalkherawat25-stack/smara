-- A message that is being worked on, so one cut off by a restart is taken up again instead of being dropped. Emptied as soon
-- as the message has been handled; anything left over is cleared at the next start (src/loop/restart.py).
ALTER TABLE processed_messages ADD COLUMN IF NOT EXISTS payload jsonb;
CREATE INDEX IF NOT EXISTS processed_messages_unfinished ON processed_messages (received_at) WHERE payload IS NOT NULL;
