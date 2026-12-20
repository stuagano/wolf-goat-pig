"""Commissioner columns: Postgres migration file is idempotent and named for the runner."""

from pathlib import Path

from app.models import PlayerProfile

MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "add_profile_commissioner_flag_postgres.sql"


def test_migration_file_is_registered_for_the_startup_runner():
    assert MIGRATION.is_file()
    assert MIGRATION.name.endswith("_postgres.sql")


def test_migration_adds_columns_idempotently():
    sql = MIGRATION.read_text()
    assert "ADD COLUMN IF NOT EXISTS is_commissioner" in sql
    assert "ADD COLUMN IF NOT EXISTS commissioner_granted_by" in sql
    assert "ADD COLUMN IF NOT EXISTS commissioner_granted_at" in sql


def test_model_maps_commissioner_grant_like_admin():
    columns = PlayerProfile.__table__.c
    assert columns["is_commissioner"].name == "is_commissioner"
    assert PlayerProfile.commissioner_granted.property.columns[0].name == "is_commissioner"
    assert "commissioner_granted_by" in columns
    assert "commissioner_granted_at" in columns
