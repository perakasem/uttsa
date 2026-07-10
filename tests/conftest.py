"""Shared fixtures. Schema tests hit the local Supabase stack (`supabase start`)."""

from collections.abc import Iterator

import psycopg
import pytest

# Local Supabase dev DB (supabase start). Tests connect as postgres for setup and
# SET ROLE app for the leaked-anon-key simulation.
TEST_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"


def _connect() -> psycopg.Connection:
    return psycopg.connect(TEST_DATABASE_URL)


@pytest.fixture
def db() -> Iterator[psycopg.Connection]:
    """Superuser connection, rolled back after each test."""
    try:
        conn = _connect()
    except psycopg.OperationalError:
        pytest.skip("local Supabase stack not running (supabase start)")
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture
def as_app(db: psycopg.Connection) -> Iterator[psycopg.Connection]:
    """The same connection demoted to the `app` role (honest leaked-key simulation)."""
    db.execute("SET ROLE app")
    yield db
    db.execute("RESET ROLE")
