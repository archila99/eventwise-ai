-- Cache-write tokens are a subset of input tokens. They were already priced
-- when the API reported them; this column keeps that count so a stored cost
-- can be recomputed. Existing rows stay at 0.
ALTER TABLE api_usage ADD COLUMN cache_write_tokens INTEGER NOT NULL DEFAULT 0;
