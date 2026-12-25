import pytest

from analysis.absa import Review
from analysis.demo_analysis import BATCH_COHORTS, BATCH_SIZE, COHORTS, build_batches, evenly_spaced


def candidate_reviews(count: int, start_id: int = 1) -> list[Review]:
    return [
        Review(id=start_id + index, text=f"review {start_id + index}") for index in range(count)
    ]


def test_demo_sample_is_five_full_batches_with_paired_cohorts():
    candidates = {
        cohort.label: candidate_reviews(40, index * 1000 + 1)
        for index, cohort in enumerate(COHORTS)
    }

    batches = build_batches(candidates)

    assert len(batches) == 5
    assert [len(reviews) for _, reviews in batches] == [BATCH_SIZE] * 5
    assert [len(group) for group in BATCH_COHORTS] == [1, 1, 1, 1, 2]
    assert sum(cohort.size for cohort in COHORTS) == 100


def test_evenly_spaced_selection_is_deterministic_and_spans_candidates():
    reviews = candidate_reviews(100)

    selected = evenly_spaced(reviews, 10)

    assert selected == evenly_spaced(reviews, 10)
    assert len({review.id for review in selected}) == 10
    assert selected[0].id < reviews[10].id
    assert selected[-1].id > reviews[-10].id


def test_evenly_spaced_selection_rejects_underfilled_cohort():
    with pytest.raises(ValueError, match="Need 20 eligible reviews, found 19"):
        evenly_spaced(candidate_reviews(19), 20)
