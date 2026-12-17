import argparse
import logging
import time
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text

from core.clients import get_engine
from core.settings import settings
from detection.metrics import compute_and_persist_branch_metrics, detect_and_persist_rating_anomaly

log = logging.getLogger("metrics-worker")


def last_completed_week(today: date) -> date:
    return today - timedelta(days=today.weekday() + 1)


def process_branch(connection, branch_id: int, through: date) -> tuple[int, int]:
    if through.weekday() != 6:
        raise ValueError("through must be a Sunday")
    start = through - timedelta(weeks=11) + timedelta(days=1)
    metrics = compute_and_persist_branch_metrics(connection, branch_id, start, through)
    anomalies = detect_and_persist_rating_anomaly(
        connection,
        branch_id,
        through,
        z_threshold=settings.metrics_z_threshold,
        min_weekly_reviews=settings.metrics_min_weekly_reviews,
        min_baseline_weeks=settings.metrics_min_baseline_weeks,
        min_rating_drop=settings.metrics_min_rating_drop,
    )
    return metrics, anomalies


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
    parser.add_argument("--through", type=date.fromisoformat, help="Completed Sunday (with --once)")
    args = parser.parse_args()
    if args.through and not args.once:
        parser.error("--through requires --once")
    today = datetime.now(UTC).date()
    if args.through and (args.through.weekday() != 6 or args.through > last_completed_week(today)):
        parser.error("--through must be a completed Sunday in UTC")
    if settings.metrics_interval_seconds < 1:
        parser.error("METRICS_INTERVAL_SECONDS must be positive")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    engine = get_engine()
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
