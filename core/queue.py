import json
from datetime import UTC, datetime, timedelta

from redis import Redis
from sqlalchemy import Connection, text

ANALYSIS_EVENT = "review.analysis.requested"


def enqueue_review_analysis(connection: Connection, review_id: int, content_hash: str) -> None:
    idempotency_key = f"{review_id}:{content_hash}"
    payload = json.dumps({"review_id": review_id, "content_hash": content_hash})
    connection.execute(
        text(
            "INSERT INTO analysis_outbox (event_type, idempotency_key, payload) "
            "VALUES (:event_type, :idempotency_key, CAST(:payload AS jsonb)) "
            "ON CONFLICT (event_type, idempotency_key) DO NOTHING"
        ),
        {
            "event_type": ANALYSIS_EVENT,
            "idempotency_key": idempotency_key,
            "payload": payload,
        },
    )


def publish_outbox_batch(
    connection: Connection,
    redis_client: Redis,
    stream: str,
    batch_size: int = 100,
) -> tuple[int, int]:
    rows = connection.execute(
        text(
            "SELECT id, event_type, idempotency_key, payload, dispatch_attempts "
            "FROM analysis_outbox WHERE published_at IS NULL AND next_attempt_at <= now() "
            "ORDER BY id LIMIT :limit FOR UPDATE SKIP LOCKED"
        ),
        {"limit": batch_size},
    ).mappings()
    published = 0
    failed = 0
    for row in rows:
        event = dict(row["payload"])
        fields = {
            "outbox_id": str(row["id"]),
            "event_type": row["event_type"],
            "idempotency_key": row["idempotency_key"],
            **{key: str(value) for key, value in event.items()},
        }
        try:
            redis_client.xadd(stream, fields)
        except Exception as exc:
            attempts = row["dispatch_attempts"] + 1
            delay = min(300, 2 ** min(attempts, 8))
            connection.execute(
                text(
                    "UPDATE analysis_outbox SET dispatch_attempts = :attempts, "
                    "next_attempt_at = :next_attempt, last_error = :error WHERE id = :id"
                ),
                {
                    "attempts": attempts,
                    "next_attempt": datetime.now(UTC) + timedelta(seconds=delay),
                    "error": exc.__class__.__name__,
                    "id": row["id"],
                },
            )
            failed += 1
            continue
        connection.execute(
            text(
                "UPDATE analysis_outbox SET published_at = now(), "
                "dispatch_attempts = dispatch_attempts + 1, last_error = NULL WHERE id = :id"
            ),
            {"id": row["id"]},
        )
        published += 1
    return published, failed
