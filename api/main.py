import json
import os
import re
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from connectors.csv_import import MAX_FILE_BYTES, ImportFileError, import_rows, read_csv, read_excel
from core.clients import get_engine, get_redis

app = FastAPI(title="Sada API", version="0.1.0")


@app.post("/imports/reviews")
async def upload_reviews(
    file: Annotated[UploadFile, File()],
    branch_id: Annotated[int, Form(gt=0)],
    source: Annotated[str, Form()],
    column_mapping: Annotated[str, Form()] = "{}",
    sheet: Annotated[str | None, Form()] = None,
) -> dict:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,49}", source):
        raise HTTPException(400, "Source must be a lowercase identifier")
    try:
        mapping = json.loads(column_mapping)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "Column mapping must be a JSON object") from exc
    allowed = {"text", "created_at", "rating", "external_id", "author"}
    if (
        not isinstance(mapping, dict)
        or not mapping.keys() <= allowed
        or any(not isinstance(value, str) or not value.strip() for value in mapping.values())
        or len(set(mapping.values())) != len(mapping)
    ):
        raise HTTPException(400, "Invalid column mapping")
    filename = (file.filename or "").lower()
    if not filename.endswith((".csv", ".xlsx")):
        raise HTTPException(415, "Only CSV and XLSX files are supported")
    if sheet is not None and filename.endswith(".csv"):
        raise HTTPException(400, "Sheet selection is only supported for XLSX files")
    try:
        content = await file.read(MAX_FILE_BYTES + 1)
    finally:
        await file.close()
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(413, "File exceeds the 5 MB limit")
    try:
        return await run_in_threadpool(
            process_review_upload, content, filename, sheet, mapping, branch_id, source
        )
    except ImportFileError as exc:
        raise HTTPException(400, str(exc)) from exc


def process_review_upload(content, filename, sheet, mapping, branch_id, source):
    rows = read_csv(content) if filename.endswith(".csv") else read_excel(content, sheet)
    if not rows:
        raise ImportFileError("File contains no review rows")
    if any(column not in rows[0][1] for column in mapping.values()):
        raise ImportFileError("A mapped column is missing from the file")
    with get_engine().begin() as connection:
        return import_rows(
            connection, rows, branch_id, source, mapping, os.getenv("REVIEWER_HASH_KEY")
        )


@app.get("/health")
def health(response: Response) -> dict:
    checks: dict[str, str] = {}

    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
            has_vector = conn.execute(
                text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            ).scalar()
        checks["db"] = "ok" if has_vector else "ok (pgvector missing)"
    except Exception as exc:
        checks["db"] = f"error: {exc.__class__.__name__}"

    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {exc.__class__.__name__}"

    healthy = all(value.startswith("ok") for value in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if healthy else "degraded", **checks}
