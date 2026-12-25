"""Analyze a deterministic, incident-focused sample for the Sada demo."""

import argparse
from dataclasses import dataclass
from datetime import UTC, date, datetime, time

from sqlalchemy import Connection, text

from analysis.absa import AnalyzerVersion, Review, analyze_batch
from analysis.factory import create_analyzer
from analysis.store import save_results
from core.clients import get_engine
from core.settings import settings

BATCH_SIZE = 20


@dataclass(frozen=True)
class DemoCohort:
    label: str
    brand: str
    branch: str
    aspect: str | None
    start: date
    end: date
    size: int


COHORTS = (
    DemoCohort(
        "Maadi delivery baseline",
        "Burger El-Hara",
        "Maadi",
        "delivery",
        date(2026, 9, 14),
        date(2026, 10, 12),
        20,
    ),
    DemoCohort(
        "Maadi delivery incident",
        "Burger El-Hara",
        "Maadi",
        "delivery",
        date(2026, 10, 12),
        date(2026, 11, 9),
        20,
    ),
    DemoCohort(
        "Olaya taste baseline",
        "Burger El-Hara",
        "Olaya",
        "taste",
        date(2026, 6, 15),
        date(2026, 8, 3),
        20,
    ),
    DemoCohort(
        "Olaya taste late period",
        "Burger El-Hara",
        "Olaya",
        "taste",
        date(2026, 10, 12),
        date(2026, 11, 30),
        20,
    ),
    DemoCohort(
        "Zamalek control",
        "Burger El-Hara",
        "Zamalek",
        None,
        date(2026, 6, 15),
        date(2026, 11, 30),
        10,
    ),
    DemoCohort(
        "Smash Alley taste control",
        "Smash Alley",
        "Olaya",
        "taste",
        date(2026, 6, 15),
        date(2026, 11, 30),
        10,
    ),
)

BATCH_COHORTS = (
    (COHORTS[0],),
    (COHORTS[1],),
    (COHORTS[2],),
    (COHORTS[3],),
    (COHORTS[4], COHORTS[5]),
)


def cohort_candidates(
    connection: Connection, cohort: DemoCohort, provenance: AnalyzerVersion
) -> list[Review]:
    rows = connection.execute(
        text(
            "SELECT r.id, r.text FROM reviews r "
            "JOIN branches b ON b.id = r.branch_id "
            "JOIN brands brand ON brand.id = b.brand_id "
            "WHERE r.is_synthetic AND brand.name = :brand AND brand.is_competitor = :competitor "
            "AND b.name = :branch AND r.created_at >= :start AND r.created_at < :end "
            "AND (CAST(:aspect AS text) IS NULL OR EXISTS ("
            "SELECT 1 FROM jsonb_array_elements("
            "COALESCE(r.raw_payload->'seed_labels'->'aspects', '[]'::jsonb)) seeded "
            "WHERE seeded->>'aspect' = CAST(:aspect AS text))) "
            "AND NOT EXISTS (SELECT 1 FROM review_analysis analysis "
            "WHERE analysis.review_id = r.id AND analysis.analyzer = :analyzer "
            "AND analysis.model = :model AND analysis.version = :version) "
            "ORDER BY r.created_at, r.id"
        ),
        {
            "brand": cohort.brand,
            "competitor": cohort.brand == "Smash Alley",
            "branch": cohort.branch,
            "start": datetime.combine(cohort.start, time.min, UTC),
            "end": datetime.combine(cohort.end, time.min, UTC),
            "aspect": cohort.aspect,
            "analyzer": provenance.analyzer,
            "model": provenance.model,
            "version": provenance.version,
        },
    )
    return [Review(id=row.id, text=row.text) for row in rows]


def evenly_spaced(reviews: list[Review], count: int) -> list[Review]:
    if count < 1:
        raise ValueError("Sample size must be positive")
    if len(reviews) < count:
        raise ValueError(f"Need {count} eligible reviews, found {len(reviews)}")
    if len(reviews) == count:
        return reviews.copy()
    return [reviews[((2 * index + 1) * len(reviews)) // (2 * count)] for index in range(count)]


def build_batches(candidates: dict[str, list[Review]]) -> list[tuple[str, list[Review]]]:
    selected = {
        cohort.label: evenly_spaced(candidates[cohort.label], cohort.size) for cohort in COHORTS
    }
    batches = [
        (
            " + ".join(cohort.label for cohort in group),
            [review for cohort in group for review in selected[cohort.label]],
        )
        for group in BATCH_COHORTS
    ]
    if any(len(reviews) != BATCH_SIZE for _, reviews in batches):
        raise ValueError("Demo cohorts must fill exactly five batches of 20 reviews")
    review_ids = [review.id for _, reviews in batches for review in reviews]
    if len(review_ids) != len(set(review_ids)):
        raise ValueError("Demo cohorts selected duplicate review IDs")
    return batches


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plan", action="store_true", help="show the deterministic sample without calling the LLM"
    )
    args = parser.parse_args()

    analyzer = create_analyzer(settings)
    if analyzer.max_batch_size < BATCH_SIZE:
        parser.error(
            f"Configured analyzer supports only {analyzer.max_batch_size} reviews per call"
        )

    with get_engine().connect() as connection:
        candidates = {
            cohort.label: cohort_candidates(connection, cohort, analyzer.provenance)
            for cohort in COHORTS
        }
    try:
        batches = build_batches(candidates)
    except ValueError as error:
        parser.error(str(error))

    total = len(batches) * BATCH_SIZE
    print(f"Prepared {len(batches)} batches of {BATCH_SIZE} reviews ({total} total)")
    for index, (label, reviews) in enumerate(batches, start=1):
        print(f"  {index}. {label}: {len(reviews)} reviews")
    if args.plan:
        print("Plan only; no provider calls were made")
        return

    engine = get_engine()
    for index, (label, reviews) in enumerate(batches, start=1):
        results = analyze_batch(analyzer, reviews)
        with engine.begin() as connection:
            saved = save_results(connection, reviews, results, analyzer.provenance)
        print(f"Batch {index}/5 ({label}): analyzed {len(reviews)}, saved {saved} new results")


if __name__ == "__main__":
    main()
