"""CLI: python -m etl.run_ingestion --search Chennai --country IN [--pick 1] [--history-days 90]
       python -m etl.run_ingestion --all     (refresh every saved location)"""
import argparse
import logging

from etl import db
from etl.location_storage import save_location
from etl.locations_search import display_locations, search_locations
from etl.open_meteo import ingest_location


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--search")
    ap.add_argument("--country")
    ap.add_argument("--pick", type=int, help="1-based choice from the results (prompted if omitted)")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--history-days", type=int, default=90)
    ap.add_argument("--forecast-days", type=int, default=7)
    a = ap.parse_args()

    ids: list[int] = []
    if a.search:
        matches = search_locations(a.search, count=10, country_code=a.country)
        display_locations(matches)
        if not matches:
            return
        pick = a.pick or int(input("\nChoose a location number: "))
        if not 1 <= pick <= len(matches):
            raise SystemExit("Invalid choice.")
        ids.append(save_location(matches[pick - 1]))
        print(f"Saved location_id={ids[0]}")
    if a.all:
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT location_id FROM locations ORDER BY location_id")
            ids = [r[0] for r in cur.fetchall()]
    if not ids:
        raise SystemExit("Use --search NAME or --all.")
    for loc in ids:
        print(loc, ingest_location(loc, a.history_days, a.forecast_days))


if __name__ == "__main__":
    main()
