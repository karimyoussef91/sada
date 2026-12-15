import json

import httpx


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
