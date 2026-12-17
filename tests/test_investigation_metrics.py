import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

from core.clients import get_engine
from detection.metrics import compute_and_persist_branch_metrics, detect_and_persist_rating_anomaly
from detection.run import last_completed_week, process_branch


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
                "INSERT INTO sources (kind) VALUES (:kind) "
                "ON CONFLICT (kind) DO UPDATE SET kind = EXCLUDED.kind RETURNING id"
            ),
            {"kind": "investigation_metrics_test"},
        ).scalar_one()

        test_suffix = uuid.uuid4().hex
        for index in range(12):
            rating = 5 if index < 10 else 2
            connection.execute(
                text(
                    "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, "
                    "rating, rating_raw, rating_scale, text, created_at) "
                    "VALUES (:branch_id, :source_id, :external_id, :hash, :rating, "
                    ":rating_raw, '1-5', 'مراجعة', :created_at)"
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
            date(2026, 9, 28),
            date(2026, 12, 20),
        )
        anomalies = detect_and_persist_rating_anomaly(
            connection, branch_id, date(2026, 12, 17), min_weekly_reviews=1
        )

        metric_count = connection.execute(
            text("SELECT count(*) FROM branch_metrics WHERE branch_id = :branch_id"),
            {"branch_id": branch_id},
        ).scalar_one()

        compute_and_persist_branch_metrics(
            connection,
            branch_id,
            date(2026, 9, 28),
            date(2026, 12, 20),
        )
        repeated_metric_count = connection.execute(
            text("SELECT count(*) FROM branch_metrics WHERE branch_id = :branch_id"),
            {"branch_id": branch_id},
        ).scalar_one()

        transaction.rollback()

    assert persisted > 0
    assert metric_count >= 1
    assert repeated_metric_count == metric_count
    assert anomalies >= 1


@pytest.fixture
def metrics_branch():
    engine = get_engine()
    with engine.connect() as connection:
        transaction = connection.begin()
        brand_id = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"metrics-{uuid.uuid4().hex}"},
        ).scalar_one()
        branch_id = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand_id, 'test', 'Cairo') RETURNING id"
            ),
            {"brand_id": brand_id},
        ).scalar_one()
        source_id = connection.execute(
            text("INSERT INTO sources (kind) VALUES (:kind) RETURNING id"),
            {"kind": f"metrics-{uuid.uuid4().hex}"},
        ).scalar_one()
        try:
            yield connection, branch_id, source_id
        finally:
            transaction.rollback()


def test_aspect_average_rating_uses_rated_reviews_and_replaces_stale_metrics(metrics_branch):
    connection, branch_id, source_id = metrics_branch
    for rating, aspects in (
        (5, ("delivery", "food")),
        (1, ("delivery",)),
        (None, ("delivery", "service")),
        (3, ("food",)),
    ):
        review_id = connection.execute(
            text(
                "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, "
                "rating, rating_raw, rating_scale, text, created_at) "
                "VALUES (:branch_id, :source_id, :external_id, :hash, :rating, "
                "NULL, '1-5', 'test', :created_at) RETURNING id"
            ),
            {
                "branch_id": branch_id,
                "source_id": source_id,
                "external_id": uuid.uuid4().hex,
                "hash": uuid.uuid4().hex,
                "rating": rating,
                "created_at": datetime(2026, 12, 14, tzinfo=UTC),
            },
        ).scalar_one()
        analysis_id = connection.execute(
            text(
                "INSERT INTO review_analysis (review_id, analyzer, model, version, "
                "review_hash, aspects_supported) VALUES "
                "(:review_id, 'test', 'test', 'v1', 'hash', true) RETURNING id"
            ),
            {"review_id": review_id},
        ).scalar_one()
        for aspect in aspects:
            connection.execute(
                text(
                    "INSERT INTO review_aspects (analysis_id, aspect, polarity, evidence_span) "
                    "VALUES (:analysis_id, :aspect, 'negative', 'test')"
                ),
                {"analysis_id": analysis_id, "aspect": aspect},
            )

    def averages():
        rows = connection.execute(
            text(
                "SELECT aspect, value, volume FROM branch_metrics WHERE branch_id = :branch_id "
                "AND metric = 'avg_rating' AND aspect IS NOT NULL"
            ),
            {"branch_id": branch_id},
        ).mappings()
        return {row["aspect"]: (row["value"], row["volume"]) for row in rows}

    compute_and_persist_branch_metrics(
        connection, branch_id, date(2026, 12, 14), date(2026, 12, 20)
    )
    assert averages() == {"delivery": (3.0, 2), "food": (4.0, 2)}
    connection.execute(
        text(
            "DELETE FROM review_aspects WHERE aspect = 'delivery' AND analysis_id IN "
            "(SELECT a.id FROM review_analysis a JOIN reviews r ON r.id = a.review_id "
            "WHERE r.branch_id = :branch_id)"
        ),
        {"branch_id": branch_id},
    )
    compute_and_persist_branch_metrics(
        connection, branch_id, date(2026, 12, 14), date(2026, 12, 20)
    )
    assert averages() == {"food": (4.0, 2)}


def test_metrics_use_latest_analysis_and_ignore_unrated_reviews(metrics_branch):
    connection, branch_id, source_id = metrics_branch
    review_ids = []
    for rating in (5, None):
        review_id = connection.execute(
            text(
                "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, "
                "rating, rating_raw, rating_scale, text, created_at) "
                "VALUES (:branch_id, :source_id, :external_id, :content_hash, :rating, "
                "NULL, '1-5', 'test', :created_at) RETURNING id"
            ),
            {
                "branch_id": branch_id,
                "source_id": source_id,
                "external_id": uuid.uuid4().hex,
                "content_hash": uuid.uuid4().hex,
                "rating": rating,
                "created_at": datetime(2026, 12, 14, tzinfo=UTC),
            },
        ).scalar_one()
        review_ids.append(review_id)
    for version, polarity in (("old", "negative"), ("new", "positive")):
        analysis_id = connection.execute(
            text(
                "INSERT INTO review_analysis (review_id, analyzer, model, version, "
                "review_hash, aspects_supported) VALUES "
                "(:review_id, 'test', 'test', :version, 'hash', true) RETURNING id"
            ),
            {"review_id": review_ids[0], "version": version},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO review_aspects (analysis_id, aspect, polarity, evidence_span) "
                "VALUES (:analysis_id, 'delivery', :polarity, 'test')"
            ),
            {"analysis_id": analysis_id, "polarity": polarity},
        )

    compute_and_persist_branch_metrics(
        connection, branch_id, date(2026, 12, 14), date(2026, 12, 20)
    )
    rows = connection.execute(
        text(
            "SELECT metric, aspect, value, volume FROM branch_metrics WHERE branch_id = :branch_id"
        ),
        {"branch_id": branch_id},
    ).mappings()
    metrics = {(row["metric"], row["aspect"]): (row["value"], row["volume"]) for row in rows}
    assert metrics == {
        ("avg_rating", None): (5.0, 1),
        ("avg_rating", "delivery"): (5.0, 1),
        ("negative_ratio", "delivery"): (0.0, 1),
    }
    connection.execute(
        text("DELETE FROM review_analysis WHERE review_id = :review_id AND version = 'new'"),
        {"review_id": review_ids[0]},
    )
    compute_and_persist_branch_metrics(
        connection, branch_id, date(2026, 12, 14), date(2026, 12, 20)
    )
    assert (
        connection.execute(
            text(
                "SELECT value FROM branch_metrics WHERE branch_id = :branch_id "
                "AND metric = 'negative_ratio'"
            ),
            {"branch_id": branch_id},
        ).scalar_one()
        == 1.0
    )
    connection.execute(
        text("DELETE FROM review_analysis WHERE review_id = :review_id"),
        {"review_id": review_ids[0]},
    )
    compute_and_persist_branch_metrics(
        connection, branch_id, date(2026, 12, 14), date(2026, 12, 20)
    )
    assert (
        connection.execute(
            text(
                "SELECT count(*) FROM branch_metrics WHERE branch_id = :branch_id "
                "AND aspect IS NOT NULL"
            ),
            {"branch_id": branch_id},
        ).scalar_one()
        == 0
    )


def test_detector_requires_samples_and_is_idempotent(metrics_branch):
    connection, branch_id, _ = metrics_branch
    start = date(2026, 11, 23)
    for week, rating in enumerate((5.0, 5.0, 5.0, 4.0)):
        connection.execute(
            text(
                "INSERT INTO branch_metrics (branch_id, period_start, metric, value, volume) "
                "VALUES (:branch_id, :period_start, 'avg_rating', :value, :volume)"
            ),
            {
                "branch_id": branch_id,
                "period_start": datetime.combine(
                    start + timedelta(weeks=week), datetime.min.time(), UTC
                ),
                "value": rating,
                "volume": 4 if week == 3 else 5,
            },
        )
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 0
    connection.execute(
        text("UPDATE branch_metrics SET volume = 5 WHERE branch_id = :branch_id"),
        {"branch_id": branch_id},
    )
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 1
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 0
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 27)) == 0


def test_branch_cycle_detects_a_drop_from_completed_weeks(metrics_branch):
    connection, branch_id, source_id = metrics_branch
    start = date(2026, 11, 23)
    for week, rating in enumerate((5, 5, 5, 4)):
        for _ in range(5):
            connection.execute(
                text(
                    "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, "
                    "rating, rating_raw, rating_scale, text, created_at) "
                    "VALUES (:branch_id, :source_id, :external_id, :hash, :rating, "
                    "'5', '1-5', 'test', :created_at)"
                ),
                {
                    "branch_id": branch_id,
                    "source_id": source_id,
                    "external_id": uuid.uuid4().hex,
                    "hash": uuid.uuid4().hex,
                    "rating": rating,
                    "created_at": datetime.combine(
                        start + timedelta(weeks=week), datetime.min.time(), UTC
                    ),
                },
            )
    assert last_completed_week(date(2026, 12, 21)) == date(2026, 12, 20)
    assert process_branch(connection, branch_id, date(2026, 12, 20)) == (4, 1)
    assert process_branch(connection, branch_id, date(2026, 12, 20)) == (4, 0)
    anomaly = (
        connection.execute(
            text(
                "SELECT current_value, baseline_value, z_score FROM anomalies WHERE branch_id = :id"
            ),
            {"id": branch_id},
        )
        .mappings()
        .one()
    )
    assert (anomaly["current_value"], anomaly["baseline_value"], anomaly["z_score"]) == (
        4.0,
        5.0,
        -10.0,
    )
    connection.execute(
        text(
            "UPDATE reviews SET rating = 4 WHERE branch_id = :branch_id "
            "AND created_at >= :week_start AND created_at < :week_end"
        ),
        {
            "branch_id": branch_id,
            "week_start": datetime(2026, 11, 23, tzinfo=UTC),
            "week_end": datetime(2026, 11, 30, tzinfo=UTC),
        },
    )
    assert process_branch(connection, branch_id, date(2026, 12, 20)) == (4, 0)
    anomaly = (
        connection.execute(
            text("SELECT status, qualification_state FROM anomalies WHERE branch_id = :branch_id"),
            {"branch_id": branch_id},
        )
        .mappings()
        .one()
    )
    assert (anomaly["status"], anomaly["qualification_state"]) == ("open", "cleared")


def test_incomplete_metric_week_is_rejected(metrics_branch):
    connection, branch_id, _ = metrics_branch
    with pytest.raises(ValueError, match="complete Monday-to-Sunday"):
        compute_and_persist_branch_metrics(
            connection, branch_id, date(2026, 12, 14), date(2026, 12, 17)
        )


def test_detector_suppresses_small_drop_and_sparse_baseline(metrics_branch):
    connection, branch_id, _ = metrics_branch
    for week, value in enumerate((5.0, 5.0, 5.0, 4.8)):
        connection.execute(
            text(
                "INSERT INTO branch_metrics (branch_id, period_start, metric, value, volume) "
                "VALUES (:branch_id, :period_start, 'avg_rating', :value, 5)"
            ),
            {
                "branch_id": branch_id,
                "period_start": datetime.combine(
                    date(2026, 11, 23) + timedelta(weeks=week), datetime.min.time(), UTC
                ),
                "value": value,
            },
        )
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 0


def test_detector_reconciles_late_data_without_changing_workflow_status(metrics_branch):
    connection, branch_id, _ = metrics_branch
    start = date(2026, 11, 23)
    for week, value in enumerate((5.0, 5.0, 5.0, 4.0)):
        connection.execute(
            text(
                "INSERT INTO branch_metrics (branch_id, period_start, metric, value, volume) "
                "VALUES (:branch_id, :period_start, 'avg_rating', :value, 5)"
            ),
            {
                "branch_id": branch_id,
                "period_start": datetime.combine(
                    start + timedelta(weeks=week), datetime.min.time(), UTC
                ),
                "value": value,
            },
        )

    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 1
    anomaly = (
        connection.execute(
            text(
                "SELECT id, status, qualification_state, current_value "
                "FROM anomalies WHERE branch_id = :branch_id"
            ),
            {"branch_id": branch_id},
        )
        .mappings()
        .one()
    )
    anomaly_id = anomaly["id"]
    assert (anomaly["status"], anomaly["qualification_state"], anomaly["current_value"]) == (
        "open",
        "active",
        4.0,
    )
    connection.execute(
        text("UPDATE anomalies SET status = 'investigating' WHERE id = :id"),
        {"id": anomaly_id},
    )
    connection.execute(
        text(
            "UPDATE branch_metrics SET value = 4.8 WHERE branch_id = :branch_id "
            "AND period_start = :period_start"
        ),
        {"branch_id": branch_id, "period_start": datetime(2026, 12, 14, tzinfo=UTC)},
    )
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 0
    anomaly = (
        connection.execute(
            text(
                "SELECT id, status, qualification_state, current_value "
                "FROM anomalies WHERE branch_id = :branch_id"
            ),
            {"branch_id": branch_id},
        )
        .mappings()
        .one()
    )
    assert (
        anomaly["id"],
        anomaly["status"],
        anomaly["qualification_state"],
        anomaly["current_value"],
    ) == (
        anomaly_id,
        "investigating",
        "cleared",
        4.8,
    )
    connection.execute(
        text(
            "UPDATE branch_metrics SET volume = 4 WHERE branch_id = :branch_id "
            "AND period_start = :period_start"
        ),
        {"branch_id": branch_id, "period_start": datetime(2026, 12, 14, tzinfo=UTC)},
    )
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 0
    anomaly = (
        connection.execute(
            text("SELECT status, qualification_state FROM anomalies WHERE id = :id"),
            {"id": anomaly_id},
        )
        .mappings()
        .one()
    )
    assert (anomaly["status"], anomaly["qualification_state"]) == (
        "investigating",
        "insufficient_data",
    )
    connection.execute(
        text(
            "UPDATE branch_metrics SET value = 4, volume = 5 WHERE branch_id = :branch_id "
            "AND period_start = :period_start"
        ),
        {"branch_id": branch_id, "period_start": datetime(2026, 12, 14, tzinfo=UTC)},
    )
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 0
    anomaly = (
        connection.execute(
            text(
                "SELECT id, status, qualification_state FROM anomalies WHERE branch_id = :branch_id"
            ),
            {"branch_id": branch_id},
        )
        .mappings()
        .one()
    )
    assert (anomaly["id"], anomaly["status"], anomaly["qualification_state"]) == (
        anomaly_id,
        "investigating",
        "active",
    )


def test_backfill_recomputes_range_and_is_resumable(metrics_branch):
    connection, branch_id, source_id = metrics_branch
    start = date(2026, 11, 23)
    for week, rating in enumerate((5, 5, 5, 4)):
        for _ in range(5):
            connection.execute(
                text(
                    "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, "
                    "rating, rating_raw, rating_scale, text, created_at) "
                    "VALUES (:branch_id, :source_id, :external_id, :hash, :rating, "
                    "'5', '1-5', 'test', :created_at)"
                ),
                {
                    "branch_id": branch_id,
                    "source_id": source_id,
                    "external_id": uuid.uuid4().hex,
                    "hash": uuid.uuid4().hex,
                    "rating": rating,
                    "created_at": datetime.combine(
                        start + timedelta(weeks=week), datetime.min.time(), UTC
                    ),
                },
            )
    from detection.run import backfill_branch

    class TestEngine:
        @contextmanager
        def begin(self):
            yield connection

    engine = TestEngine()
    assert backfill_branch(engine, branch_id, start, date(2026, 12, 20)) == (4, 1)
    assert backfill_branch(engine, branch_id, start, date(2026, 12, 20)) == (4, 0)
    assert (
        connection.execute(
            text("SELECT count(*) FROM anomalies WHERE branch_id = :branch_id"),
            {"branch_id": branch_id},
        ).scalar_one()
        == 1
    )
    connection.execute(
        text(
            "UPDATE branch_metrics SET value = 4 WHERE branch_id = :branch_id "
            "AND period_start = :period_start"
        ),
        {"branch_id": branch_id, "period_start": datetime(2026, 12, 14, tzinfo=UTC)},
    )
    connection.execute(
        text(
            "UPDATE branch_metrics SET volume = 4 WHERE branch_id = :branch_id "
            "AND period_start = :period_start"
        ),
        {"branch_id": branch_id, "period_start": datetime(2026, 11, 23, tzinfo=UTC)},
    )
    assert detect_and_persist_rating_anomaly(connection, branch_id, date(2026, 12, 20)) == 0
