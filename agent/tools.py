from datetime import date, datetime, time, timedelta

from sqlalchemy import text


def _utc_day(value: date) -> datetime:
    return datetime.combine(value, time.min)


def get_branch_trend(connection, branch_id: int, period_start: date, period_end: date) -> dict:
    rows = connection.execute(
        text(
            "SELECT date_trunc('week', r.created_at) AS period, "
            "avg(r.rating::float) AS avg_rating, count(*) AS volume "
            "FROM reviews r WHERE r.branch_id = :branch_id "
            "AND r.created_at >= :start AND r.created_at < :end "
            "GROUP BY 1 ORDER BY 1"
        ),
        {
            "branch_id": branch_id,
            "start": _utc_day(period_start),
            "end": _utc_day(period_end + timedelta(days=1)),
        },
    ).mappings()
    return {"points": [dict(row) for row in rows]}


def aspect_breakdown(connection, branch_id: int, before: date, after: date) -> dict:
    rows = connection.execute(
        text(
            "SELECT ra.aspect, ra.polarity, count(*) AS volume "
            "FROM review_aspects ra JOIN review_analysis analysis ON analysis.id = ra.analysis_id "
            "JOIN reviews r ON r.id = analysis.review_id "
            "WHERE r.branch_id = :branch_id AND r.created_at >= :before "
            "AND r.created_at < :after GROUP BY ra.aspect, ra.polarity "
            "ORDER BY ra.aspect, ra.polarity"
        ),
        {
            "branch_id": branch_id,
            "before": _utc_day(before),
            "after": _utc_day(after + timedelta(days=1)),
        },
    ).mappings()
    breakdown = {}
    for row in rows:
        breakdown.setdefault(
            row["aspect"], {"positive": 0, "negative": 0, "neutral": 0, "mixed": 0}
        )
        breakdown[row["aspect"]][row["polarity"]] = row["volume"]
    return breakdown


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
