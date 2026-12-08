import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_db  # noqa: E402


def test_migrated_database_passes(pg, capsys):
    assert verify_db.main() == 0, capsys.readouterr().out


def test_missing_migration_objects_are_reported(pg, capsys):
    pg.execute("DROP INDEX uq_model_predictions")
    pg.execute("ALTER TABLE weather_observations DROP COLUMN cloud_cover_pct")
    assert verify_db.main() == 1
    out = capsys.readouterr().out
    assert "uq_model_predictions" in out and "cloud_cover_pct" in out
    pg.execute("ALTER TABLE weather_observations ADD COLUMN cloud_cover_pct double precision")
    pg.execute("CREATE UNIQUE INDEX uq_model_predictions ON model_predictions (location_id, issued_at, valid_at, target, model_name, COALESCE(model_version, ''))")
