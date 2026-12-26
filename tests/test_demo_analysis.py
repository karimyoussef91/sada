import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

import analysis.demo_analysis as demo_analysis
from analysis.absa import Review
from analysis.demo_analysis import (
    BATCH_COHORTS,
    BATCH_SIZE,
    COHORTS,
    build_batches,
    evenly_spaced,
    resume_cohort,
)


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


def test_resume_cohort_reuses_saved_reviews_and_fills_missing_slots():
    saved = candidate_reviews(12)
    pending = candidate_reviews(30, 101)
    selected = resume_cohort(COHORTS[0], saved, pending)

    assert selected[:12] == saved
    assert len(selected) == 20
    assert len({review.id for review in selected}) == 20
    assert selected == resume_cohort(COHORTS[0], saved, pending)


def test_resume_cohort_rejects_insufficient_pending_reviews():
    with pytest.raises(ValueError, match="Need 8 eligible reviews, found 7"):
        resume_cohort(COHORTS[0], candidate_reviews(12), candidate_reviews(7, 101))


def test_resume_main_skips_saved_batch_and_analyzes_remaining(monkeypatch, capsys):
    candidates = {
        cohort.label: candidate_reviews(40, index * 1000 + 1)
        for index, cohort in enumerate(COHORTS)
    }
    saved_ids = {review.id for review in candidates[COHORTS[0].label][:20]}
    reviews_by_id = {review.id: review for group in candidates.values() for review in group}
    calls = []

    class Engine:
        def connect(self):
            return nullcontext(self)

        def begin(self):
            return nullcontext(self)

    def candidates_for_cohort(connection, cohort, provenance, already_analyzed=False):
        return [
            review
            for review in candidates[cohort.label]
            if (review.id in saved_ids) == already_analyzed
        ]

    def find_pending(connection, ids, provenance):
        return [reviews_by_id[review_id] for review_id in ids if review_id not in saved_ids]

    def analyze(analyzer, reviews):
        calls.append([review.id for review in reviews])
        return []

    def save(connection, reviews, results, provenance):
        saved_ids.update(review.id for review in reviews)
        return len(reviews)

    monkeypatch.setattr(sys, "argv", ["demo_analysis", "--resume"])
    monkeypatch.setattr(demo_analysis, "get_engine", Engine)
    monkeypatch.setattr(
        demo_analysis,
        "create_analyzer",
        lambda settings: SimpleNamespace(max_batch_size=20, provenance=None),
    )
    monkeypatch.setattr(demo_analysis, "cohort_candidates", candidates_for_cohort)
    monkeypatch.setattr(demo_analysis, "pending_reviews", find_pending)
    monkeypatch.setattr(demo_analysis, "analyze_batch", analyze)
    monkeypatch.setattr(demo_analysis, "save_results", save)

    demo_analysis.main()

    assert [len(call) for call in calls] == [20, 20, 20, 20]
    assert len(saved_ids) == 100
    assert (
        "Batch 1/5 (Maadi delivery baseline): already analyzed; skipped" in capsys.readouterr().out
    )
