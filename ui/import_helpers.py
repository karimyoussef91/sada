import json

import httpx


def get_branches(api_url: str) -> list[dict]:
    response = httpx.get(f"{api_url.rstrip('/')}/branches", timeout=10)
    response.raise_for_status()
    return response.json()["items"]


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
    place_id: str,
    max_pages: int,
    language: str = "ar",
) -> dict:
    response = httpx.post(
        f"{api_url.rstrip('/')}/branches/{branch_id}/google-maps/reviews/collect",
        json={"place_id": place_id, "max_pages": max_pages, "language": language},
        timeout=120,
    )
    response.raise_for_status()
    return response.json()
