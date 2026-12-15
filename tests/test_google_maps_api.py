import uuid
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import api.main
from connectors.google_maps import GoogleMapsProviderError
from core.clients import get_engine


@pytest.fixture
def google_maps_api(monkeypatch):
    with get_engine().connect() as connection:
        transaction = connection.begin()
        token = uuid.uuid4().hex
        brand_id = connection.execute(
            text("INSERT INTO brands (name) VALUES (:name) RETURNING id"),
            {"name": f"google-maps-test-{token}"},
        ).scalar_one()
        branch_id = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand, 'test', 'Cairo') RETURNING id"
            ),
            {"brand": brand_id},
        ).scalar_one()

        class TestEngine:
            @contextmanager
            def connect(self):
                yield connection

            @contextmanager
            def begin(self):
                yield connection

        monkeypatch.setattr(api.main, "get_engine", lambda: TestEngine())
        monkeypatch.setattr(api.main.settings, "serpapi_api_key", "test-key")
        yield TestClient(api.main.app), connection, branch_id
        transaction.rollback()


def test_branch_list_and_google_maps_collection_enqueue_new_reviews(google_maps_api, monkeypatch):
    client, connection, branch_id = google_maps_api
    requested_place_ids = []
    searched_branches = []

    def search_place(business_name, branch_name, city, *args, **kwargs):
        searched_branches.append((business_name, branch_name, city))
        return {
            "place_id": "ChIJexample123",
            "title": "Cafe",
            "address": "Downtown, Cairo",
        }

    def provider(place_id, *args, **kwargs):
        requested_place_ids.append(place_id)
        return (
            {"title": "Cafe"},
            [
                (
                    1,
                    {
                        "text": "Great food",
                        "created_at": "2026-01-01T00:00:00Z",
                        "rating": 5,
                        "external_id": "serp-review-1",
                    },
                )
            ],
        )

    monkeypatch.setattr(api.main, "search_google_maps_place", search_place)
    monkeypatch.setattr(api.main, "fetch_google_maps_reviews", provider)

    branches = client.get("/branches")
    assert branches.status_code == 200
    branch = next(item for item in branches.json()["items"] if item["id"] == branch_id)
    assert branch["name"] == "test"
    assert branch["google_place_id"] is None

    before_outbox = connection.execute(text("SELECT count(*) FROM analysis_outbox")).scalar_one()
    payload = {"max_pages": 2, "language": "ar"}
    first = client.post(f"/branches/{branch_id}/google-maps/reviews/collect", json=payload)
    assert first.status_code == 200
    assert first.json()["place_id"] == "ChIJexample123"
    assert first.json()["place_resolution"] == "searched"
    assert first.json()["place_address"] == "Downtown, Cairo"
    assert requested_place_ids == ["ChIJexample123"]
    assert len(searched_branches) == 1
    assert searched_branches[0][0].startswith("google-maps-test-")
    assert searched_branches[0][1:] == ("test", "Cairo")
    assert first.json()["place_name"] == "Cafe"
    assert first.json()["provider_reviews"] == 1
    assert (first.json()["inserted"], first.json()["queued"]) == (1, 1)

    second = client.post(f"/branches/{branch_id}/google-maps/reviews/collect", json=payload)
    assert second.status_code == 200
    assert second.json()["place_resolution"] == "saved_or_explicit"
    assert (second.json()["duplicates"], second.json()["queued"]) == (1, 0)
    assert len(searched_branches) == 1
    assert requested_place_ids == ["ChIJexample123", "ChIJexample123"]
    assert connection.execute(text("SELECT count(*) FROM analysis_outbox")).scalar_one() == (
        before_outbox + 1
    )
    stored = connection.execute(
        text(
            "SELECT text, raw_payload, author_hash FROM reviews "
            "WHERE branch_id = :branch AND source_id = "
            "(SELECT id FROM sources WHERE kind = 'google_maps')"
        ),
        {"branch": branch_id},
    ).one()
    assert stored.text == "Great food"
    assert stored.raw_payload == {}
    assert stored.author_hash is None


def test_google_maps_collection_reports_when_search_finds_no_place(google_maps_api, monkeypatch):
    client, _, branch_id = google_maps_api
    reviews_called = False

    def no_match(*args, **kwargs):
        raise GoogleMapsProviderError("No Google Maps business matched the branch details")

    def fail_review_fetch(*args, **kwargs):
        nonlocal reviews_called
        reviews_called = True
        raise AssertionError("reviews must not be fetched when place search finds no match")

    monkeypatch.setattr(api.main, "search_google_maps_place", no_match)
    monkeypatch.setattr(api.main, "fetch_google_maps_reviews", fail_review_fetch)
    response = client.post(
        f"/branches/{branch_id}/google-maps/reviews/collect", json={"max_pages": 1}
    )
    assert response.status_code == 502
    assert response.json()["detail"] == "No Google Maps business matched the branch details"
    assert not reviews_called


def test_google_maps_collection_requires_key_and_valid_branch(monkeypatch):
    client = TestClient(api.main.app)
    monkeypatch.setattr(api.main.settings, "serpapi_api_key", "")
    response = client.post(
        "/branches/1/google-maps/reviews/collect", json={"place_id": "ChIJexample123"}
    )
    assert response.status_code == 503


def test_google_maps_collection_maps_provider_failure_to_502(google_maps_api, monkeypatch):
    client, _, branch_id = google_maps_api

    def fail_provider(*args, **kwargs):
        raise GoogleMapsProviderError("Google Maps review provider request failed")

    monkeypatch.setattr(api.main, "fetch_google_maps_reviews", fail_provider)
    response = client.post(
        f"/branches/{branch_id}/google-maps/reviews/collect",
        json={"place_id": "ChIJexample123"},
    )
    assert response.status_code == 502
    assert response.json()["detail"] == "Google Maps review provider request failed"


def test_google_maps_collection_returns_404_for_missing_branch(google_maps_api, monkeypatch):
    client, _, _ = google_maps_api
    provider_called = False

    def fail_if_called(*args, **kwargs):
        nonlocal provider_called
        provider_called = True
        raise AssertionError("provider must not be called for a missing branch")

    monkeypatch.setattr(api.main, "fetch_google_maps_reviews", fail_if_called)
    response = client.post(
        "/branches/999999999/google-maps/reviews/collect",
        json={"place_id": "ChIJexample123"},
    )
    assert response.status_code == 404
    assert not provider_called
