from datetime import UTC, date, datetime, time, timedelta
from statistics import pstdev

from sqlalchemy import text


def _utc_day(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=UTC)


def compute_and_persist_branch_metrics(
    connection, branch_id: int, period_start: date, period_end: date
) -> int:
    if period_end < period_start or period_start.weekday() != 0 or period_end.weekday() != 6:
        raise ValueError("Metric periods must cover complete Monday-to-Sunday weeks")
    week = period_start
    persisted = 0
    while week <= period_end:
        week_end = week + timedelta(days=7)
        connection.execute(
            text("SELECT pg_advisory_xact_lock(:branch_id, :period_key)"),
            {"branch_id": branch_id, "period_key": week.toordinal()},
        )
        connection.execute(
            text(
                "DELETE FROM branch_metrics WHERE branch_id = :branch_id "
                "AND period_start = :period_start "
                "AND metric IN ('negative_ratio', 'avg_rating')"
            ),
            {"branch_id": branch_id, "period_start": _utc_day(week)},
        )

        rating = (
            connection.execute(
                text(
                    "SELECT avg(r.rating::float) AS value, count(r.rating) AS volume "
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
                    "INSERT INTO branch_metrics "
                    "(branch_id, period_start, metric, aspect, value, volume) "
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
                "count(*) AS volume, avg(r.rating::float) AS avg_rating, "
                "count(r.rating) AS rated_volume "
                "FROM reviews r JOIN LATERAL ("
                "SELECT id FROM review_analysis WHERE review_id = r.id "
                "ORDER BY created_at DESC, id DESC LIMIT 1"
                ") analysis ON true JOIN review_aspects ra ON ra.analysis_id = analysis.id "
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
                    "INSERT INTO branch_metrics "
                    "(branch_id, period_start, metric, aspect, value, volume) "
                    "VALUES (:branch_id, :period_start, 'negative_ratio', "
                    ":aspect, :value, :volume) "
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
            if aspect["rated_volume"]:
                connection.execute(
                    text(
                        "INSERT INTO branch_metrics "
                        "(branch_id, period_start, metric, aspect, value, volume) "
                        "VALUES (:branch_id, :period_start, 'avg_rating', "
                        ":aspect, :value, :volume) "
                        "ON CONFLICT (branch_id, period_start, metric, aspect) "
                        "DO UPDATE SET value = EXCLUDED.value, volume = EXCLUDED.volume"
                    ),
                    {
                        "branch_id": branch_id,
                        "period_start": _utc_day(week),
                        "aspect": aspect["aspect"],
                        "value": aspect["avg_rating"],
                        "volume": aspect["rated_volume"],
                    },
                )
                persisted += 1
        week += timedelta(days=7)
    return persisted


def detect_and_persist_rating_anomaly(
    connection,
    branch_id: int,
    period_end: date,
    z_threshold: float = -2.0,
    *,
    min_weekly_reviews: int = 5,
    min_baseline_weeks: int = 3,
    min_rating_drop: float = 0.3,
) -> int:
    if z_threshold >= 0 or min_weekly_reviews < 1 or not 2 <= min_baseline_weeks <= 10:
        raise ValueError("Invalid rating anomaly thresholds")
    if min_rating_drop <= 0:
        raise ValueError("min_rating_drop must be positive")
    latest_period = period_end - timedelta(days=period_end.weekday())
    window_start = latest_period - timedelta(weeks=10)
    connection.execute(
        text("SELECT pg_advisory_xact_lock(:branch_id, :period_key)"),
        {"branch_id": branch_id, "period_key": latest_period.toordinal()},
    )
    rows = connection.execute(
        text(
            "SELECT DISTINCT ON (period_start) period_start, value, volume FROM branch_metrics "
            "WHERE branch_id = :branch_id AND metric = 'avg_rating' AND aspect IS NULL "
            "AND period_start >= :window_start AND period_start <= :period_start "
            "ORDER BY period_start, id DESC"
        ),
        {
            "branch_id": branch_id,
            "window_start": _utc_day(window_start),
            "period_start": _utc_day(latest_period),
        },
    ).mappings()

    values = [
        (row["period_start"].astimezone(UTC).date(), float(row["value"]))
        for row in rows
        if row["volume"] >= min_weekly_reviews
    ]
    if not values or values[-1][0] != latest_period:
        return 0
    current = values[-1][1]
    baseline_values = values[:-1]
    if len(baseline_values) < min_baseline_weeks:
        return 0
    baseline = [value for _, value in baseline_values]
    baseline_value = sum(baseline) / len(baseline)
    spread = pstdev(baseline)
    z_score = (current - baseline_value) / max(spread, 0.1)
    if baseline_value - current < min_rating_drop or z_score > z_threshold:
        return 0

    result = connection.execute(
        text(
            "INSERT INTO anomalies (branch_id, metric, aspect, period_start, window_start, "
            "current_value, baseline_value, z_score, status) "
            "SELECT :branch_id, 'avg_rating', NULL, :period_start, :window_start, "
            ":current, :baseline, :z_score, 'open' "
            "WHERE NOT EXISTS (SELECT 1 FROM anomalies WHERE branch_id = :branch_id "
            "AND metric = 'avg_rating' AND period_start = :period_start) "
            "RETURNING id"
        ),
        {
            "branch_id": branch_id,
            "period_start": _utc_day(latest_period),
            "window_start": _utc_day(baseline_values[0][0]),
            "current": current,
            "baseline": baseline_value,
            "z_score": z_score,
        },
    ).scalar_one_or_none()
    return 1 if result is not None else 0
