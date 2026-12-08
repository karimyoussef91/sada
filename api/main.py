from fastapi import FastAPI, Response, status
from sqlalchemy import text

from core.clients import get_engine, get_redis

app = FastAPI(title="Sada API", version="0.1.0")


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
