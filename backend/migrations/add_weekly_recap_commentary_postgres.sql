-- Commissioner commentary for the weekly recap, plus the Sunday prompt dedup log
-- (auto-applied once at startup by app/migrations_runner.py)

CREATE TABLE IF NOT EXISTS weekly_recap_commentary (
    id SERIAL PRIMARY KEY,
    week_start VARCHAR NOT NULL,
    author_profile_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    created_at VARCHAR,
    updated_at VARCHAR,
    CONSTRAINT uq_weekly_recap_commentary_week_author UNIQUE (week_start, author_profile_id)
);

CREATE INDEX IF NOT EXISTS ix_weekly_recap_commentary_week_start ON weekly_recap_commentary (week_start);

CREATE TABLE IF NOT EXISTS weekly_recap_commentary_prompt_sends (
    id SERIAL PRIMARY KEY,
    week_start VARCHAR NOT NULL,
    player_profile_id INTEGER NOT NULL,
    sent_at VARCHAR,
    CONSTRAINT uq_weekly_recap_commentary_prompt_week_player UNIQUE (week_start, player_profile_id)
);

CREATE INDEX IF NOT EXISTS ix_weekly_recap_commentary_prompt_sends_week_start
    ON weekly_recap_commentary_prompt_sends (week_start);
