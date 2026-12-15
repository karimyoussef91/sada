import httpx
import pytest

from connectors.google_maps import (
    MAX_REVIEW_PAGES,
    GoogleMapsProviderError,
    fetch_google_maps_reviews,
)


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
