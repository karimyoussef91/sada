import logging

import httpx
import pytest

from api import main as api_main
from connectors.google_maps import (
    MAX_REVIEW_PAGES,
    GoogleMapsProviderError,
    fetch_google_maps_reviews,
    search_google_maps_place,
)


def test_http_client_logging_suppresses_request_urls(caplog):
    caplog.set_level(logging.INFO)
    assert api_main.app.title == "Sada API"
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING

    def handler(request):
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        client.get("https://example.test/search", params={"api_key": "dummy-secret"})

    assert "dummy-secret" not in caplog.text


def test_search_google_maps_place_uses_business_name_and_city_location():
    def handler(request):
        assert request.url.params["engine"] == "google_maps"
        assert request.url.params["q"] == "Cafe"
        assert request.url.params["location"] == "Cairo"
        assert request.url.params["z"] == "14"
        return httpx.Response(
            200,
            json={
                "local_results": [
                    {
                        "place_id": "ChIJexample123",
                        "title": "Cafe Downtown",
                        "address": "Downtown, Cairo",
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = search_google_maps_place("Cafe", "Cairo", "test-key", client=client)

    assert result == {
        "place_id": "ChIJexample123",
        "title": "Cafe Downtown",
        "address": "Downtown, Cairo",
    }


def test_search_google_maps_place_does_not_send_branch_name():
    def handler(request):
        assert request.url.params["q"] == "Jettz Burger"
        assert request.url.params["location"] == "Alexandria"
        assert request.url.params["z"] == "14"
        return httpx.Response(200, json={"local_results": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GoogleMapsProviderError, match="No Google Maps business matched"):
            search_google_maps_place("Jettz Burger", "Alexandria", "test-key", client=client)


def test_search_google_maps_place_sanitizes_no_match_error():
    def handler(request):
        return httpx.Response(200, json={"local_results": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GoogleMapsProviderError, match="No Google Maps business matched"):
            search_google_maps_place("Cafe", "Cairo", "test-key", client=client)


def test_search_google_maps_place_logs_safe_provider_diagnostics(caplog):
    caplog.set_level(logging.WARNING, logger="connectors.google_maps")

    def handler(request):
        return httpx.Response(
            200,
            json={
                "local_results": [
                    {
                        "title": "Cafe Downtown",
                        "address": "Alexandria, Egypt",
                        "reviews": [{"snippet": "Private customer review"}],
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GoogleMapsProviderError, match="No Google Maps business matched"):
            search_google_maps_place("Cafe", "Alexandria", "private-api-key", client=client)

    assert "query='Cafe' location='Alexandria'" in caplog.text
    assert "Alexandria, Egypt" in caplog.text
    assert "Private customer review" not in caplog.text
    assert "private-api-key" not in caplog.text


def test_fetch_google_maps_reviews_logs_safe_provider_failure(caplog):
    caplog.set_level(logging.WARNING, logger="connectors.google_maps")

    def handler(request):
        return httpx.Response(403, json={"error": "private provider response"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GoogleMapsProviderError, match="request failed"):
            fetch_google_maps_reviews("ChIJexample123", "private-api-key", client=client)

    assert "place_id=ChIJexample123" in caplog.text
    assert "page=1" in caplog.text
    assert "status=403" in caplog.text
    assert "private provider response" not in caplog.text
    assert "private-api-key" not in caplog.text


def test_fetch_google_maps_reviews_paginates_and_omits_reviewer_names():
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.params.get("next_page_token") == "next-page":
            return httpx.Response(
                200,
                json={
                    "place_info": {"title": "Cafe"},
                    "reviews": [
                        {
                            "review_id": "review-2",
                            "iso_date": "2026-01-02T00:00:00Z",
                            "rating": 4,
                            "snippet": "Good coffee",
                            "user": {"name": "Private Reviewer"},
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "place_info": {"title": "Cafe"},
                "reviews": [
                    {
                        "review_id": "review-1",
                        "iso_date": "2026-01-01T00:00:00Z",
                        "rating": 5,
                        "snippet": "Great food",
                        "user": {"name": "Private Reviewer"},
                    }
                ],
                "serpapi_pagination": {"next_page_token": "next-page"},
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        place_info, rows = fetch_google_maps_reviews(
            "ChIJexample123",
            "test-key",
            max_pages=2,
            language="ar",
            client=client,
        )

    assert place_info == {"title": "Cafe"}
    assert [row[1]["external_id"] for row in rows] == ["review-1", "review-2"]
    assert rows[0][1] == {
        "text": "Great food",
        "created_at": "2026-01-01T00:00:00Z",
        "rating": 5,
        "external_id": "review-1",
    }
    assert "Private Reviewer" not in repr(rows)
    assert len(requests) == 2
    assert requests[0].url.params["engine"] == "google_maps_reviews"
    assert requests[0].url.params["place_id"] == "ChIJexample123"
    assert requests[0].url.params["hl"] == "ar"
    assert requests[0].url.params["num"] == "60"
    assert requests[0].url.params["sort_by"] == "newestFirst"
    assert requests[1].url.params["next_page_token"] == "next-page"


def test_fetch_google_maps_reviews_rejects_excessive_page_count():
    with pytest.raises(ValueError, match=f"between 1 and {MAX_REVIEW_PAGES}"):
        fetch_google_maps_reviews("ChIJexample123", "test-key", max_pages=MAX_REVIEW_PAGES + 1)


def test_fetch_google_maps_reviews_sanitizes_provider_failures():
    def handler(request):
        return httpx.Response(403, json={"error": "private provider details"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GoogleMapsProviderError, match="request failed") as error:
            fetch_google_maps_reviews("ChIJexample123", "test-key", client=client)

    assert "private provider details" not in str(error.value)
    assert "test-key" not in str(error.value)
