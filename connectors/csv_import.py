import csv
import hashlib
import hmac
import io
import json
import zipfile
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from xml.etree.ElementTree import ParseError

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy import Connection, text

from core.queue import enqueue_review_analysis

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10000
MAX_COLUMNS = 100
MAX_CELL_CHARS = 10000


class ImportFileError(ValueError):
    pass


def read_excel(content: bytes, sheet: str | None = None) -> list[tuple[int, dict]]:
    if len(content) > MAX_FILE_BYTES:
        raise ImportFileError("File exceeds the 5 MB limit")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 40 * 1024 * 1024:
                raise ImportFileError("Expanded spreadsheet exceeds the 40 MB limit")
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False)
        try:
            if sheet is not None and sheet not in workbook.sheetnames:
                raise ImportFileError("Worksheet not found")
            worksheet = workbook[sheet] if sheet is not None else workbook.worksheets[0]
            if worksheet.max_column and worksheet.max_column > MAX_COLUMNS:
                raise ImportFileError("File exceeds the 100 column limit")
            if worksheet.max_row and worksheet.max_row > MAX_ROWS + 1:
                raise ImportFileError("File exceeds the 10000 row limit")
            iterator = worksheet.iter_rows()
            header_cells = next(iterator, None)
            if not header_cells:
                raise ImportFileError("File must contain a header row")
            if len(header_cells) > MAX_COLUMNS or any(
                cell.data_type == "f" for cell in header_cells
            ):
                raise ImportFileError("Invalid spreadsheet header")
            headers = [
                str(cell.value).strip() if cell.value is not None else "" for cell in header_cells
            ]
            if any(not header for header in headers) or len(set(headers)) != len(headers):
                raise ImportFileError("Column names must be nonempty and unique")
            rows = []
            for row_number, cells in enumerate(iterator, start=2):
                if row_number > MAX_ROWS + 1:
                    raise ImportFileError("File exceeds the 10000 row limit")
                if len(cells) > MAX_COLUMNS:
                    raise ImportFileError("File exceeds the 100 column limit")
                if any(cell.data_type == "f" for cell in cells):
                    raise ImportFileError(f"Row {row_number} contains a formula")
                values = [cell.value for cell in cells]
                if all(value is None or not str(value).strip() for value in values):
                    continue
                if any(len(str(value)) > MAX_CELL_CHARS for value in values if value is not None):
                    raise ImportFileError(f"Row {row_number} contains an oversized cell")
                rows.append((row_number, dict(zip(headers, values, strict=True))))
            return rows
        finally:
            workbook.close()
    except (
        zipfile.BadZipFile,
        InvalidFileException,
        ParseError,
        KeyError,
        OSError,
        ValueError,
    ) as exc:
        if isinstance(exc, ImportFileError):
            raise
        raise ImportFileError("Malformed Excel file") from exc


def read_csv(content: bytes) -> list[tuple[int, dict[str, str]]]:
    if len(content) > MAX_FILE_BYTES:
        raise ImportFileError("File exceeds the 5 MB limit")
    try:
        decoded = content.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)
        headers = next(reader, None)
        if not headers or len(headers) > MAX_COLUMNS:
            raise ImportFileError("File must contain between 1 and 100 columns")
        headers = [header.strip() for header in headers]
        if any(not header for header in headers) or len(set(headers)) != len(headers):
            raise ImportFileError("Column names must be nonempty and unique")
        rows = []
        for values in reader:
            if not any(value.strip() for value in values):
                continue
            if len(rows) >= MAX_ROWS:
                raise ImportFileError("File exceeds the 10000 row limit")
            if len(values) != len(headers):
                raise ImportFileError(f"Row {reader.line_num} has an incorrect number of columns")
            if any(len(value) > MAX_CELL_CHARS for value in values):
                raise ImportFileError(f"Row {reader.line_num} contains an oversized cell")
            rows.append((reader.line_num, dict(zip(headers, values, strict=True))))
        return rows
    except UnicodeDecodeError as exc:
        raise ImportFileError("CSV must be UTF-8 encoded") from exc
    except csv.Error as exc:
        raise ImportFileError("Malformed CSV file") from exc


def normalize_row(
    row: dict, mapping: dict[str, str], branch_id: int, source: str, hash_key: str | None
) -> dict:
    def value(field):
        return row.get(mapping.get(field, field))

    review_text = str(value("text") or "").strip()
    if not review_text:
        raise ValueError("Review text is required")
    raw_date = value("created_at")
    try:
        if isinstance(raw_date, datetime):
            created = raw_date
        elif isinstance(raw_date, date):
            created = datetime.combine(raw_date, time.min)
        else:
            created = datetime.fromisoformat(str(raw_date).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError) as exc:
        raise ValueError("A valid ISO 8601 created_at is required") from exc
    created = (created if created.tzinfo else created.replace(tzinfo=UTC)).astimezone(UTC)
    raw_rating = value("rating")
    rating = None
    if raw_rating is not None and str(raw_rating).strip():
        try:
            parsed = Decimal(str(raw_rating).strip())
            if (
                not parsed.is_finite()
                or parsed != parsed.to_integral_value()
                or not 1 <= parsed <= 5
            ):
                raise ValueError("Rating must be a whole number between 1 and 5")
            rating = int(parsed)
        except InvalidOperation as exc:
            raise ValueError("Rating must be a whole number between 1 and 5") from exc
    author = str(value("author") or "").strip()
    if author and (not hash_key or len(hash_key.encode("utf-8")) < 32):
        raise ValueError(
            "A reviewer hashing key of at least 32 bytes is required when author is provided"
        )
    author_hash = (
        hmac.new(hash_key.encode(), author.encode(), hashlib.sha256).hexdigest()
        if author and hash_key
        else None
    )
    raw_external = str(value("external_id") or "").strip()
    fallback = json.dumps([review_text, created.isoformat(), rating], ensure_ascii=False)
    identity = raw_external or fallback
    external_id = (
        "file:"
        + hashlib.sha256(json.dumps([branch_id, identity], ensure_ascii=False).encode()).hexdigest()
    )
    content_hash = hashlib.sha256(
        json.dumps(
            [source, branch_id, external_id, review_text, created.isoformat(), rating],
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    return {
        "branch_id": branch_id,
        "external_id": external_id,
        "content_hash": content_hash,
        "author_hash": author_hash,
        "rating": rating,
        "rating_raw": str(raw_rating).strip() if rating is not None else None,
        "text": review_text,
        "created_at": created,
    }


def import_rows(
    connection: Connection,
    rows: list[tuple[int, dict]],
    branch_id: int,
    source: str,
    mapping: dict[str, str],
    hash_key: str | None = None,
) -> dict:
    if not connection.execute(
        text("SELECT 1 FROM branches WHERE id = :id"), {"id": branch_id}
    ).scalar():
        raise ImportFileError("Branch not found")
    if rows:
        missing = [
            field for field in ("text", "created_at") if mapping.get(field, field) not in rows[0][1]
        ]
        if missing:
            raise ImportFileError("Required columns are missing: " + ", ".join(missing))
    source_id = connection.execute(
        text(
            "INSERT INTO sources (kind) VALUES (:kind) ON CONFLICT (kind) "
            "DO UPDATE SET kind = EXCLUDED.kind RETURNING id"
        ),
        {"kind": source},
    ).scalar_one()
    result = {"inserted": 0, "queued": 0, "duplicates": 0, "rejected": 0, "errors": []}
    for row_number, row in rows:
        try:
            normalized = normalize_row(row, mapping, branch_id, source, hash_key)
        except ValueError as exc:
            result["rejected"] += 1
            result["errors"].append({"row": row_number, "message": str(exc)})
            continue
        normalized["source_id"] = source_id
        normalized["rating_scale"] = "1-5" if normalized["rating"] is not None else None
        inserted_id = connection.execute(
            text(
                "INSERT INTO reviews (branch_id, source_id, external_id, content_hash, "
                "author_hash, rating, rating_raw, rating_scale, text, created_at) "
                "VALUES (:branch_id, :source_id, :external_id, :content_hash, :author_hash, "
                ":rating, :rating_raw, :rating_scale, :text, :created_at) "
                "ON CONFLICT DO NOTHING RETURNING id"
            ),
            normalized,
        ).scalar_one_or_none()
        if inserted_id is not None:
            enqueue_review_analysis(connection, inserted_id, normalized["content_hash"])
            result["inserted"] += 1
            result["queued"] += 1
            continue
        matches = connection.execute(
            text(
                "SELECT external_id, content_hash, source_id FROM reviews "
                "WHERE (source_id = :source_id AND external_id = :external_id) "
                "OR content_hash = :content_hash"
            ),
            normalized,
        ).all()
        if len(matches) == 1 and matches[0] == (
            normalized["external_id"],
            normalized["content_hash"],
            source_id,
        ):
            result["duplicates"] += 1
        else:
            result["rejected"] += 1
            result["errors"].append(
                {"row": row_number, "message": "Review identity conflicts with existing data"}
            )
    return result
