
import os

import psycopg
from dotenv import load_dotenv

load_dotenv()

connection_string = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": os.getenv("DB_PORT", "5432"),
    "dbname": os.getenv("DB_NAME", "weatheriq"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD"),
}

if not connection_string["password"]:
    raise ValueError("Please set DB_PASSWORD in your .env file.")

try:
    with psycopg.connect(**connection_string) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT current_database(), version();
            """)
            database, version = cur.fetchone()

    print("Connection successful!")
    print("Database:", database)
    print("PostgreSQL:", version.split(",")[0])

except psycopg.OperationalError as exc:
    print("Could not connect to PostgreSQL.")
    print("Check that PostgreSQL is running and your .env settings are correct.")
    print("Error:", exc)
