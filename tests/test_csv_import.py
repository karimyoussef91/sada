import io
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import text

import api.main
from connectors.csv_import import ImportFileError, import_rows, normalize_row, read_csv, read_excel
from core.clients import get_engine

TEST_HASH_KEY = "x" * 32


def test_read_csv_preserves_arabic_and_quoted_commas():
    content = '\ufeffreview,rating\n"الأكل لذيذ، وسريع",5\n'.encode()
    assert read_csv(content) == [(2, {"review": "الأكل لذيذ، وسريع", "rating": "5"})]


@pytest.mark.parametrize(
    "content",
    [b"", b"name,name\na,b\n", b"name,rating\na\n", b"name\n\xff", b'name\n"unclosed'],
)
def test_read_csv_rejects_malformed_input(content):
    with pytest.raises(ImportFileError):
        read_csv(content)


def test_read_excel_selects_sheet_and_preserves_arabic():
    workbook = Workbook()
    workbook.active.title = "Other"
    sheet = workbook.create_sheet("Reviews")
    sheet.append(["review", "rating"])
    sheet.append(["الأكل لذيذ", 5])
    output = io.BytesIO()
    workbook.save(output)
    assert read_excel(output.getvalue(), "Reviews") == [(2, {"review": "الأكل لذيذ", "rating": 5})]
    with pytest.raises(ImportFileError, match="Worksheet not found"):
        read_excel(output.getvalue(), "missing")


def test_read_excel_rejects_formulas_and_invalid_files():
    workbook = Workbook()
    workbook.active.append(["review"])
    workbook.active.append(["=1+1"])
    output = io.BytesIO()
    workbook.save(output)
    with pytest.raises(ImportFileError, match="formula"):
        read_excel(output.getvalue())
    with pytest.raises(ImportFileError, match="Malformed"):
        read_excel(b"not an xlsx")


def test_read_excel_handles_blank_first_cell():
    workbook = Workbook()
    workbook.active.append(["text", "created_at"])
    workbook.active.append([None, "2026-01-01"])
    output = io.BytesIO()
    workbook.save(output)
    assert read_excel(output.getvalue()) == [(2, {"text": None, "created_at": "2026-01-01"})]


def test_normalization_is_stable_private_and_handles_offsets():
    row = {"review": " لذيذ ", "date": "2026-01-02T03:00:00+03:00", "author": "Private Name"}
    mapping = {"text": "review", "created_at": "date"}
    result = normalize_row(row, mapping, 1, "talabat", TEST_HASH_KEY)
    assert result == normalize_row(row, mapping, 1, "talabat", TEST_HASH_KEY)
    assert result["created_at"].isoformat() == "2026-01-02T00:00:00+00:00"
    assert result["text"] == "لذيذ"
    assert "Private Name" not in str(result)
    with pytest.raises(ValueError, match="hashing key"):
        normalize_row(row, mapping, 1, "talabat", None)
    with pytest.raises(ValueError, match="at least 32 bytes"):
        normalize_row(row, mapping, 1, "talabat", "weak-key")


@pytest.mark.parametrize("rating", ["0", "6", "4.5", "bad", "NaN"])
def test_normalization_rejects_invalid_ratings(rating):
    with pytest.raises(ValueError, match="Rating"):
        normalize_row(
            {"text": "review", "created_at": "2026-01-01", "rating": rating}, {}, 1, "csv", None
        )


@pytest.fixture
def database():
    with get_engine().connect() as connection:
        transaction = connection.begin()
        brand = connection.execute(
            text("INSERT INTO brands (name) VALUES ('import-test-brand') RETURNING id")
        ).scalar_one()
        branch = connection.execute(
            text(
                "INSERT INTO branches (brand_id, name, city) "
                "VALUES (:brand, 'test', 'Cairo') RETURNING id"
            ),
            {"brand": brand},
        ).scalar_one()
        yield connection, branch
        transaction.rollback()


def test_import_is_idempotent_and_reports_conflicts(database):
    connection, branch = database
    before_outbox = connection.execute(text("SELECT count(*) FROM analysis_outbox")).scalar_one()
    rows = [
        (
            2,
            {
                "text": "ممتاز",
                "created_at": "2026-01-01",
                "external_id": "id-1",
                "author": "Secret",
                "contact_email": "reviewer@example.test",
            },
        ),
        (3, {"text": "", "created_at": "2026-01-01"}),
    ]
    first = import_rows(connection, rows, branch, "import_test", {}, TEST_HASH_KEY)
    assert (first["inserted"], first["rejected"]) == (1, 1)
    assert first["queued"] == 1
    assert "Secret" not in str(first)
    assert "reviewer@example.test" not in str(first)
    assert (
        connection.execute(text("SELECT count(*) FROM analysis_outbox")).scalar_one()
        == before_outbox + 1
    )
    again = import_rows(connection, rows, branch, "import_test", {}, TEST_HASH_KEY)
    assert (again["duplicates"], again["rejected"]) == (1, 1)
    assert again["queued"] == 0
    assert (
        connection.execute(text("SELECT count(*) FROM analysis_outbox")).scalar_one()
        == before_outbox + 1
    )
    changed = [(2, {**rows[0][1], "text": "different"})]
    result = import_rows(connection, changed, branch, "import_test", {}, TEST_HASH_KEY)
    assert result["rejected"] == 1
    stored = connection.execute(
        text(
            "SELECT text, raw_payload, author_hash, is_synthetic "
            "FROM reviews WHERE branch_id = :branch"
        ),
        {"branch": branch},
    ).one()
    assert stored.text == "ممتاز"
    assert stored.raw_payload == {}
    assert stored.author_hash and stored.author_hash != "Secret"
    assert "reviewer@example.test" not in str(stored)
    assert stored.is_synthetic is False


def test_upload_endpoint_accepts_mapped_csv_and_repeat(database, monkeypatch):
    connection, branch = database

    class TestEngine:
        @contextmanager
        def begin(self):
            yield connection

    monkeypatch.setattr(api.main, "get_engine", lambda: TestEngine())
    client = TestClient(api.main.app)
    data = {
        "branch_id": str(branch),
        "source": "csv",
        "column_mapping": '{"text":"review","created_at":"date"}',
    }
    files = {"file": ("reviews.csv", "review,date\nجميل,2026-01-01\n".encode(), "text/csv")}
    assert client.post("/imports/reviews", data=data, files=files).json()["inserted"] == 1
    assert client.post("/imports/reviews", data=data, files=files).json()["duplicates"] == 1
    assert (
        client.post("/imports/reviews", data=data, files={"file": ("test.xls", b"x")}).status_code
        == 415
    )


def test_upload_endpoint_excel_and_bad_inputs(database, monkeypatch):
    connection, branch = database

    class TestEngine:
        @contextmanager
        def begin(self):
            yield connection

    monkeypatch.setattr(api.main, "get_engine", lambda: TestEngine())
    client = TestClient(api.main.app)
    workbook = Workbook()
    workbook.active.append(["text", "created_at", "rating"])
    workbook.active.append(["تجربة", "2026-01-01", 4])
    output = io.BytesIO()
    workbook.save(output)
    data = {"branch_id": str(branch), "source": "xlsx"}
    files = {"file": ("reviews.xlsx", output.getvalue())}
    response = client.post("/imports/reviews", data=data, files=files)
    assert response.status_code == 200
    assert response.json()["inserted"] == 1
    assert (
        client.post("/imports/reviews", data={**data, "sheet": "missing"}, files=files).status_code
        == 400
    )
    assert (
        client.post(
            "/imports/reviews", data={**data, "column_mapping": "[]"}, files=files
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/imports/reviews", data={**data, "branch_id": "999999999"}, files=files
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/imports/reviews",
            data=data,
            files={"file": ("large.csv", b"x" * (5 * 1024 * 1024 + 1))},
        ).status_code
        == 413
    )
