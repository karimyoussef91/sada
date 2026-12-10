import os
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from core.clients import get_engine
from core.settings import settings
from data.seed.load import DEFAULT_FILE, load, read_reviews, read_spec

ALEMBIC_INI = Path(__file__).parent.parent / "core" / "alembic.ini"
SEED_BRANDS = "('Burger El-Hara', 'Smash Alley')"


def test_alembic_cli_works_without_pythonpath(tmp_path):
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment["DATABASE_URL"] = settings.database_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), "current"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture(scope="module", autouse=True)
def migrated():
    command.upgrade(Config(str(ALEMBIC_INI)), "head")


@pytest.fixture(scope="module")
def spec():
    return read_spec()


@pytest.fixture(scope="module")
def rows():
    return read_reviews(DEFAULT_FILE)


@pytest.fixture
def conn():
    """A connection inside a transaction that is rolled back, so the dev database is untouched."""
    with get_engine().connect() as connection:
        transaction = connection.begin()
        connection.execute(text("DELETE FROM reviews WHERE is_synthetic"))
        yield connection
        transaction.rollback()


def scalar(conn, sql: str) -> int:
    return conn.execute(text(sql)).scalar_one()


def entity_counts(conn) -> tuple[int, int, int]:
    return (
        scalar(conn, f"SELECT count(*) FROM brands WHERE name IN {SEED_BRANDS}"),
        scalar(
            conn,
            "SELECT count(*) FROM branches b JOIN brands br ON br.id = b.brand_id "
            f"WHERE br.name IN {SEED_BRANDS}",
        ),
        scalar(conn, "SELECT count(*) FROM sources WHERE kind IN ('google_maps', 'talabat')"),
    )


def test_loads_every_review_with_its_entities(conn, spec, rows):
    result = load(conn, spec, rows)
    assert result == {"read": 3000, "inserted": 3000, "total": 3000}
    assert entity_counts(conn) == (2, 6, 2)

    per_branch = conn.execute(
        text(
            "SELECT br.name, b.name, count(*) FROM reviews r "
            "JOIN branches b ON b.id = r.branch_id JOIN brands br ON br.id = b.brand_id "
            "WHERE r.is_synthetic GROUP BY br.name, b.name"
        )
    ).all()
    assert {(brand, branch): n for brand, branch, n in per_branch} == {
        (b["brand"], b["name"]): b["reviews"] for b in spec["branches"]
    }


def test_stores_the_review_fields(conn, spec, rows):
    load(conn, spec, rows)
    row = rows[0]
    stored = conn.execute(
        text(
            "SELECT text, rating, created_at, raw_payload->'seed_labels'->>'dialect' "
            "FROM reviews WHERE content_hash = :h"
        ),
        {"h": row["content_hash"]},
    ).one()
    assert stored[0] == row["text"]
    assert stored[1] == row["rating"]
    assert stored[2].isoformat() == row["created_at"]
    assert stored[3] == row["raw_payload"]["seed_labels"]["dialect"]


def test_loading_twice_adds_nothing(conn, spec, rows):
    load(conn, spec, rows)
    counts = entity_counts(conn)
    second = load(conn, spec, rows)
    assert second == {"read": 3000, "inserted": 0, "total": 3000}
    assert entity_counts(conn) == counts


def test_reset_replaces_stale_sample_reviews(conn, spec, rows):
    load(conn, spec, rows)
    conn.execute(
        text(
            "UPDATE reviews SET content_hash = 'stale-' || id, external_id = 'stale-' || id "
            "WHERE id IN (SELECT id FROM reviews WHERE is_synthetic LIMIT 10)"
        )
    )
    assert load(conn, spec, rows)["total"] == 3010
    assert load(conn, spec, rows, reset=True)["total"] == 3000
    assert scalar(conn, "SELECT count(*) FROM reviews WHERE content_hash LIKE 'stale-%'") == 0


def test_reset_keeps_non_sample_reviews(conn, spec, rows):
    load(conn, spec, rows)
    conn.execute(
        text(
            "INSERT INTO reviews "
            "(branch_id, source_id, external_id, text, created_at, content_hash) "
            "SELECT branch_id, source_id, 'real-1', 'a real review', now(), 'real-hash' "
            "FROM reviews LIMIT 1"
        )
    )
    load(conn, spec, rows, reset=True)
    assert scalar(conn, "SELECT count(*) FROM reviews WHERE content_hash = 'real-hash'") == 1
