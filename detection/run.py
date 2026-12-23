import argparse
import logging
import time
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text

from core.clients import get_engine
from core.settings import settings
from detection.metrics import (
    _utc_day,
    compute_and_persist_branch_metrics,
    detect_and_persist_rating_anomaly,
)

log = logging.getLogger("metrics-worker")
DETECTOR_LOOKBACK_WEEKS = 10
ROUTINE_REEVALUATION_WEEKS = 11


def last_completed_week(today: date) -> date:
    return today - timedelta(days=today.weekday() + 1)


def process_branch(connection, branch_id: int, through: date) -> tuple[int, int]:
    if through.weekday() != 6:
        raise ValueError("through must be a Sunday")
    latest_week = through - timedelta(days=through.weekday())
    first_target_week = latest_week - timedelta(weeks=ROUTINE_REEVALUATION_WEEKS - 1)
    start = first_target_week - timedelta(weeks=DETECTOR_LOOKBACK_WEEKS)
    metrics = compute_and_persist_branch_metrics(connection, branch_id, start, through)
    anomalies = 0
    target_week = first_target_week
    while target_week <= latest_week:
        detected = detect_and_persist_rating_anomaly(
            connection,
            branch_id,
            target_week + timedelta(days=6),
            z_threshold=settings.metrics_z_threshold,
            min_weekly_reviews=settings.metrics_min_weekly_reviews,
            min_baseline_weeks=settings.metrics_min_baseline_weeks,
            min_rating_drop=settings.metrics_min_rating_drop,
        )
        anomalies += detected
        if detected:
            anomaly = (
                connection.execute(
                    text(
                        "SELECT id, period_start FROM anomalies WHERE branch_id = :branch_id "
                        "AND period_start = :period_start AND status = 'open' "
                        "AND qualification_state = 'active' "
                        "AND NOT EXISTS ("
                        "SELECT 1 FROM investigations i WHERE i.anomaly_id = anomalies.id"
                        ")"
                    ),
                    {
                        "branch_id": branch_id,
                        "period_start": _utc_day(target_week + timedelta(days=6)),
                    },
                )
                .mappings()
                .one_or_none()
            )
            if anomaly is not None:
                from agent.investigate import run_investigation

                run_investigation(
                    connection,
                    branch_id,
                    target_week,
                    target_week + timedelta(days=6),
                    None,
                    anomaly["id"],
                )
        target_week += timedelta(days=7)
    return metrics, anomalies


def backfill_branch(engine, branch_id: int, from_week: date, through: date) -> tuple[int, int]:
    if from_week.weekday() != 0 or through.weekday() != 6 or from_week > through:
        raise ValueError("Backfill range must start on Monday and end on or after it on Sunday")

    metrics = 0
    metric_week = from_week - timedelta(weeks=DETECTOR_LOOKBACK_WEEKS)
    while metric_week <= through:
        with engine.begin() as connection:
            metrics += compute_and_persist_branch_metrics(
                connection, branch_id, metric_week, metric_week + timedelta(days=6)
            )
        metric_week += timedelta(days=7)

    anomalies = 0
    target_week = from_week
    while target_week <= through - timedelta(days=6):
        with engine.begin() as connection:
            anomalies += detect_and_persist_rating_anomaly(
                connection,
                branch_id,
                target_week + timedelta(days=6),
                z_threshold=settings.metrics_z_threshold,
                min_weekly_reviews=settings.metrics_min_weekly_reviews,
                min_baseline_weeks=settings.metrics_min_baseline_weeks,
                min_rating_drop=settings.metrics_min_rating_drop,
            )
        target_week += timedelta(days=7)
    return metrics, anomalies


def run_backfill(engine, from_week: date, through: date, branch_id: int | None = None) -> int:
    if from_week.weekday() != 0 or through.weekday() != 6 or from_week > through:
        raise ValueError("Backfill range must start on Monday and end on or after it on Sunday")
    with engine.connect() as connection:
        if branch_id is None:
            branch_ids = (
                connection.execute(text("SELECT id FROM branches ORDER BY id")).scalars().all()
            )
        else:
            exists = connection.execute(
                text("SELECT 1 FROM branches WHERE id = :id"), {"id": branch_id}
            ).scalar_one_or_none()
            if exists is None:
                raise ValueError(f"Branch {branch_id} does not exist")
            branch_ids = [branch_id]

    failures = 0
    for selected_branch_id in branch_ids:
        try:
            metrics, anomalies = backfill_branch(engine, selected_branch_id, from_week, through)
            log.info(
                "backfill branch=%s metrics=%s new_alerts=%s",
                selected_branch_id,
                metrics,
                anomalies,
            )
        except Exception:
            failures += 1
            log.exception("Backfill failed for branch=%s", selected_branch_id)
    return failures


def run_cycle(engine, through: date) -> int:
    with engine.connect() as connection:
        branch_ids = connection.execute(text("SELECT id FROM branches ORDER BY id")).scalars().all()
    failures = 0
    for branch_id in branch_ids:
        try:
            with engine.begin() as connection:
                metrics, anomalies = process_branch(connection, branch_id, through)
            log.info("branch=%s metrics=%s new_alerts=%s", branch_id, metrics, anomalies)
        except Exception:
            failures += 1
            log.exception("Metrics processing failed for branch=%s", branch_id)
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute weekly metrics and rating-drop alerts")
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit")
    parser.add_argument("--from-week", type=date.fromisoformat, help="Backfill start Monday")
    parser.add_argument("--through", type=date.fromisoformat, help="Completed Sunday (with --once)")
    parser.add_argument("--branch-id", type=int, help="Limit a backfill to one branch")
    args = parser.parse_args()
    has_backfill_args = (
        args.from_week is not None or args.through is not None or args.branch_id is not None
    )
    if has_backfill_args and not args.once:
        parser.error("backfill arguments require --once")
    if args.from_week is not None and args.through is None:
        parser.error("--from-week requires --through")
    if args.branch_id is not None and args.through is None:
        parser.error("--branch-id requires --through")
    today = datetime.now(UTC).date()
    if args.through and (args.through.weekday() != 6 or args.through > last_completed_week(today)):
        parser.error("--through must be a completed Sunday in UTC")
    from_week = args.from_week
    if args.through is not None and from_week is None:
        from_week = args.through - timedelta(days=6)
    if from_week is not None and from_week.weekday() != 0:
        parser.error("--from-week must be a Monday in UTC")
    if (
        from_week is not None
        and args.through is not None
        and from_week > args.through - timedelta(days=6)
    ):
        parser.error("--from-week must be on or before the week containing --through")
    if settings.metrics_interval_seconds < 1:
        parser.error("METRICS_INTERVAL_SECONDS must be positive")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    engine = get_engine()
    if args.once and args.through is not None:
        try:
            failures = run_backfill(engine, from_week, args.through, args.branch_id)
        except ValueError as exc:
            parser.error(str(exc))
        if failures:
            raise SystemExit(1)
        return
    while True:
        try:
            through = args.through or last_completed_week(datetime.now(UTC).date())
            failures = run_cycle(engine, through)
            if failures:
                log.error("Metrics cycle completed with %s failed branches", failures)
            if args.once:
                if failures:
                    raise SystemExit(1)
                return
        except Exception:
            log.exception("Metrics cycle failed")
            if args.once:
                raise SystemExit(1) from None
        time.sleep(settings.metrics_interval_seconds)


if __name__ == "__main__":
    main()
