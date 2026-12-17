import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text

from core.clients import get_engine
from detection.metrics import compute_and_persist_branch_metrics, detect_and_persist_rating_anomaly


def test_branch_metrics_and_rating_drop_anomaly():
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        brand_id = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"investigation-metrics-{uuid.uuid4().hex}"},
        ).scalar_one()
        branch_id = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand_id, 'metrics-branch', 'Cairo') RETURNING id"
            ),
            {"brand_id": brand_id},
        ).scalar_one()
        source_id = connection.execute(
            text(
                "INSERT INTO sources (kind) VALUES (:kind) ON CONFLICT (kind) DO UPDATE SET kind = EXCLUDED.kind RETURNING id"
            ),
            {"kind": "investigation_metrics_test"},
        ).scalar_one()

        test_suffix = uuid.uuid4().hex
        for index in range(12):
            rating = 5 if index < 10 else 2
            connection.execute(
                text(
                    "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, rating, rating_raw, rating_scale, text, created_at) "
                    "VALUES (:branch_id, :source_id, :external_id, :hash, :rating, :rating_raw, '1-5', 'مراجعة', :created_at)"
                ),
                {
                    "branch_id": branch_id,
                    "source_id": source_id,
                    "external_id": f"metrics-review-{test_suffix}-{index}",
                    "hash": f"metrics-hash-{test_suffix}-{index}",
                    "rating": rating,
                    "rating_raw": str(rating),
                    "created_at": datetime(2026, 10, 1, tzinfo=UTC) + timedelta(days=7 * index),
                },
            )

        persisted = compute_and_persist_branch_metrics(
            connection,
            branch_id,
            date(2026, 10, 1),
            date(2026, 12, 17),
        )
        anomalies = detect_and_persist_rating_anomaly(
            connection, branch_id, date(2026, 12, 17), z_threshold=-1.0
        )

        metric_count = connection.execute(
            text("SELECT count(*) FROM branch_metrics WHERE branch_id = :branch_id"),
            {"branch_id": branch_id},
        ).scalar_one()

        transaction.rollback()

    assert persisted > 0
    assert metric_count >= 1
    assert anomalies >= 1
