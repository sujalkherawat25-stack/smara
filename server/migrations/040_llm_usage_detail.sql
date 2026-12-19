-- Each model call says more about itself: how much of the prompt the provider served from its cache, why the answer stopped
-- (stop, tool_calls, length), the thinking effort asked for, and which part of Smara made it (chat, browse, triage...).
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS cached_tokens integer NOT NULL DEFAULT 0;
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS finish_reason text NOT NULL DEFAULT '';
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS effort text NOT NULL DEFAULT '';
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS caller text NOT NULL DEFAULT '';
