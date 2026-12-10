from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

SEED_DIR = Path(__file__).parent.parent / "data" / "seed"


@pytest.fixture(scope="module")
def spec() -> dict:
    return yaml.safe_load((SEED_DIR / "spec.yaml").read_text())


@pytest.fixture(scope="module")
def truth() -> dict:
    return yaml.safe_load((SEED_DIR / "ground_truth.yaml").read_text())


def test_total_reviews_is_about_3000(spec):
    assert sum(b["reviews"] for b in spec["branches"]) == 3000


def test_shares_sum_to_one(spec):
    for shares in [*spec["source_share"].values(), *spec["dialect_share"].values()]:
        assert sum(shares.values()) == pytest.approx(1.0)
    for shares in spec["aspect_share"].values():
        assert sum(shares.values()) == pytest.approx(1.0)


def test_every_city_has_source_and_dialect_shares(spec):
    cities = {b["city"] for b in spec["branches"]}
    assert cities <= spec["source_share"].keys()
    assert cities <= spec["dialect_share"].keys()


def test_incidents_reference_existing_branches(spec, truth):
    branches = {(b["brand"], b["name"]) for b in spec["branches"]}
    for incident in truth["incidents"]:
        assert (incident["brand"], incident["branch"]) in branches


def test_incident_change_dates_match_start_week(spec, truth):
    start = date.fromisoformat(spec["period"]["start"])
    assert start.weekday() == 0, "period must start on a Monday"
    for incident in truth["incidents"]:
        if "start_week" not in incident:
            continue
        expected = start + timedelta(weeks=incident["start_week"] - 1)
        assert incident["expected_finding"]["change_date"] == expected.isoformat()
        assert incident["start_week"] <= spec["period"]["weeks"]


def test_there_is_a_noise_case_with_no_cause(truth):
    noise = [i for i in truth["incidents"] if i["kind"] == "noise"]
    assert len(noise) == 1
    assert noise[0]["expected_finding"]["main_cause"] == "none"
