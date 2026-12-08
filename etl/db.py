"""Shared PostgreSQL connection helper. Secrets come from .env only."""

import os

import psycopg
from dotenv import load_dotenv

load_dotenv()


def get_db_config() -> dict:
    password = os.getenv("DB_PASSWORD")
    if not password:
        raise RuntimeError("DB_PASSWORD is missing from .env.")
    return {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "5432")),
        "dbname": os.getenv("DB_NAME", "weatheriq"),
        "user": os.getenv("DB_USER", "postgres"),
        "password": password,
        "connect_timeout": int(os.getenv("DB_CONNECT_TIMEOUT", "5")),
    }


def connect() -> psycopg.Connection:
    """Open a connection. Use as `with connect() as conn:` (commits on success)."""
    return psycopg.connect(**get_db_config())
