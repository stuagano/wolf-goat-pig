"""Weekly recap commentary tables: migration is idempotent and named for the runner."""

from pathlib import Path

from app.models import WeeklyRecapCommentary, WeeklyRecapCommentaryPromptSend

MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "add_weekly_recap_commentary_postgres.sql"


def test_migration_file_is_registered_for_the_startup_runner():
    assert MIGRATION.is_file()
    assert MIGRATION.name.endswith("_postgres.sql")


def test_migration_creates_tables_idempotently():
    sql = MIGRATION.read_text()
    assert "CREATE TABLE IF NOT EXISTS weekly_recap_commentary" in sql
    assert "CREATE TABLE IF NOT EXISTS weekly_recap_commentary_prompt_sends" in sql
    assert "UNIQUE (week_start, author_profile_id)" in sql


def test_models_map_commentary_and_prompt_sends():
    assert WeeklyRecapCommentary.__tablename__ == "weekly_recap_commentary"
    assert WeeklyRecapCommentary.body.property.columns[0].name == "text"
    assert WeeklyRecapCommentaryPromptSend.__tablename__ == "weekly_recap_commentary_prompt_sends"
