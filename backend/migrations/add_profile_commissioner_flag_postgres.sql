ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS is_commissioner INTEGER NOT NULL DEFAULT 0;
ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS commissioner_granted_by VARCHAR;
ALTER TABLE player_profiles ADD COLUMN IF NOT EXISTS commissioner_granted_at VARCHAR;
