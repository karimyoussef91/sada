import json
from collections import Counter
from datetime import date, timedelta
from statistics import mean, pstdev

import pytest

from data.seed.generate import DEFAULT_OUTPUT, generate, load_inputs

BRAND = "Burger El-Hara"


@pytest.fixture(scope="module")
def inputs():
    return load_inputs()


@pytest.fixture(scope="module")
def spec(inputs):
    return inputs[0]


@pytest.fixture(scope="module")
def truth(inputs):
    return {i["id"]: i for i in inputs[1]["incidents"]}


@pytest.fixture(scope="module")
def rows():
    return generate()


@pytest.fixture(scope="module")
def week_of(spec):
    start = date.fromisoformat(spec["period"]["start"])
    return lambda row: (date.fromisoformat(row["created_at"][:10]) - start).days // 7 + 1


def select(rows, week_of, branch, lo, hi, brand=BRAND, source=None):
    return [
        r
        for r in rows
        if r["brand"] == brand
        and r["branch"] == branch
        and lo <= week_of(r) <= hi
        and (source is None or r["source"] == source)
    ]


def avg_rating(rows, week_of, branch, lo, hi, brand=BRAND):
    return mean(r["rating"] for r in select(rows, week_of, branch, lo, hi, brand))


def negative_share(rows, aspect):
    hits = sum(
        any(
            a["aspect"] == aspect and a["polarity"] == "negative"
            for a in r["raw_payload"]["seed_labels"]["aspects"]
        )
        for r in rows
    )
    return hits / len(rows)


def test_generation_is_deterministic(rows):
    assert generate() == rows


def test_committed_file_is_current(rows):
    stored = [json.loads(line) for line in DEFAULT_OUTPUT.read_text(encoding="utf-8").splitlines()]
    assert stored == rows, "run `python -m data.seed.generate` and commit data/seed/reviews.jsonl"


def test_review_counts_match_spec(rows, spec):
    counts = Counter((r["brand"], r["branch"]) for r in rows)
    for branch in spec["branches"]:
        assert counts[(branch["brand"], branch["name"])] == branch["reviews"]
    assert len(rows) == 3000


def test_ids_and_hashes_are_unique(rows):
    assert len({r["external_id"] for r in rows}) == len(rows)
    assert len({r["content_hash"] for r in rows}) == len(rows)


def test_rows_are_well_formed_and_inside_the_period(rows, spec):
    start = date.fromisoformat(spec["period"]["start"])
    end = start + timedelta(weeks=spec["period"]["weeks"])
    for row in rows:
        assert row["rating"] in {1, 2, 3, 4, 5}
        assert row["text"].strip()
        assert row["is_synthetic"] is True
        assert start <= date.fromisoformat(row["created_at"][:10]) < end


def test_talabat_reviews_exist_only_for_cairo(rows):
    sources = {(r["city"], r["source"]) for r in rows}
    assert ("Riyadh", "talabat") not in sources
    assert ("Cairo", "talabat") in sources


def test_cairo_source_and_dialect_mix_follow_the_spec(rows, spec):
    cairo = [r for r in rows if r["city"] == "Cairo"]
    google = sum(r["source"] == "google_maps" for r in cairo) / len(cairo)
    assert google == pytest.approx(spec["source_share"]["Cairo"]["google_maps"], abs=0.05)
    dialects = Counter(r["raw_payload"]["seed_labels"]["dialect"] for r in cairo)
    for dialect, share in spec["dialect_share"]["Cairo"].items():
        assert dialects[dialect] / len(cairo) == pytest.approx(share, abs=0.05)


def test_scripts_match_dialect(rows):
    for row in rows:
        dialect = row["raw_payload"]["seed_labels"]["dialect"]
        if dialect == "franco_arabic":
            assert row["lang_detected"] == "ar-Latn"
        if dialect == "msa":
            assert row["lang_detected"] == "ar"


def test_sarcastic_reviews_exist_and_are_negative(rows):
    sarcastic = [r for r in rows if r["raw_payload"]["seed_labels"]["sarcastic"]]
    assert sarcastic
    assert all(r["rating"] <= 3 for r in sarcastic)


def test_maadi_drops_after_week_18_and_the_cause_is_delivery_on_talabat(rows, week_of, truth):
    incident = truth["maadi_delivery"]
    start, last = incident["start_week"], 24
    drop = avg_rating(rows, week_of, "Maadi", 1, start - 1) - avg_rating(
        rows, week_of, "Maadi", start, last
    )
    assert drop >= incident["expected_finding"]["rating_drop_min"]

    def delivery_share(source, lo, hi):
        return negative_share(select(rows, week_of, "Maadi", lo, hi, source=source), "delivery")

    assert delivery_share("talabat", start, last) > delivery_share("google_maps", start, last) + 0.3
    assert delivery_share("talabat", 1, start - 1) < 0.2


def test_other_cairo_branches_are_not_affected_by_the_maadi_incident(rows, week_of):
    for branch in ("Nasr City", "Zamalek"):
        before = avg_rating(rows, week_of, branch, 1, 17)
        change = avg_rating(rows, week_of, branch, 18, 24) - before
        assert abs(change) < 0.3


def test_olaya_declines_gradually_because_of_taste(rows, week_of, truth):
    incident = truth["olaya_taste"]
    start = incident["start_week"]
    drop = avg_rating(rows, week_of, "Olaya", 1, start - 1) - avg_rating(
        rows, week_of, "Olaya", 19, 24
    )
    assert drop >= incident["expected_finding"]["rating_drop_min"]

    def taste_share(lo, hi):
        return negative_share(select(rows, week_of, "Olaya", lo, hi), "taste")

    assert taste_share(1, start - 1) < taste_share(14, 19) < taste_share(20, 24)
    assert taste_share(20, 24) > taste_share(start, 13) + 0.08


def test_olaya_competitor_stays_stable(rows, week_of):
    brand = "Smash Alley"
    competitor_drop = avg_rating(rows, week_of, "Olaya", 1, 7, brand) - avg_rating(
        rows, week_of, "Olaya", 19, 24, brand
    )
    olaya_before = avg_rating(rows, week_of, "Olaya", 1, 7)
    olaya_drop = olaya_before - avg_rating(rows, week_of, "Olaya", 19, 24)
    assert competitor_drop < 0.3
    assert competitor_drop < olaya_drop - 0.2


def test_zamalek_is_noisy_without_a_trend(rows, week_of):
    first = avg_rating(rows, week_of, "Zamalek", 1, 12)
    second = avg_rating(rows, week_of, "Zamalek", 13, 24)
    assert abs(first - second) < 0.2
    weekly = [avg_rating(rows, week_of, "Zamalek", w, w) for w in range(1, 25)]
    assert 0.15 < pstdev(weekly) < 0.5
