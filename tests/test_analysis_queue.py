import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

import pytest
from sqlalchemy import text

from analysis.absa import (
    AnalysisCapabilities,
    AnalyzerVersion,
    AspectSentiment,
    ReviewAnalysis,
)
from core.clients import get_engine, get_redis
from core.queue import ANALYSIS_EVENT, enqueue_review_analysis, publish_outbox_batch
from workers.analyze_worker import ensure_consumer_group, process_messages, run_once


@pytest.fixture
def stream_names():
    suffix = uuid.uuid4().hex
    stream = f"test:sada:analysis:{suffix}"
    dead = f"test:sada:analysis:dead:{suffix}"
    group = f"test-workers-{suffix}"
    yield stream, dead, group
    get_redis().delete(stream, dead)


@pytest.fixture
def stored_review():
    token = uuid.uuid4().hex
    engine = get_engine()
    with engine.begin() as conn:
        brand_id = conn.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"queue-{token}"},
        ).scalar_one()
        branch_id = conn.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand, 'test', 'Cairo') RETURNING id"
            ),
            {"brand": brand_id},
        ).scalar_one()
        source_id = conn.execute(
            text("INSERT INTO sources (kind) VALUES (:kind) RETURNING id"),
            {"kind": f"queue_{token}"},
        ).scalar_one()
        review_id = conn.execute(
            text(
                "INSERT INTO reviews "
                "(branch_id, source_id, external_id, text, created_at, content_hash) "
                "VALUES (:branch, :source, 'external', 'good food', now(), :hash) RETURNING id"
            ),
            {"branch": branch_id, "source": source_id, "hash": token},
        ).scalar_one()
    yield review_id, token
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM analysis_outbox WHERE payload->>'review_id' = :id"),
            {"id": str(review_id)},
        )
        conn.execute(text("DELETE FROM reviews WHERE id = :id"), {"id": review_id})
        conn.execute(text("DELETE FROM branches WHERE id = :id"), {"id": branch_id})
        conn.execute(text("DELETE FROM brands WHERE id = :id"), {"id": brand_id})
        conn.execute(text("DELETE FROM sources WHERE id = :id"), {"id": source_id})


class FakeAnalyzer:
    max_batch_size = 20
    capabilities = AnalysisCapabilities(overall_sentiment=True, aspects=True)
    provenance = AnalyzerVersion("fake", "test-model", "test-prompt")

    def analyze(self, reviews):
        return [
            ReviewAnalysis(
                review_id=review.id,
                overall_sentiment="positive",
                aspects=[
                    AspectSentiment(aspect="taste", polarity="positive", evidence_span="good food")
                ],
            )
            for review in reviews
        ]


class FailingAnalyzer(FakeAnalyzer):
    def analyze(self, reviews):
        raise RuntimeError("temporary provider outage")


def test_outbox_publishes_ids_and_marks_row_published(stream_names):
    token = uuid.uuid4().hex
    review_id = int(token[:8], 16)
    content_hash = f"fingerprint-{token}"
    idempotency_key = f"{review_id}:{content_hash}"
    redis_client = get_redis()
    stream, _, _ = stream_names
    try:
        with get_engine().begin() as conn:
            enqueue_review_analysis(conn, review_id, content_hash)
            result = publish_outbox_batch(conn, redis_client, stream, batch_size=10)
            assert result == (1, 0)
            outbox = conn.execute(
                text("SELECT published_at FROM analysis_outbox WHERE idempotency_key = :key"),
                {"key": idempotency_key},
            ).scalar_one()
            assert outbox is not None
        messages = redis_client.xrange(stream)
        assert len(messages) == 1
        fields = {k.decode(): v.decode() for k, v in messages[0][1].items()}
        assert fields["event_type"] == ANALYSIS_EVENT
        assert fields["review_id"] == str(review_id)
        assert "text" not in fields
    finally:
        with get_engine().begin() as conn:
            conn.execute(
                text("DELETE FROM analysis_outbox WHERE idempotency_key = :key"),
                {"key": idempotency_key},
            )


def test_consumer_group_assigns_messages_to_distinct_consumers(stream_names):
    redis_client = get_redis()
    stream, _, group = stream_names
    ensure_consumer_group(redis_client, stream, group)
    redis_client.xadd(stream, {"review_id": "101"})
    redis_client.xadd(stream, {"review_id": "102"})
    first = redis_client.xreadgroup(group, "worker-a", {stream: ">"}, count=1)[0][1]
    second = redis_client.xreadgroup(group, "worker-b", {stream: ">"}, count=1)[0][1]
    assert first[0][0] != second[0][0]
    assert first[0][1][b"review_id"] != second[0][1][b"review_id"]


def test_workers_analyze_multiple_reviews_concurrently(stored_review, stream_names):
    review_id, content_hash = stored_review
    stream, dead, group = stream_names
    redis_client = get_redis()
    engine = get_engine()
    barrier = Barrier(2, timeout=10)
    extra_ids = []

    class ConcurrentAnalyzer(FakeAnalyzer):
        def analyze(self, reviews):
            barrier.wait()
            return super().analyze(reviews)

    analyzer = ConcurrentAnalyzer()
    try:
        with engine.begin() as conn:
            for index in range(3):
                extra_id = conn.execute(
                    text(
                        "INSERT INTO reviews (branch_id, source_id, external_id, text, "
                        "created_at, content_hash) SELECT branch_id, source_id, :external_id, "
                        "text, now(), :content_hash FROM reviews WHERE id = :id RETURNING id"
                    ),
                    {
                        "id": review_id,
                        "external_id": f"parallel-{index}",
                        "content_hash": f"{content_hash}-{index}",
                    },
                ).scalar_one()
                extra_ids.append(extra_id)

        jobs = [(review_id, content_hash)] + [
            (extra_id, f"{content_hash}-{index}") for index, extra_id in enumerate(extra_ids)
        ]
        ensure_consumer_group(redis_client, stream, group)
        for job_id, job_hash in jobs:
            redis_client.xadd(
                stream,
                {"event_type": ANALYSIS_EVENT, "review_id": str(job_id), "content_hash": job_hash},
            )

        def consume(consumer):
            deliveries = redis_client.xreadgroup(group, consumer, {stream: ">"}, count=2)
            entries = deliveries[0][1] if deliveries else []
            result = process_messages(
                engine,
                redis_client,
                analyzer,
                entries,
                stream=stream,
                group=group,
                dead_letter_stream=dead,
                max_attempts=3,
            )
            return entries, result

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(consume, consumer) for consumer in ("worker-a", "worker-b")]
            worker_results = [future.result(timeout=15) for future in futures]

        assert [len(entries) for entries, _ in worker_results] == [2, 2]
        assert all(result["analyzed"] == 2 for _, result in worker_results)
        assert redis_client.xpending(stream, group)["pending"] == 0
        assert redis_client.xlen(dead) == 0
        with engine.connect() as conn:
            saved = conn.execute(
                text(
                    "SELECT review_id, count(*) FROM review_analysis "
                    "WHERE review_id = ANY(:ids) AND analyzer = 'fake' GROUP BY review_id"
                ),
                {"ids": [job_id for job_id, _ in jobs]},
            ).all()
        assert dict(saved) == {job_id: 1 for job_id, _ in jobs}
    finally:
        if extra_ids:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM reviews WHERE id = ANY(:ids)"), {"ids": extra_ids})


def test_outbox_publish_failure_records_bounded_retry():
    token = uuid.uuid4().hex
    review_id = int(token[:8], 16)
    content_hash = f"fingerprint-{token}"
    idempotency_key = f"{review_id}:{content_hash}"

    class UnavailableRedis:
        def xadd(self, stream, fields):
            raise ConnectionError("redis is unavailable")

    try:
        with get_engine().begin() as conn:
            enqueue_review_analysis(conn, review_id, content_hash)
            assert publish_outbox_batch(conn, UnavailableRedis(), "test:offline") == (0, 1)
            row = conn.execute(
                text(
                    "SELECT published_at, dispatch_attempts, next_attempt_at, last_error "
                    "FROM analysis_outbox WHERE idempotency_key=:key"
                ),
                {"key": idempotency_key},
            ).one()
            assert row.published_at is None
            assert row.dispatch_attempts == 1
            assert row.next_attempt_at > datetime.now(UTC)
            assert row.last_error == "ConnectionError"
    finally:
        with get_engine().begin() as conn:
            conn.execute(
                text("DELETE FROM analysis_outbox WHERE idempotency_key=:key"),
                {"key": idempotency_key},
            )


def test_outbox_to_stream_to_analysis_end_to_end(stored_review, stream_names):
    review_id, content_hash = stored_review
    redis_client = get_redis()
    stream, dead, group = stream_names
    with get_engine().begin() as conn:
        enqueue_review_analysis(conn, review_id, content_hash)

    result = run_once(
        get_engine(),
        redis_client,
        FakeAnalyzer(),
        "worker-e2e",
        stream=stream,
        group=group,
        dead_letter_stream=dead,
        batch_size=10,
        max_attempts=3,
        claim_idle_ms=1000,
        outbox_batch_size=10,
        block_ms=10,
    )
    assert result["published"] == 1
    assert result["analyzed"] == 1
    assert result["acknowledged"] == 1
    with get_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM review_analysis WHERE review_id = :id"),
                {"id": review_id},
            ).scalar_one()
            == 1
        )
        assert conn.execute(
            text(
                "SELECT published_at IS NOT NULL FROM analysis_outbox WHERE idempotency_key = :key"
            ),
            {"key": f"{review_id}:{content_hash}"},
        ).scalar_one()
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM review_aspects a "
                    "JOIN review_analysis r ON r.id=a.analysis_id "
                    "WHERE r.review_id=:id"
                ),
                {"id": review_id},
            ).scalar_one()
            == 1
        )


def test_outbox_publishes_when_provider_is_not_configured(stored_review, stream_names):
    review_id, content_hash = stored_review
    redis_client = get_redis()
    stream, dead, group = stream_names
    with get_engine().begin() as conn:
        enqueue_review_analysis(conn, review_id, content_hash)
    result = run_once(
        get_engine(),
        redis_client,
        None,
        "publisher-only",
        stream=stream,
        group=group,
        dead_letter_stream=dead,
        batch_size=10,
        max_attempts=3,
        claim_idle_ms=1000,
        block_ms=10,
    )
    assert result["published"] == 1
    assert result["analyzed"] == 0
    assert len(redis_client.xrange(stream)) == 1
    assert redis_client.xpending(stream, group)["pending"] == 0
    processed = run_once(
        get_engine(),
        redis_client,
        FakeAnalyzer(),
        "configured-worker",
        stream=stream,
        group=group,
        dead_letter_stream=dead,
        batch_size=10,
        max_attempts=3,
        claim_idle_ms=1000,
        block_ms=10,
    )
    assert processed["analyzed"] == 1


def test_worker_persists_before_ack_and_duplicate_delivery_is_safe(stored_review, stream_names):
    review_id, content_hash = stored_review
    redis_client = get_redis()
    stream, dead, group = stream_names
    ensure_consumer_group(redis_client, stream, group)
    redis_client.xadd(
        stream,
        {"event_type": ANALYSIS_EVENT, "review_id": str(review_id), "content_hash": content_hash},
    )
    delivered = redis_client.xreadgroup(group, "worker-a", {stream: ">"}, count=1)
    entries = delivered[0][1]
    first = process_messages(
        get_engine(),
        redis_client,
        FakeAnalyzer(),
        entries,
        stream=stream,
        group=group,
        dead_letter_stream=dead,
        max_attempts=3,
    )
    assert first["analyzed"] == 1
    assert redis_client.xpending(stream, group)["pending"] == 0
    with get_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM review_analysis WHERE review_id = :id"),
                {"id": review_id},
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM review_aspects a "
                    "JOIN review_analysis r ON r.id=a.analysis_id "
                    "WHERE r.review_id=:id"
                ),
                {"id": review_id},
            ).scalar_one()
            == 1
        )

    redis_client.xadd(
        stream,
        {"event_type": ANALYSIS_EVENT, "review_id": str(review_id), "content_hash": content_hash},
    )
    duplicate = redis_client.xreadgroup(group, "worker-a", {stream: ">"}, count=1)[0][1]
    second = process_messages(
        get_engine(),
        redis_client,
        FakeAnalyzer(),
        duplicate,
        stream=stream,
        group=group,
        dead_letter_stream=dead,
        max_attempts=3,
    )
    assert second["analyzed"] == 0
    assert second["acknowledged"] == 1
    with get_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT count(*) FROM review_analysis WHERE review_id = :id"),
                {"id": review_id},
            ).scalar_one()
            == 1
        )


def test_exhausted_provider_failures_are_dead_lettered(stored_review, stream_names):
    review_id, content_hash = stored_review
    redis_client = get_redis()
    stream, dead, group = stream_names
    redis_client.xadd(
        stream,
        {"event_type": ANALYSIS_EVENT, "review_id": str(review_id), "content_hash": content_hash},
    )
    first = run_once(
        get_engine(),
        redis_client,
        FailingAnalyzer(),
        "worker-a",
        stream=stream,
        group=group,
        dead_letter_stream=dead,
        batch_size=10,
        max_attempts=2,
        claim_idle_ms=1000,
        block_ms=10,
    )
    assert first["analyzed"] == 0
    assert redis_client.xpending(stream, group)["pending"] == 1
    second = run_once(
        get_engine(),
        redis_client,
        FailingAnalyzer(),
        "worker-b",
        stream=stream,
        group=group,
        dead_letter_stream=dead,
        batch_size=10,
        max_attempts=2,
        claim_idle_ms=0,
        block_ms=10,
    )
    assert second["dead_lettered"] == 1
    assert redis_client.xpending(stream, group)["pending"] == 0
    dead_entries = redis_client.xrange(dead)
    assert len(dead_entries) == 1
    fields = {k.decode(): v.decode() for k, v in dead_entries[0][1].items()}
    assert fields["review_id"] == str(review_id)
    assert fields["error_type"] == "RuntimeError"
