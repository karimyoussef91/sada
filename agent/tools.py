from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import text


def _utc_day(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=UTC)


def get_branch_trend(
    connection,
    branch_id: int,
    metric: str,
    period_start: date,
    period_end: date,
    aspect: str | None = None,
) -> dict:
    if metric not in {"avg_rating", "negative_ratio"}:
        raise ValueError("Unsupported branch metric")
    if metric == "negative_ratio" and aspect is None:
        raise ValueError("negative_ratio trends require an aspect")
    if period_end < period_start:
        raise ValueError("period_end must be on or after period_start")
    first_week = period_start - timedelta(days=period_start.weekday())
    last_week = period_end - timedelta(days=period_end.weekday())
    rows = connection.execute(
        text(
            "SELECT period_start, metric, aspect, value, volume FROM branch_metrics "
            "WHERE branch_id = :branch_id AND metric = :metric "
            "AND aspect IS NOT DISTINCT FROM :aspect "
            "AND period_start >= :start AND period_start < :end "
            "ORDER BY period_start"
        ),
        {
            "branch_id": branch_id,
            "metric": metric,
            "aspect": aspect,
            "start": _utc_day(first_week),
            "end": _utc_day(last_week + timedelta(days=7)),
        },
    ).mappings()
    return {
        "metric": metric,
        "aspect": aspect,
        "period_start": first_week,
        "period_end": last_week + timedelta(days=6),
        "points": [dict(row) for row in rows],
    }


def source_split(connection, branch_id: int, period_start: date, period_end: date) -> dict:
    rows = connection.execute(
        text(
            "SELECT s.kind AS source, avg(r.rating::float) AS avg_rating, count(*) AS volume "
            "FROM reviews r JOIN sources s ON s.id = r.source_id "
            "WHERE r.branch_id = :branch_id AND r.created_at >= :start "
            "AND r.created_at < :end GROUP BY s.kind ORDER BY s.kind"
        ),
        {
            "branch_id": branch_id,
            "start": _utc_day(period_start),
            "end": _utc_day(period_end + timedelta(days=1)),
        },
    ).mappings()
    return {"sources": [dict(row) for row in rows]}


def search_reviews(
    connection, branch_id: int, aspect: str, period_start: date, period_end: date, limit: int = 5
) -> dict:
    rows = connection.execute(
        text(
            "SELECT r.id AS review_id, r.text, r.created_at, s.kind AS source, "
            "aspect_result.polarity, aspect_result.evidence_span "
            "FROM reviews r JOIN sources s ON s.id = r.source_id "
            "JOIN LATERAL ("
            " SELECT aspect.polarity, aspect.evidence_span "
            " FROM review_analysis analysis "
            " JOIN review_aspects aspect ON aspect.analysis_id = analysis.id "
            " WHERE analysis.review_id = r.id AND aspect.aspect = :aspect "
            " ORDER BY analysis.created_at DESC, analysis.id DESC LIMIT 1"
            ") AS aspect_result ON true "
            "WHERE r.branch_id = :branch_id AND aspect_result.polarity = 'negative' "
            "AND r.created_at >= :start AND r.created_at < :end "
            "ORDER BY r.created_at DESC, r.id DESC LIMIT :limit"
        ),
        {
            "branch_id": branch_id,
            "aspect": aspect,
            "start": _utc_day(period_start),
            "end": _utc_day(period_end + timedelta(days=1)),
            "limit": limit,
        },
    ).mappings()
    evidence = []
    for row in rows:
        evidence_span = row["evidence_span"]
        if not evidence_span or evidence_span not in row["text"]:
            continue
        evidence.append(
            {
                "review_id": row["review_id"],
                "source": row["source"],
                "created_at": row["created_at"],
                "aspect": aspect,
                "polarity": row["polarity"],
                "quote": evidence_span,
            }
        )
    return {"evidence": evidence}


def compare_branches(connection, branch_id: int, period_start: date, period_end: date) -> dict:
    rows = connection.execute(
        text(
            "SELECT b.id, b.name, avg(r.rating::float) AS avg_rating, count(*) AS volume "
            "FROM branches b JOIN reviews r ON r.branch_id = b.id "
            "JOIN brands brand ON brand.id = b.brand_id "
            "WHERE brand.id = (SELECT brand_id FROM branches WHERE id = :branch_id) "
            "AND r.created_at >= :start AND r.created_at < :end "
            "GROUP BY b.id, b.name ORDER BY b.name"
        ),
        {
            "branch_id": branch_id,
            "start": _utc_day(period_start),
            "end": _utc_day(period_end + timedelta(days=1)),
        },
    ).mappings()
    return {"branches": [dict(row) for row in rows]}
