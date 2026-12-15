from unittest.mock import Mock, patch

from ui.import_helpers import upload_review_file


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
