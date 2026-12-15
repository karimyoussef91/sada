import logging
from collections.abc import Mapping

import httpx

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"
MAX_REVIEW_PAGES = 5
REVIEWS_PER_PAGE = 60
log = logging.getLogger(__name__)


class GoogleMapsProviderError(ValueError):
    pass


def search_google_maps_place(
    business_name: str,
    branch_name: str,
    city: str,
    api_key: str,
    *,
    language: str = "ar",
    client: httpx.Client | None = None,
) -> dict:
    query_parts = []
    seen_parts = set()
    for part in (business_name, branch_name, city):
        normalized = part.strip()
        key = normalized.casefold()
        if normalized and key not in seen_parts:
            query_parts.append(normalized)
            seen_parts.add(key)
    query = " ".join(query_parts)
    if not query:
        raise ValueError("Business name, branch name, and city are required")
    log.info("SerpApi Google Maps place search query=%r language=%s", query, language)

    owns_client = client is None
    session = client or httpx.Client(timeout=20)
    try:
        try:
            response = session.get(
                SERPAPI_ENDPOINT,
                params={
                    "engine": "google_maps",
                    "type": "search",
                    "q": query,
                    "api_key": api_key,
                    "hl": language,
                },
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GoogleMapsProviderError("Google Maps place search failed") from exc
        if not isinstance(payload, Mapping) or payload.get("error"):
            raise GoogleMapsProviderError("Google Maps place search failed")

        results = payload.get("local_results", [])
        candidates = [
            {
                "title": result.get("title"),
                "address": result.get("address"),
                "has_place_id": bool(result.get("place_id")),
            }
            for result in results[:5]
            if isinstance(result, Mapping)
        ]
        log.info(
            "SerpApi Google Maps place search results count=%d candidates=%s",
            len(results),
            candidates,
        )
        for result in results:
            if not isinstance(result, Mapping) or not result.get("place_id"):
                continue
            return {
                "place_id": result["place_id"],
                "title": result.get("title"),
                "address": result.get("address"),
            }
        raise GoogleMapsProviderError("No Google Maps business matched the branch details")
    finally:
        if owns_client:
            session.close()


def fetch_google_maps_reviews(
    place_id: str,
    api_key: str,
    *,
    max_pages: int = 1,
    language: str = "ar",
    client: httpx.Client | None = None,
) -> tuple[dict, list[tuple[int, dict]]]:
    if not place_id or not place_id.strip() or len(place_id) > 200:
        raise ValueError("A Google Place ID is required")
    if not 1 <= max_pages <= MAX_REVIEW_PAGES:
        raise ValueError(f"max_pages must be between 1 and {MAX_REVIEW_PAGES}")
    if not language or len(language) > 10:
        raise ValueError("Invalid review language")

    owns_client = client is None
    session = client or httpx.Client(timeout=20)
    params = {
        "engine": "google_maps_reviews",
        "place_id": place_id.strip(),
        "api_key": api_key,
        "hl": language,
        "num": REVIEWS_PER_PAGE,
        "sort_by": "newestFirst",
    }
    rows = []
    place_info = {}
    try:
        for _ in range(max_pages):
            try:
                response = session.get(SERPAPI_ENDPOINT, params=params)
                response.raise_for_status()
                payload = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise GoogleMapsProviderError("Google Maps review provider request failed") from exc
            if not isinstance(payload, Mapping) or payload.get("error"):
                raise GoogleMapsProviderError("Google Maps review provider returned an error")

            place_info = payload.get("place_info") or place_info
            for review in payload.get("reviews", []):
                if not isinstance(review, Mapping):
                    continue
                extracted = review.get("extracted_snippet") or {}
                review_text = review.get("snippet") or extracted.get("original")
                external_id = review.get("review_id") or review.get("link")
                rows.append(
                    (
                        len(rows) + 1,
                        {
                            "text": review_text,
                            "created_at": review.get("iso_date"),
                            "rating": review.get("rating"),
                            "external_id": external_id,
                        },
                    )
                )

            pagination = payload.get("serpapi_pagination") or {}
            next_page_token = pagination.get("next_page_token")
            if not next_page_token:
                break
            params["next_page_token"] = next_page_token
    finally:
        if owns_client:
            session.close()

    return dict(place_info), rows
