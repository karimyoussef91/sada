from unittest.mock import Mock, patch

from ui.import_helpers import (
    collect_google_maps_reviews,
    create_branch,
    create_brand,
    get_branches,
    get_brands,
    set_google_maps_place_id,
    upload_review_file,
)


def test_get_branches_returns_api_branch_list():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"items": [{"id": 4, "name": "Maadi"}]}

    with patch("ui.import_helpers.httpx.get", return_value=response) as get:
        branches = get_branches("http://localhost:8000/")

    assert branches == [{"id": 4, "name": "Maadi"}]
    get.assert_called_once_with("http://localhost:8000/branches", timeout=10)


def test_get_brands_returns_api_brand_list():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"items": [{"id": 8, "name": "Cafe", "is_competitor": False}]}

    with patch("ui.import_helpers.httpx.get", return_value=response) as get:
        brands = get_brands("http://localhost:8000/")

    assert brands == [{"id": 8, "name": "Cafe", "is_competitor": False}]
    get.assert_called_once_with("http://localhost:8000/brands", timeout=10)


def test_create_brand_posts_name_and_competitor_flag():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"id": 8, "name": "Cafe", "is_competitor": False}

    with patch("ui.import_helpers.httpx.post", return_value=response) as post:
        brand = create_brand("http://localhost:8000/", name="Cafe")

    assert brand["id"] == 8
    post.assert_called_once_with(
        "http://localhost:8000/brands",
        json={"name": "Cafe", "is_competitor": False},
        timeout=10,
    )


def test_create_branch_posts_parent_and_location():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"id": 12, "brand_id": 8, "name": "Downtown", "city": "Cairo"}

    with patch("ui.import_helpers.httpx.post", return_value=response) as post:
        branch = create_branch("http://localhost:8000/", brand_id=8, name="Downtown", city="Cairo")

    assert branch["id"] == 12
    post.assert_called_once_with(
        "http://localhost:8000/branches",
        json={"brand_id": 8, "name": "Downtown", "city": "Cairo", "lat": None, "lng": None},
        timeout=10,
    )


def test_set_google_maps_place_id_links_place_to_branch():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"branch_id": 12, "google_place_id": "ChIJexample123"}

    with patch("ui.import_helpers.httpx.put", return_value=response) as put:
        result = set_google_maps_place_id("http://api/", branch_id=12, place_id="ChIJexample123")

    assert result["branch_id"] == 12
    put.assert_called_once_with(
        "http://api/branches/12/google-maps/place-id",
        json={"place_id": "ChIJexample123"},
        timeout=10,
    )


def test_collect_google_maps_reviews_posts_branch_place_and_page_limit():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"inserted": 3, "queued": 3}

    with patch("ui.import_helpers.httpx.post", return_value=response) as post:
        result = collect_google_maps_reviews(
            "http://api/",
            branch_id=4,
            max_pages=2,
        )

    assert result == {"inserted": 3, "queued": 3}
    post.assert_called_once_with(
        "http://api/branches/4/google-maps/reviews/collect",
        json={"max_pages": 2, "language": "ar"},
        timeout=120,
    )


def test_upload_review_file_posts_multipart_import():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"inserted": 1, "queued": 1, "duplicates": 0}

    with patch("ui.import_helpers.httpx.post", return_value=response) as post:
        result = upload_review_file(
            "http://localhost:8000",
            filename="reviews.csv",
            content=b"text,rating\nGood,5\n",
            branch_id=12,
            source="csv",
            column_mapping={"text": "review", "rating": "rating"},
            sheet=None,
        )

    assert result == {"inserted": 1, "queued": 1, "duplicates": 0}
    post.assert_called_once()
    args, kwargs = post.call_args
    assert args == ("http://localhost:8000/imports/reviews",)
    assert kwargs["data"]["branch_id"] == "12"
    assert kwargs["data"]["source"] == "csv"
    assert kwargs["files"] == {"file": ("reviews.csv", b"text,rating\nGood,5\n")}


def test_upload_review_file_includes_optional_sheet():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"inserted": 1}

    with patch("ui.import_helpers.httpx.post", return_value=response) as post:
        upload_review_file(
            "http://api",
            filename="reviews.xlsx",
            content=b"xlsx",
            branch_id=3,
            source="excel",
            column_mapping={"text": "review"},
            sheet="Reviews",
        )

    assert post.call_args.kwargs["data"]["sheet"] == "Reviews"
