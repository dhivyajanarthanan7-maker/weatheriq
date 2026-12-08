
from unittest.mock import MagicMock

import pytest

from etl.location_storage import save_location


@pytest.fixture
def sample_location():
    return {
        "name": "Chennai",
        "admin_area": "Tamil Nadu",
        "country": "India",
        "country_code": "IN",
        "latitude": 13.08784,
        "longitude": 80.27847,
        "timezone": "Asia/Kolkata",
    }


def test_rejects_missing_name(sample_location):
    sample_location["name"] = ""

    with pytest.raises(ValueError, match="name"):
        save_location(sample_location)


def test_rejects_invalid_latitude(sample_location):
    sample_location["latitude"] = 95

    with pytest.raises(ValueError, match="Latitude"):
        save_location(sample_location)


def test_rejects_invalid_country_code(sample_location):
    sample_location["country_code"] = "IND"

    with pytest.raises(ValueError, match="country code"):
        save_location(sample_location)


def test_saves_location_and_returns_id(
    monkeypatch, sample_location
):
    fake_cursor = MagicMock()
    fake_cursor.fetchone.return_value = (42,)

    fake_connection = MagicMock()
    fake_connection.cursor.return_value.__enter__.return_value = (
        fake_cursor
    )

    connection_context = MagicMock()
    connection_context.__enter__.return_value = fake_connection

    monkeypatch.setattr(
        "etl.location_storage.db.connect",
        lambda: connection_context,
    )

    monkeypatch.setenv("DB_PASSWORD", "test-password")

    result = save_location(sample_location)

    assert result == 42
    fake_cursor.execute.assert_called_once()
    assert "ON CONFLICT" in fake_cursor.execute.call_args.args[0]
