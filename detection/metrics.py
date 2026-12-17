from datetime import date, datetime, time, timedelta

from sqlalchemy import text


def _utc_day(value: date) -> datetime:
    return datetime.combine(value, time.min)


def compute_and_persist_branch_metrics(
    connection, branch_id: int, period_start: date, period_end: date
) -> int:
    week = period_start
    persisted = 0
    while week <= period_end:
        week_end = min(week + timedelta(days=7), period_end + timedelta(days=1))

        rating = (
            connection.execute(
                text(
                    "SELECT avg(r.rating::float) AS value, count(*) AS volume "
                    "FROM reviews r WHERE r.branch_id = :branch_id "
                    "AND r.created_at >= :start AND r.created_at < :end"
                ),
                {
                    "branch_id": branch_id,
                    "start": _utc_day(week),
                    "end": _utc_day(week_end),
                },
            )
            .mappings()
            .one()
        )
        if rating["volume"]:
            connection.execute(
                text(
                    "INSERT INTO branch_metrics (branch_id, period_start, metric, aspect, value, volume) "
                    "VALUES (:branch_id, :period_start, 'avg_rating', NULL, :value, :volume) "
                    "ON CONFLICT (branch_id, period_start, metric, aspect) "
                    "DO UPDATE SET value = EXCLUDED.value, volume = EXCLUDED.volume"
                ),
                {
                    "branch_id": branch_id,
                    "period_start": _utc_day(week),
                    "value": rating["value"],
                    "volume": rating["volume"],
                },
            )
            persisted += 1

        aspects = connection.execute(
            text(
                "SELECT ra.aspect, "
                "count(*) FILTER (WHERE ra.polarity = 'negative')::float / count(*) AS value, "
                "count(*) AS volume "
                "FROM review_aspects ra JOIN review_analysis analysis ON analysis.id = ra.analysis_id "
                "JOIN reviews r ON r.id = analysis.review_id "
                "WHERE r.branch_id = :branch_id AND r.created_at >= :start AND r.created_at < :end "
                "GROUP BY ra.aspect"
            ),
            {
                "branch_id": branch_id,
                "start": _utc_day(week),
                "end": _utc_day(week_end),
            },
        ).mappings()
        for aspect in aspects:
            connection.execute(
                text(
                    "INSERT INTO branch_metrics (branch_id, period_start, metric, aspect, value, volume) "
                    "VALUES (:branch_id, :period_start, 'negative_ratio', :aspect, :value, :volume) "
                    "ON CONFLICT (branch_id, period_start, metric, aspect) "
                    "DO UPDATE SET value = EXCLUDED.value, volume = EXCLUDED.volume"
                ),
                {
                    "branch_id": branch_id,
                    "period_start": _utc_day(week),
                    "aspect": aspect["aspect"],
                    "value": aspect["value"],
                    "volume": aspect["volume"],
                },
            )
            persisted += 1
        week += timedelta(days=7)
    return persisted


def detect_and_persist_rating_anomaly(
    connection, branch_id: int, period_end: date, z_threshold: float = -1.0
) -> int:
    rows = connection.execute(
        text(
            "SELECT period_start, value FROM branch_metrics "
            "WHERE branch_id = :branch_id AND metric = 'avg_rating' AND aspect IS NULL "
            "AND period_start <= :period_end ORDER BY period_start"
        ),
        {"branch_id": branch_id, "period_end": _utc_day(period_end)},
    ).mappings()

    values = [(row["period_start"].date(), float(row["value"])) for row in rows]
    if len(values) < 3:
        return 0

    latest_period, current = values[-1]
    baseline = [value for period, value in values[-11:-1] if period < latest_period]
    if not baseline:
        return 0
    baseline_value = sum(baseline) / len(baseline)
    from statistics import pstdev

    spread = pstdev(baseline)
    z_score = (
        0.0
        if spread == 0 and current == baseline_value
        else (current - baseline_value) / (spread or 0.001)
    )
    if z_score >= z_threshold:
        return 0

    result = connection.execute(
        text(
            "INSERT INTO anomalies (branch_id, metric, aspect, period_start, window_start, current_value, baseline_value, z_score, status) "
            "SELECT :branch_id, 'avg_rating', NULL, :period_start, :window_start, :current, :baseline, :z_score, 'open' "
            "WHERE NOT EXISTS (SELECT 1 FROM anomalies WHERE branch_id = :branch_id AND metric = 'avg_rating' AND period_start = :period_start) "
            "RETURNING id"
        ),
        {
            "branch_id": branch_id,
            "period_start": _utc_day(latest_period),
            "window_start": _utc_day(values[-11][0])
            if len(values) >= 11
            else _utc_day(values[0][0]),
            "current": current,
            "baseline": baseline_value,
            "z_score": z_score,
        },
    ).scalar_one_or_none()
    return 1 if result is not None else 0
