
"""Save worldwide locations in PostgreSQL."""

from etl import db


def save_location(location: dict) -> int:
    """Save a location and return its PostgreSQL location_id."""

    if not isinstance(location, dict):
        raise ValueError("Location must be a dictionary.")

    name = str(location.get("name") or "").strip()
    country_code = str(
        location.get("country_code") or ""
    ).strip().upper()

    if not name:
        raise ValueError("Location name is required.")

    if len(country_code) != 2 or not country_code.isalpha():
        raise ValueError("A valid two-letter country code is required.")

    country = str(location.get("country") or "").strip()
    timezone = str(location.get("timezone") or "").strip()

    if not country:
        raise ValueError("Country name is required.")

    if not timezone:
        raise ValueError("Timezone is required.")

    try:
        latitude = float(location["latitude"])
        longitude = float(location["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            "Valid latitude and longitude are required."
        ) from exc

    if not -90 <= latitude <= 90:
        raise ValueError("Latitude must be between -90 and 90.")

    if not -180 <= longitude <= 180:
        raise ValueError("Longitude must be between -180 and 180.")

    sql = """
        INSERT INTO locations (
            name, admin_area, country, country_code,
            latitude, longitude, timezone
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (name, country_code, latitude, longitude)
        DO UPDATE SET
            admin_area = EXCLUDED.admin_area,
            country = EXCLUDED.country,
            timezone = EXCLUDED.timezone
        RETURNING location_id;
    """

    values = (
        name,
        location.get("admin_area"),
        country,
        country_code,
        latitude,
        longitude,
        timezone,
    )

    with db.connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql, values)
            result = cursor.fetchone()

    if result is None:
        raise RuntimeError("Could not retrieve the saved location ID.")

    return result[0]


def get_location(location_id: int) -> dict | None:
    """Retrieve a saved location by its database ID."""

    sql = """
        SELECT location_id, name, admin_area, country,
               country_code, latitude, longitude, timezone
        FROM locations
        WHERE location_id = %s;
    """

    with db.connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql, (location_id,))
            row = cursor.fetchone()

    if row is None:
        return None

    columns = [
        "location_id", "name", "admin_area", "country",
        "country_code", "latitude", "longitude", "timezone",
    ]
    return dict(zip(columns, row))
