-- Record when a daily signup was cancelled. Older cancelled rows stay NULL
-- and the recently-dropped list falls back to updated_at.
-- (auto-applied once at startup by app/migrations_runner.py)

ALTER TABLE daily_signups ADD COLUMN IF NOT EXISTS cancelled_at VARCHAR;
