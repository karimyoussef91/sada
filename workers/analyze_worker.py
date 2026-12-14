import logging
import socket
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime

from redis import Redis
from redis.exceptions import ResponseError
from sqlalchemy import Engine, text

from analysis.absa import (
    Review,
    SentimentAnalyzer,
    analyze_batch,
    review_fingerprint,
)
from analysis.factory import create_analyzer
from analysis.store import save_results
from core.clients import get_engine, get_redis
from core.queue import ANALYSIS_EVENT, publish_outbox_batch
from core.settings import settings

log = logging.getLogger("analysis-worker")


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _fields(message: dict) -> dict[str, str]:
    return {_text(key): _text(value) for key, value in message.items()}


def ensure_consumer_group(redis_client: Redis, stream: str, group: str) -> None:
    try:
        redis_client.xgroup_create(stream, group, id="0-0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _ack(redis_client: Redis, stream: str, group: str, message_ids: list[str]) -> None:
    if message_ids:
        redis_client.xack(stream, group, *message_ids)


def _dead_letter(
    redis_client: Redis,
    stream: str,
    group: str,
    dead_letter_stream: str,
    message_id: str,
    fields: dict[str, str],
    error: Exception,
    attempts: int,
) -> None:
    redis_client.xadd(
        dead_letter_stream,
        {
            **fields,
            "original_message_id": message_id,
            "error_type": error.__class__.__name__,
            "error": "Analysis job moved to dead-letter stream; inspect worker logs by message ID",
            "attempts": str(attempts),
            "failed_at": datetime.now(UTC).isoformat(),
        },
    )
    _ack(redis_client, stream, group, [message_id])


def _delivery_count(redis_client: Redis, stream: str, group: str, message_id: str) -> int:
    pending = redis_client.xpending_range(stream, group, min=message_id, max=message_id, count=1)
    if not pending:
        return 1
    return int(pending[0]["times_delivered"])


def _handle_transient_failure(
    redis_client: Redis,
    stream: str,
    group: str,
    dead_letter_stream: str,
    jobs: list[tuple[str, dict[str, str]]],
    error: Exception,
    max_attempts: int,
) -> int:
    dead_lettered = 0
    for message_id, fields in jobs:
        attempts = _delivery_count(redis_client, stream, group, message_id)
        if attempts >= max_attempts:
            _dead_letter(
                redis_client,
                stream,
                group,
                dead_letter_stream,
                message_id,
                fields,
                error,
                attempts,
            )
            dead_lettered += 1
    return dead_lettered


def process_messages(
    engine: Engine,
    redis_client: Redis,
    analyzer: SentimentAnalyzer,
    messages: list[tuple[str, dict]],
    *,
    stream: str,
    group: str,
    dead_letter_stream: str,
    max_attempts: int,
) -> dict[str, int]:
    jobs: list[tuple[str, dict[str, str]]] = [
        (_text(message_id), _fields(fields)) for message_id, fields in messages
    ]
    by_review_id: dict[int, list[tuple[str, dict[str, str]]]] = defaultdict(list)
    failed = []
    completed = []
    for message_id, fields in jobs:
        try:
            if fields.get("event_type") != ANALYSIS_EVENT:
                raise ValueError("Unsupported analysis event type")
            by_review_id[int(fields["review_id"])].append((message_id, fields))
        except (KeyError, ValueError) as exc:
            failed.append((message_id, fields, exc))

    provenance = analyzer.provenance
    pending_reviews = []
    pending_jobs: list[tuple[str, dict[str, str]]] = []
    with engine.connect() as connection:
        for review_id, review_jobs in by_review_id.items():
            row = connection.execute(
                text("SELECT id, text, content_hash FROM reviews WHERE id = :id"),
                {"id": review_id},
            ).one_or_none()
            if row is None:
                failed.extend(
                    (message_id, fields, ValueError("Review does not exist"))
                    for message_id, fields in review_jobs
                )
                continue
            if any(fields.get("content_hash") != row.content_hash for _, fields in review_jobs):
                failed.extend(
                    (message_id, fields, ValueError("Queued review content hash is stale"))
                    for message_id, fields in review_jobs
                )
                continue
            existing_hash = connection.execute(
                text(
                    "SELECT review_hash FROM review_analysis WHERE review_id = :review_id "
                    "AND analyzer = :analyzer AND model = :model AND version = :version"
                ),
                {
                    "review_id": review_id,
                    "analyzer": provenance.analyzer,
                    "model": provenance.model,
                    "version": provenance.version,
                },
            ).scalar_one_or_none()
            if existing_hash is not None:
                if existing_hash != review_fingerprint(row.text):
                    failed.extend(
                        (
                            message_id,
                            fields,
                            ValueError("Existing analysis is for different review content"),
                        )
                        for message_id, fields in review_jobs
                    )
                else:
                    completed.extend(message_id for message_id, _ in review_jobs)
                continue
            pending_reviews.append(Review(id=row.id, text=row.text))
            pending_jobs.extend(review_jobs)

    for message_id, fields, error in failed:
        _dead_letter(
            redis_client,
            stream,
            group,
            dead_letter_stream,
            message_id,
            fields,
            error,
            _delivery_count(redis_client, stream, group, message_id),
        )
    _ack(redis_client, stream, group, completed)
    if not pending_reviews:
        return {
            "analyzed": 0,
            "acknowledged": len(completed) + len(failed),
            "dead_lettered": len(failed),
        }

    try:
        results = analyze_batch(analyzer, pending_reviews)
        with engine.begin() as connection:
            saved = save_results(connection, pending_reviews, results, provenance)
    except Exception as exc:
        retry_dead_lettered = _handle_transient_failure(
            redis_client, stream, group, dead_letter_stream, pending_jobs, exc, max_attempts
        )
        log.warning(
            "Analysis batch failed (%s); messages remain pending for retry", exc.__class__.__name__
        )
        return {
            "analyzed": 0,
            "acknowledged": len(completed) + len(failed) + retry_dead_lettered,
            "dead_lettered": len(failed) + retry_dead_lettered,
        }

    _ack(redis_client, stream, group, [message_id for message_id, _ in pending_jobs])
    return {
        "analyzed": saved,
        "acknowledged": len(completed) + len(pending_jobs),
        "dead_lettered": len(failed),
    }


def run_once(
    engine: Engine,
    redis_client: Redis,
    analyzer: SentimentAnalyzer | None,
    consumer: str,
    *,
    stream: str,
    group: str,
    dead_letter_stream: str,
    batch_size: int,
    max_attempts: int,
    claim_idle_ms: int,
    outbox_batch_size: int = 100,
    block_ms: int = 1000,
) -> dict[str, int]:
    ensure_consumer_group(redis_client, stream, group)
    with engine.begin() as connection:
        published, publish_failures = publish_outbox_batch(
            connection, redis_client, stream, batch_size=outbox_batch_size
        )

    if analyzer is None:
        return {
            "published": published,
            "publish_failures": publish_failures,
            "analyzed": 0,
            "acknowledged": 0,
            "dead_lettered": 0,
        }

    claimed = redis_client.xautoclaim(
        stream,
        group,
        consumer,
        min_idle_time=claim_idle_ms,
        start_id="0-0",
        count=batch_size,
    )
    reclaimed_messages = claimed[1]
    result = {
        "published": published,
        "publish_failures": publish_failures,
        "analyzed": 0,
        "acknowledged": 0,
        "dead_lettered": 0,
    }
    if reclaimed_messages:
        processed = process_messages(
            engine,
            redis_client,
            analyzer,
            reclaimed_messages,
            stream=stream,
            group=group,
            dead_letter_stream=dead_letter_stream,
            max_attempts=max_attempts,
        )
        for key, value in processed.items():
            result[key] += value

    remaining = batch_size - len(reclaimed_messages)
    new_messages = []
    if remaining > 0:
        new_messages = redis_client.xreadgroup(
            group,
            consumer,
            {stream: ">"},
            count=remaining,
            block=block_ms,
        )
    for _, entries in new_messages:
        processed = process_messages(
            engine,
            redis_client,
            analyzer,
            entries,
            stream=stream,
            group=group,
            dead_letter_stream=dead_letter_stream,
            max_attempts=max_attempts,
        )
        for key, value in processed.items():
            result[key] += value
    return result


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    consumer = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
    engine = get_engine()
    redis_client = get_redis()
    log.info("analysis worker starting consumer=%s stream=%s", consumer, settings.analysis_stream)
    while True:
        try:
            try:
                analyzer = create_analyzer(settings)
            except ValueError:
                analyzer = None
            batch_size = min(
                settings.analysis_batch_size,
                analyzer.max_batch_size if analyzer is not None else settings.analysis_batch_size,
            )
            if batch_size < 1 or settings.analysis_max_attempts < 1:
                raise ValueError("Analysis batch size and max attempts must be positive")
            stats = run_once(
                engine,
                redis_client,
                analyzer,
                consumer,
                stream=settings.analysis_stream,
                group=settings.analysis_consumer_group,
                dead_letter_stream=settings.analysis_dead_letter_stream,
                batch_size=batch_size,
                max_attempts=settings.analysis_max_attempts,
                claim_idle_ms=settings.analysis_claim_idle_ms,
                outbox_batch_size=settings.outbox_dispatch_batch_size,
            )
            if stats["published"] or stats["analyzed"] or stats["dead_lettered"]:
                log.info("analysis worker stats=%s", stats)
            if analyzer is None:
                log.info("No analyzer configured; published jobs will wait in the Redis stream")
                time.sleep(30)
        except ValueError as exc:
            log.warning("Analyzer is not configured (%s); worker idling", exc.__class__.__name__)
            time.sleep(30)
        except Exception as exc:
            log.error("Analysis worker iteration failed (%s)", exc.__class__.__name__)
            time.sleep(2)


if __name__ == "__main__":
    main()
