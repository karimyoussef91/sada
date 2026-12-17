from dataclasses import dataclass
from datetime import date, timedelta
from statistics import pstdev


@dataclass(frozen=True)
class Anomaly:
    period_start: date
    current_value: float
    baseline_value: float
    z_score: float


def detect_last_window_drop(
    values: list[float],
    dates: list[date],
    *,
    recent_days: int = 14,
    baseline_days: int = 60,
) -> Anomaly | None:
    if len(values) != len(dates) or len(values) < 3:
        return None

    indexed = sorted(zip(dates, values, strict=True), key=lambda item: item[0])
    latest_date = indexed[-1][0]
    recent_start = latest_date - timedelta(days=recent_days - 1)
    baseline_start = latest_date - timedelta(days=baseline_days - 1)

    recent = [value for period, value in indexed if period >= recent_start]
    baseline = [value for period, value in indexed if baseline_start <= period < recent_start]
    if not recent or not baseline:
        return None

    current = sum(recent) / len(recent)
    baseline_value = sum(baseline) / len(baseline)
    spread = pstdev(baseline)
    if spread == 0:
        z_score = 0.0 if current == baseline_value else (current - baseline_value) / 0.001
    else:
        z_score = (current - baseline_value) / spread

    if z_score >= -1.0:
        return None
    return Anomaly(
        period_start=latest_date,
        current_value=current,
        baseline_value=baseline_value,
        z_score=z_score,
    )
