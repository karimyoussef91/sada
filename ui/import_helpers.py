import json

import httpx


def get_branches(api_url: str) -> list[dict]:
    response = httpx.get(f"{api_url.rstrip('/')}/branches", timeout=10)
    response.raise_for_status()
    return response.json()["items"]


def get_brands(api_url: str) -> list[dict]:
    response = httpx.get(f"{api_url.rstrip('/')}/brands", timeout=10)
    response.raise_for_status()
    return response.json()["items"]


def create_brand(api_url: str, *, name: str, is_competitor: bool = False) -> dict:
    response = httpx.post(
        f"{api_url.rstrip('/')}/brands",
        json={"name": name, "is_competitor": is_competitor},
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def create_branch(
    api_url: str,
    *,
    brand_id: int,
    name: str,
    city: str,
    lat: float | None = None,
    lng: float | None = None,
    google_place_id: str | None = None,
) -> dict:
    payload = {
        "brand_id": brand_id,
        "name": name,
        "city": city,
        "lat": lat,
        "lng": lng,
    }
    if google_place_id:
        payload["google_place_id"] = google_place_id
    response = httpx.post(
        f"{api_url.rstrip('/')}/branches",
        json=payload,
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def set_google_maps_place_id(api_url: str, *, branch_id: int, place_id: str) -> dict:
    response = httpx.put(
        f"{api_url.rstrip('/')}/branches/{branch_id}/google-maps/place-id",
        json={"place_id": place_id},
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def upload_review_file(
    api_url: str,
    *,
    filename: str,
    content: bytes,
    branch_id: int,
    source: str,
    column_mapping: dict[str, str],
    sheet: str | None = None,
) -> dict:
    data = {
        "branch_id": str(branch_id),
        "source": source,
        "column_mapping": json.dumps(column_mapping, ensure_ascii=False),
    }
    if sheet:
        data["sheet"] = sheet

    response = httpx.post(
        f"{api_url.rstrip('/')}/imports/reviews",
        data=data,
        files={"file": (filename, content)},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def collect_google_maps_reviews(
    api_url: str,
    *,
    branch_id: int,
    max_pages: int,
    language: str = "ar",
) -> dict:
    response = httpx.post(
        f"{api_url.rstrip('/')}/branches/{branch_id}/google-maps/reviews/collect",
        json={"max_pages": max_pages, "language": language},
        timeout=120,
    )
    response.raise_for_status()
    return response.json()
