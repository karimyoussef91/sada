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


def get_aspect_negative_changes(
    connection,
    branch_id: int,
    before_start: date,
    before_end: date,
    current_start: date,
    current_end: date,
) -> list[dict]:
    rows = connection.execute(
        text(
            "SELECT aspect, period_start, value, volume FROM branch_metrics "
            "WHERE branch_id = :branch_id AND metric = 'negative_ratio' "
            "AND period_start >= :start AND period_start < :end "
            "ORDER BY aspect, period_start"
        ),
        {
            "branch_id": branch_id,
            "start": _utc_day(before_start),
            "end": _utc_day(current_end + timedelta(days=7)),
        },
    ).mappings()
    points: dict[str, dict[str, list[tuple[float, int]]]] = {}
    for row in rows:
        week = row["period_start"].date()
        period = "before" if week <= before_end else "current"
        if week < before_start or week >= current_end + timedelta(days=7):
            continue
        points.setdefault(row["aspect"], {"before": [], "current": []})[period].append(
            (float(row["value"]), row["volume"])
        )

    changes = []
    for aspect, periods in points.items():
        before_volume = sum(volume for _, volume in periods["before"])
        current_volume = sum(volume for _, volume in periods["current"])
        before_value = (
            sum(value * volume for value, volume in periods["before"]) / before_volume
            if before_volume
            else None
        )
        current_value = (
            sum(value * volume for value, volume in periods["current"]) / current_volume
            if current_volume
            else None
        )
        if before_value is not None and current_value is not None:
            changes.append(
                {
                    "aspect": aspect,
                    "before_value": before_value,
                    "current_value": current_value,
                    "delta": current_value - before_value,
                    "before_volume": before_volume,
                    "current_volume": current_volume,
                }
            )
    return sorted(changes, key=lambda item: item["delta"], reverse=True)


def detect_change_point(
    connection,
    branch_id: int,
    metric: str,
    aspect: str | None = None,
    period_start: date | None = None,
    period_end: date | None = None,
) -> dict:
    if metric not in {"avg_rating", "negative_ratio"}:
        raise ValueError("Unsupported branch metric")
    filters = ["branch_id = :branch_id", "metric = :metric"]
    params: dict = {"branch_id": branch_id, "metric": metric}
    if aspect is not None:
        filters.append("aspect = :aspect")
        params["aspect"] = aspect
    elif metric == "avg_rating":
        filters.append("aspect IS NULL")
    if period_start is not None:
        filters.append("period_start >= :period_start")
        params["period_start"] = _utc_day(period_start)
    if period_end is not None:
        filters.append("period_start <= :period_end")
        params["period_end"] = _utc_day(period_end)
    rows = connection.execute(
        text(
            "SELECT period_start, value, volume FROM branch_metrics WHERE "
            + " AND ".join(filters)
            + " ORDER BY period_start"
        ),
        params,
    ).mappings()
    points = [
        (row["period_start"].date(), float(row["value"]), row["volume"])
        for row in rows
        if row["volume"] >= 1
    ]
    changes = []
    if len(points) >= 4:
        for index in range(2, len(points) - 1):
            before = [value for _, value, volume in points[max(0, index - 2) : index] if volume]
            after = [value for _, value, volume in points[index : index + 2] if volume]
            if not before or not after:
                continue
            before_value = sum(before) / len(before)
            after_value = sum(after) / len(after)
            magnitude = after_value - before_value
            threshold = 0.1 if metric == "negative_ratio" else 0.3
            if abs(magnitude) >= threshold:
                changes.append(
                    {
                        "evidence_id": (
                            f"change:{metric}:{aspect or 'all'}:{points[index][0].isoformat()}"
                        ),
                        "period_start": points[index][0],
                        "before_value": before_value,
                        "after_value": after_value,
                        "change_magnitude": magnitude,
                    }
                )
    return {"change_points": changes, "metric": metric, "aspect": aspect}


def keyword_search_reviews(
    connection,
    branch_id: int,
    keywords: list[str],
    period_start: date,
    period_end: date,
    limit: int = 5,
) -> dict:
    normalized = [keyword.strip() for keyword in keywords if keyword.strip()]
    if not normalized:
        return {"evidence": []}
    rows = connection.execute(
        text(
            "SELECT r.id AS review_id, r.text, r.created_at, s.kind AS source, "
            "ra.evidence_span FROM reviews r JOIN sources s ON s.id = r.source_id "
            "LEFT JOIN LATERAL ("
            " SELECT ra.evidence_span FROM review_analysis a "
            " JOIN review_aspects ra ON ra.analysis_id = a.id "
            " WHERE a.review_id = r.id ORDER BY a.created_at DESC, a.id DESC LIMIT 1"
            ") ra ON true "
            "WHERE r.branch_id = :branch_id AND r.created_at >= :start "
            "AND r.created_at < :end ORDER BY r.created_at DESC, r.id DESC"
        ),
        {
            "branch_id": branch_id,
            "start": _utc_day(period_start),
            "end": _utc_day(period_end + timedelta(days=1)),
        },
    ).mappings()
    evidence = []
    for row in rows:
        text_value = str(row["text"] or "")
        matched = [keyword for keyword in normalized if keyword in text_value]
        if not matched:
            continue
        quote = row["evidence_span"] if row["evidence_span"] else text_value[:240]
        evidence.append(
            {
                "evidence_id": f"keyword:{row['review_id']}:{len(evidence) + 1}",
                "review_id": row["review_id"],
                "source": row["source"],
                "created_at": row["created_at"],
                "quote": quote,
                "keywords": matched,
            }
        )
        if len(evidence) >= limit:
            break
    return {"evidence": evidence}


def compare_competitor_branches(
    connection,
    branch_id: int,
    period_start: date,
    period_end: date,
    radius_km: float = 25.0,
) -> dict:
    row = (
        connection.execute(
            text("SELECT b.lat, b.lng, b.city FROM branches b WHERE b.id = :branch_id"),
            {"branch_id": branch_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return {"branches": []}
    competitors = connection.execute(
        text(
            "SELECT b.id, b.name, b.lat, b.lng, b.city, brand.is_competitor, "
            "avg(r.rating::float) AS avg_rating, count(r.rating) AS volume "
            "FROM branches b JOIN brands brand ON brand.id = b.brand_id "
            "LEFT JOIN reviews r ON r.branch_id = b.id "
            "AND r.created_at >= :start AND r.created_at < :end "
            "WHERE brand.is_competitor = true AND b.id != :branch_id "
            "GROUP BY b.id, b.name, b.lat, b.lng, b.city, brand.is_competitor "
            "ORDER BY b.name"
        ),
        {
            "branch_id": branch_id,
            "start": _utc_day(period_start),
            "end": _utc_day(period_end + timedelta(days=1)),
        },
    ).mappings()

    def haversine(lat1, lon1, lat2, lon2):
        if None in (lat1, lon1, lat2, lon2):
            return None
        import math

        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        delta_phi = math.radians(lat2 - lat1)
        delta_lambda = math.radians(lon2 - lon1)
        a = (
            math.sin(delta_phi / 2) ** 2
            + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
        )
        return 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0, 1 - a)))

    branches = []
    for competitor in competitors:
        distance = haversine(row["lat"], row["lng"], competitor["lat"], competitor["lng"])
        if row["lat"] is not None and distance is not None and distance > radius_km:
            continue
        if row["lat"] is None and competitor["city"].lower() != row["city"].lower():
            continue
        if competitor["volume"]:
            branches.append(
                {
                    "evidence_id": f"competitor:{competitor['id']}:{period_start.isoformat()}",
                    "branch_id": competitor["id"],
                    "branch_name": competitor["name"],
                    "average_rating": competitor["avg_rating"],
                    "volume": competitor["volume"],
                    "distance_km": distance,
                }
            )
    return {"branches": branches[:10]}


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
