
"""Search for cities and places worldwide using Open-Meteo."""

import requests

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"


def search_locations(
    query: str,
    count: int = 10,
    country_code: str | None = None,
) -> list[dict]:
    """Search worldwide for locations matching a name."""

    if not isinstance(query, str):
        raise ValueError("Search query must be text.")

    query = query.strip()

    if len(query) < 2:
        raise ValueError("Enter at least two characters.")

    if not isinstance(count, int) or isinstance(count, bool):
        raise ValueError("Count must be an integer.")

    if not 1 <= count <= 100:
        raise ValueError("Count must be between 1 and 100.")

    if country_code is not None:
        if not isinstance(country_code, str):
            raise ValueError("Country code must be text.")

        country_code = country_code.strip().upper()

        if len(country_code) != 2 or not country_code.isalpha():
            raise ValueError("Use a two-letter country code, such as IN or US.")

    params = {
        "name": query,
        "count": count,
        "language": "en",
        "format": "json",
    }

    if country_code:
        params["countryCode"] = country_code

    try:
        response = requests.get(
            GEOCODING_URL,
            params=params,
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()

    except requests.RequestException as exc:
        raise RuntimeError(
            f"Location service request failed: {exc}"
        ) from exc

    except ValueError as exc:
        raise RuntimeError(
            "Location service returned invalid JSON."
        ) from exc

    if not isinstance(payload, dict):
        raise RuntimeError("Unexpected location service response.")

    if payload.get("error"):
        raise RuntimeError(
            payload.get("reason", "Location search failed.")
        )

    results = payload.get("results") or []

    if not isinstance(results, list):
        raise RuntimeError("Unexpected results format.")

    locations = []

    for item in results:
        if not isinstance(item, dict):
            continue

        try:
            name = str(item["name"]).strip()
            latitude = float(item["latitude"])
            longitude = float(item["longitude"])

            if not name:
                continue

            if not -90 <= latitude <= 90:
                continue

            if not -180 <= longitude <= 180:
                continue

            locations.append({
                "name": name,
                "admin_area": item.get("admin1"),
                "country": item.get("country"),
                "country_code": item.get("country_code"),
                "latitude": latitude,
                "longitude": longitude,
                "timezone": item.get("timezone"),
                "geocoding_id": item.get("id"),
            })

        except (KeyError, TypeError, ValueError):
            continue

    return locations


def display_locations(locations: list[dict]) -> None:
    """Display search results clearly."""

    if not locations:
        print("No matching locations found.")
        return

    for number, location in enumerate(locations, start=1):
        parts = [
            location.get("name"),
            location.get("admin_area"),
            location.get("country"),
        ]
        description = ", ".join(
            str(part) for part in parts if part
        )

        print(f"\n{number}. {description}")
        print(
            f"   Coordinates: {location['latitude']}, "
            f"{location['longitude']}"
        )
        print(f"   Country code: {location.get('country_code')}")
        print(f"   Timezone: {location.get('timezone')}")


if __name__ == "__main__":
    while True:
        query = input(
            "\nEnter a city/place name (or type 'exit' to quit): "
        ).strip()

        if query.lower() == "exit":
            print("Location search closed.")
            break

        country = input(
            "Optional two-letter country code (press Enter to skip): "
        ).strip()

        try:
            matches = search_locations(
                query,
                count=10,
                country_code=country or None,
            )
            display_locations(matches)

        except (ValueError, RuntimeError) as exc:
            print(f"Search error: {exc}")
