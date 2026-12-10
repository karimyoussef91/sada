"""Load the generated seed reviews into Postgres: python -m data.seed.load [--reset]"""

import argparse
import json
from datetime import datetime
from pathlib import Path

import yaml
from sqlalchemy import Connection, text

from core.clients import get_engine

SEED_DIR = Path(__file__).parent
DEFAULT_FILE = SEED_DIR / "reviews.jsonl"
BATCH_SIZE = 500

UPSERT_BRAND = text(
    """
    INSERT INTO brands (name, is_competitor) VALUES (:name, :is_competitor)
    ON CONFLICT (name) DO UPDATE SET is_competitor = EXCLUDED.is_competitor
    RETURNING id
    """
)
UPSERT_BRANCH = text(
    """
    INSERT INTO branches (brand_id, name, city, lat, lng)
    VALUES (:brand_id, :name, :city, :lat, :lng)
    ON CONFLICT (brand_id, name)
    DO UPDATE SET city = EXCLUDED.city, lat = EXCLUDED.lat, lng = EXCLUDED.lng
    RETURNING id
    """
)
UPSERT_SOURCE = text(
    """
    INSERT INTO sources (kind) VALUES (:kind)
    ON CONFLICT (kind) DO UPDATE SET kind = EXCLUDED.kind
    RETURNING id
    """
)
INSERT_REVIEW = text(
    """
    INSERT INTO reviews (
        branch_id, source_id, external_id, author_hash, rating, rating_raw, rating_scale,
        text, lang_detected, created_at, content_hash, raw_payload, is_synthetic
    ) VALUES (
        :branch_id, :source_id, :external_id, :author_hash, :rating, :rating_raw, :rating_scale,
        :text, :lang_detected, :created_at, :content_hash, CAST(:raw_payload AS jsonb),
        :is_synthetic
    )
    ON CONFLICT DO NOTHING
    """
)
COUNT_SAMPLE = text("SELECT count(*) FROM reviews WHERE is_synthetic")


def read_spec() -> dict:
    return yaml.safe_load((SEED_DIR / "spec.yaml").read_text(encoding="utf-8"))


def read_reviews(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def review_params(row: dict, branch_ids: dict, source_ids: dict) -> dict:
    return {
        "branch_id": branch_ids[(row["brand"], row["branch"])],
        "source_id": source_ids[row["source"]],
        "external_id": row["external_id"],
        "author_hash": row["author_hash"],
        "rating": row["rating"],
        "rating_raw": row["rating_raw"],
        "rating_scale": row["rating_scale"],
        "text": row["text"],
        "lang_detected": row["lang_detected"],
        "created_at": datetime.fromisoformat(row["created_at"]),
        "content_hash": row["content_hash"],
        "raw_payload": json.dumps(row["raw_payload"], ensure_ascii=False),
        "is_synthetic": row["is_synthetic"],
    }


def load(conn: Connection, spec: dict, rows: list[dict], reset: bool = False) -> dict[str, int]:
    """Insert brands, branches, sources and reviews. Safe to run repeatedly."""
    brand_ids = {b["name"]: conn.execute(UPSERT_BRAND, b).scalar_one() for b in spec["brands"]}
    branch_ids = {
        (b["brand"], b["name"]): conn.execute(
            UPSERT_BRANCH,
            {
                "brand_id": brand_ids[b["brand"]],
                "name": b["name"],
                "city": b["city"],
                "lat": b["lat"],
                "lng": b["lng"],
            },
        ).scalar_one()
        for b in spec["branches"]
    }
    source_ids = {
        kind: conn.execute(UPSERT_SOURCE, {"kind": kind}).scalar_one()
        for kind in sorted({r["source"] for r in rows})
    }

    if reset:
        conn.execute(text("DELETE FROM reviews WHERE is_synthetic"))
    before = conn.execute(COUNT_SAMPLE).scalar_one()
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        conn.execute(INSERT_REVIEW, [review_params(r, branch_ids, source_ids) for r in batch])
    total = conn.execute(COUNT_SAMPLE).scalar_one()
    return {"read": len(rows), "inserted": total - before, "total": total}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--reset", action="store_true", help="delete existing sample reviews first")
    args = parser.parse_args()
    with get_engine().begin() as conn:
        result = load(conn, read_spec(), read_reviews(args.file), reset=args.reset)
    print(
        f"Read {result['read']} reviews, inserted {result['inserted']}; "
        f"{result['total']} sample reviews in the database"
    )


if __name__ == "__main__":
    main()
