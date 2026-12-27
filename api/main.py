import json
import logging
import os
import re
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from agent.investigate import run_investigation
from analysis.absa import Aspect
from connectors.csv_import import MAX_FILE_BYTES, ImportFileError, import_rows, read_csv, read_excel
from connectors.google_maps import (
    GoogleMapsProviderError,
    fetch_google_maps_reviews,
    search_google_maps_place,
)
from core.clients import get_engine, get_redis
from core.settings import settings

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

app = FastAPI(title="Sada API", version="0.1.0")


class BrandCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    is_competitor: bool = False

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Brand name must not be blank")
        return value


class BranchCreateRequest(BaseModel):
    brand_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=200)
    city: str = Field(min_length=1, max_length=120)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    google_place_id: str | None = Field(default=None, min_length=5, max_length=200)

    @field_validator("name", "city")
    @classmethod
    def clean_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Branch name and city must not be blank")
        return value

    @field_validator("google_place_id")
    @classmethod
    def clean_google_place_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Google Place ID must not be blank")
        return value


class GooglePlaceIdRequest(BaseModel):
    place_id: str = Field(min_length=5, max_length=200)

    @field_validator("place_id")
    @classmethod
    def clean_place_id(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Google Place ID must not be blank")
        return value


class GoogleMapsCollectionRequest(BaseModel):
    place_id: str | None = Field(default=None, min_length=5, max_length=200)
    max_pages: int = Field(default=1, ge=1, le=5)
    language: str = Field(default="ar", min_length=2, max_length=10)

    @field_validator("place_id")
    @classmethod
    def clean_place_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Google Place ID must not be blank")
        return value


class InvestigationStartRequest(BaseModel):
    branch_id: int | None = Field(default=None, gt=0)
    anomaly_id: int | None = Field(default=None, gt=0)
    period_start: date | None = None
    period_end: date | None = None
    aspect: Aspect | None = None
    refresh: bool = False

    @model_validator(mode="after")
    def validate_scope(self):
        if self.anomaly_id is not None:
            if self.period_start is not None or self.period_end is not None:
                raise ValueError("Anomaly investigations use the anomaly's week")
        elif self.branch_id is None or self.period_start is None or self.period_end is None:
            raise ValueError("Provide an anomaly_id or a branch_id and date range")
        if self.period_start is not None and self.period_end is not None:
            if self.period_start > self.period_end:
                raise ValueError("period_start must be on or before period_end")
        return self


@app.post("/investigations")
def start_investigation(request: InvestigationStartRequest) -> dict:
    with get_engine().begin() as connection:
        branch_id = request.branch_id
        period_start = request.period_start
        period_end = request.period_end
        if request.anomaly_id is not None:
            anomaly = (
                connection.execute(
                    text("SELECT branch_id, period_start FROM anomalies WHERE id = :id FOR UPDATE"),
                    {"id": request.anomaly_id},
                )
                .mappings()
                .one_or_none()
            )
            if anomaly is None:
                raise HTTPException(404, "Alert not found")
            if branch_id is not None and branch_id != anomaly["branch_id"]:
                raise HTTPException(409, "Alert does not belong to the requested branch")
            branch_id = anomaly["branch_id"]
            period_start = anomaly["period_start"].astimezone(UTC).date()
            period_end = period_start + timedelta(days=6)
        else:
            branch_exists = connection.execute(
                text("SELECT 1 FROM branches WHERE id = :id"), {"id": branch_id}
            ).scalar_one_or_none()
            if branch_exists is None:
                raise HTTPException(404, "Branch not found")
        result = run_investigation(
            connection,
            branch_id,
            period_start,
            period_end,
            request.aspect,
            request.anomaly_id,
            refresh=request.refresh,
        )
        return {
            "investigation_id": result["investigation_id"],
            "status": "completed",
            "reused": bool(result.get("duplicate")),
        }


@app.get("/investigations/{investigation_id}")
def get_investigation(investigation_id: int) -> dict:
    with get_engine().connect() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT id, branch_id, anomaly_id, steps_json, report_md, created_at "
                    "FROM investigations WHERE id = :id"
                ),
                {"id": investigation_id},
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise HTTPException(404, "Investigation not found")
    state = row["steps_json"] if isinstance(row["steps_json"], dict) else {}
    return {
        "investigation_id": row["id"],
        "branch_id": row["branch_id"],
        "anomaly_id": row["anomaly_id"],
        "status": "completed",
        "created_at": row["created_at"],
        "report_md": row["report_md"],
        "report": state.get("report"),
        "step_trace": state.get("step_trace", []),
    }


@app.get("/brands")
def get_brands() -> dict:
    with get_engine().connect() as connection:
        rows = connection.execute(
            text("SELECT id, name, is_competitor FROM brands ORDER BY name, id")
        ).mappings()
        return {"items": [dict(row) for row in rows]}


@app.post("/brands", status_code=201)
def create_brand(request: BrandCreateRequest) -> dict:
    with get_engine().begin() as connection:
        row = (
            connection.execute(
                text(
                    "INSERT INTO brands (name, is_competitor) "
                    "VALUES (:name, :is_competitor) "
                    "ON CONFLICT (name) DO NOTHING "
                    "RETURNING id, name, is_competitor"
                ),
                {"name": request.name, "is_competitor": request.is_competitor},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise HTTPException(409, "Brand already exists")
        return dict(row)


@app.get("/branches")
def get_branches() -> dict:
    with get_engine().connect() as connection:
        rows = connection.execute(
            text(
                "SELECT b.id, brand.name AS brand, b.name, b.city, "
                "branch_source.external_ref AS google_place_id "
                "FROM branches b JOIN brands brand ON brand.id = b.brand_id "
                "LEFT JOIN sources google_source ON google_source.kind = 'google_maps' "
                "LEFT JOIN branch_sources branch_source "
                "ON branch_source.branch_id = b.id "
                "AND branch_source.source_id = google_source.id "
                "ORDER BY brand.name, b.city, b.name, b.id"
            )
        ).mappings()
        return {"items": [dict(row) for row in rows]}


@app.get("/dashboard/branches")
def get_dashboard_branches(
    start_date: date | None = None,
    end_date: date | None = None,
    top_aspects: int = Query(default=3, ge=1, le=6),
) -> dict:
    if (start_date is None) != (end_date is None):
        raise HTTPException(422, "start_date and end_date must be supplied together")
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(422, "start_date must be on or before end_date")

    period_start = None
    period_end = None
    if start_date is not None and end_date is not None:
        period_start = start_date - timedelta(days=start_date.weekday())
        period_end = end_date + timedelta(days=6 - end_date.weekday())
    start_week = (
        datetime.combine(period_start, datetime.min.time(), UTC)
        if period_start is not None
        else None
    )
    end_exclusive = (
        datetime.combine(period_end + timedelta(days=1), datetime.min.time(), UTC)
        if period_end is not None
        else None
    )

    with get_engine().connect() as connection:
        rows = connection.execute(
            text(
                "SELECT b.id AS branch_id, brand.name AS brand, b.name AS branch, b.city, "
                "rating.period_start AS rating_period_start, rating.value AS latest_rating, "
                "COALESCE(rating.volume, 0) AS rating_volume "
                "FROM branches b JOIN brands brand ON brand.id = b.brand_id "
                "LEFT JOIN LATERAL ("
                " SELECT period_start, value, volume FROM branch_metrics m "
                " WHERE m.branch_id = b.id AND m.metric = 'avg_rating' AND m.aspect IS NULL "
                " AND (CAST(:start_week AS timestamptz) IS NULL OR m.period_start >= :start_week) "
                " AND (CAST(:end_exclusive AS timestamptz) IS NULL "
                "      OR m.period_start < :end_exclusive) "
                " ORDER BY period_start DESC LIMIT 1"
                ") rating ON true "
                "ORDER BY brand.name, b.city, b.name, b.id"
            ),
            {"start_week": start_week, "end_exclusive": end_exclusive},
        ).mappings()
        items = [dict(row) for row in rows]
        branch_ids = [item["branch_id"] for item in items]
        if not branch_ids:
            return {"period_start": period_start, "period_end": period_end, "items": []}

        aspect_rows = connection.execute(
            text(
                "SELECT branch_id, aspect, "
                "sum(value * volume) / NULLIF(sum(volume), 0) AS negative_ratio, "
                "sum(volume)::integer AS volume FROM branch_metrics "
                "WHERE branch_id = ANY(:branch_ids) AND metric = 'negative_ratio' "
                "AND aspect IS NOT NULL "
                "AND (CAST(:start_week AS timestamptz) IS NULL OR period_start >= :start_week) "
                "AND (CAST(:end_exclusive AS timestamptz) IS NULL "
                "     OR period_start < :end_exclusive) "
                "GROUP BY branch_id, aspect "
                "ORDER BY branch_id, negative_ratio DESC, aspect"
            ),
            {
                "branch_ids": branch_ids,
                "start_week": start_week,
                "end_exclusive": end_exclusive,
            },
        ).mappings()
        aspects_by_branch: dict[int, list[dict]] = {}
        for row in aspect_rows:
            aspects = aspects_by_branch.setdefault(row["branch_id"], [])
            if len(aspects) < top_aspects:
                aspects.append(
                    {
                        "aspect": row["aspect"],
                        "negative_ratio": float(row["negative_ratio"]),
                        "volume": row["volume"],
                    }
                )

        alert_rows = connection.execute(
            text(
                "SELECT id, branch_id, metric, aspect, period_start, current_value, "
                "baseline_value, z_score, status, qualification_state "
                "FROM anomalies WHERE branch_id = ANY(:branch_ids) "
                "AND qualification_state = 'active' AND status IN ('open', 'investigating') "
                "AND (CAST(:start_week AS timestamptz) IS NULL OR period_start >= :start_week) "
                "AND (CAST(:end_exclusive AS timestamptz) IS NULL "
                "     OR period_start < :end_exclusive) "
                "ORDER BY period_start DESC, id DESC"
            ),
            {
                "branch_ids": branch_ids,
                "start_week": start_week,
                "end_exclusive": end_exclusive,
            },
        ).mappings()
        alerts_by_branch: dict[int, list[dict]] = {}
        for row in alert_rows:
            alerts_by_branch.setdefault(row["branch_id"], []).append(dict(row))

    for item in items:
        alerts = alerts_by_branch.get(item["branch_id"], [])
        item["latest_rating"] = (
            float(item["latest_rating"]) if item["latest_rating"] is not None else None
        )
        item["rating_volume"] = int(item["rating_volume"])
        item["top_negative_aspects"] = aspects_by_branch.get(item["branch_id"], [])
        item["active_alert_count"] = len(alerts)
        item["latest_active_alert"] = alerts[0] if alerts else None
    return {"period_start": period_start, "period_end": period_end, "items": items}


@app.get("/branches/{branch_id}/metrics")
def get_branch_metrics(
    branch_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
    metric: Literal["avg_rating", "negative_ratio"] | None = None,
    aspect: Aspect | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    if (start_date is None) != (end_date is None):
        raise HTTPException(422, "start_date and end_date must be supplied together")
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(422, "start_date must be on or before end_date")

    with get_engine().connect() as connection:
        if (
            connection.execute(
                text("SELECT 1 FROM branches WHERE id = :id"), {"id": branch_id}
            ).scalar_one_or_none()
            is None
        ):
            raise HTTPException(404, "Branch not found")
        filters = ["branch_id = :branch_id"]
        params = {"branch_id": branch_id}
        if metric is not None:
            filters.append("metric = :metric")
            params["metric"] = metric
        if aspect is not None:
            filters.append("aspect = :aspect")
            params["aspect"] = aspect

        dimension_filter = " AND ".join(filters)
        has_date_range = start_date is not None and end_date is not None
        if has_date_range:
            start_week = start_date - timedelta(days=start_date.weekday())
            end_week = end_date - timedelta(days=end_date.weekday())
            filters.extend(["period_start >= :start_week", "period_start < :end_week"])
            params["start_week"] = datetime.combine(start_week, datetime.min.time(), UTC)
            params["end_week"] = datetime.combine(
                end_week + timedelta(days=7), datetime.min.time(), UTC
            )
        where_clause = " AND ".join(filters)
        pagination = "" if has_date_range else "LIMIT :limit OFFSET :offset"
        rows = connection.execute(
            text(
                "SELECT period_start, metric, aspect, value, volume FROM branch_metrics "
                f"WHERE {where_clause} "
                f"ORDER BY period_start {'ASC' if has_date_range else 'DESC'}, "
                "metric, aspect, id DESC "
                f"{pagination}"
            ),
            {
                **params,
                **({} if has_date_range else {"limit": limit, "offset": offset}),
            },
        ).mappings()
        items = [dict(row) for row in rows]
        if not has_date_range:
            return {"items": items}

        dimensions = connection.execute(
            text(f"SELECT DISTINCT metric, aspect FROM branch_metrics WHERE {dimension_filter}"),
            {key: value for key, value in params.items() if key not in {"start_week", "end_week"}},
        ).all()
        series_dimensions = {(row.metric, row.aspect) for row in dimensions}
        if metric == "avg_rating" and aspect is None:
            series_dimensions.add(("avg_rating", None))
        if metric is not None and aspect is not None:
            series_dimensions.add((metric, aspect))

        values_by_key = {(row["period_start"], row["metric"], row["aspect"]): row for row in items}
        weekly_items = []
        week = start_week
        while week <= end_week:
            period_start = datetime.combine(week, datetime.min.time(), UTC)
            for series_metric, series_aspect in sorted(
                series_dimensions, key=lambda item: (item[0], item[1] or "")
            ):
                row = values_by_key.get((period_start, series_metric, series_aspect))
                weekly_items.append(
                    dict(row)
                    if row is not None
                    else {
                        "period_start": period_start,
                        "metric": series_metric,
                        "aspect": series_aspect,
                        "value": None,
                        "volume": 0,
                    }
                )
            week += timedelta(days=7)
        return {"items": weekly_items[offset : offset + limit]}


@app.get("/branches/{branch_id}/alerts")
def get_branch_alerts(
    branch_id: int,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    with get_engine().connect() as connection:
        if (
            connection.execute(
                text("SELECT 1 FROM branches WHERE id = :id"), {"id": branch_id}
            ).scalar_one_or_none()
            is None
        ):
            raise HTTPException(404, "Branch not found")
        rows = connection.execute(
            text(
                "SELECT id, metric, aspect, period_start, window_start, current_value, "
                "baseline_value, z_score, status, qualification_state, detected_at, evaluated_at "
                "FROM anomalies "
                "WHERE branch_id = :branch_id ORDER BY period_start DESC, id DESC "
                "LIMIT :limit OFFSET :offset"
            ),
            {"branch_id": branch_id, "limit": limit, "offset": offset},
        ).mappings()
        return {"items": [dict(row) for row in rows]}


@app.post("/branches", status_code=201)
def create_branch(request: BranchCreateRequest) -> dict:
    with get_engine().begin() as connection:
        brand_exists = connection.execute(
            text("SELECT 1 FROM brands WHERE id = :id"), {"id": request.brand_id}
        ).scalar_one_or_none()
        if brand_exists is None:
            raise HTTPException(404, "Brand not found")
        row = (
            connection.execute(
                text(
                    "INSERT INTO branches (brand_id, name, city, lat, lng) "
                    "VALUES (:brand_id, :name, :city, :lat, :lng) "
                    "ON CONFLICT (brand_id, name) DO NOTHING "
                    "RETURNING id, brand_id, name, city, lat, lng"
                ),
                request.model_dump(exclude={"google_place_id"}),
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise HTTPException(409, "Branch already exists for this brand")
        if request.google_place_id:
            _save_google_place_id(connection, row["id"], request.google_place_id)
        return {**dict(row), "google_place_id": request.google_place_id}


@app.put("/branches/{branch_id}/google-maps/place-id")
def set_google_maps_place_id(branch_id: int, request: GooglePlaceIdRequest) -> dict:
    with get_engine().begin() as connection:
        branch_exists = connection.execute(
            text("SELECT 1 FROM branches WHERE id = :id"), {"id": branch_id}
        ).scalar_one_or_none()
        if branch_exists is None:
            raise HTTPException(404, "Branch not found")
        _save_google_place_id(connection, branch_id, request.place_id)
    return {"branch_id": branch_id, "google_place_id": request.place_id}


def _save_google_place_id(connection, branch_id: int, place_id: str) -> None:
    source_id = connection.execute(
        text(
            "INSERT INTO sources (kind) VALUES ('google_maps') "
            "ON CONFLICT (kind) DO UPDATE SET kind = EXCLUDED.kind RETURNING id"
        )
    ).scalar_one()
    connection.execute(
        text(
            "INSERT INTO branch_sources (branch_id, source_id, external_ref) "
            "VALUES (:branch_id, :source_id, :place_id) "
            "ON CONFLICT (branch_id, source_id) "
            "DO UPDATE SET external_ref = EXCLUDED.external_ref"
        ),
        {"branch_id": branch_id, "source_id": source_id, "place_id": place_id},
    )


@app.post("/branches/{branch_id}/google-maps/reviews/collect")
async def collect_google_maps_reviews(branch_id: int, request: GoogleMapsCollectionRequest) -> dict:
    if not settings.serpapi_api_key:
        raise HTTPException(503, "Google Maps collection is not configured")
    with get_engine().connect() as connection:
        branch = (
            connection.execute(
                text(
                    "SELECT b.id, b.name AS branch_name, b.city, "
                    "brand.name AS brand_name, "
                    "branch_source.external_ref AS google_place_id "
                    "FROM branches b "
                    "JOIN brands brand ON brand.id = b.brand_id "
                    "LEFT JOIN sources google_source ON google_source.kind = 'google_maps' "
                    "LEFT JOIN branch_sources branch_source "
                    "ON branch_source.branch_id = b.id "
                    "AND branch_source.source_id = google_source.id "
                    "WHERE b.id = :id"
                ),
                {"id": branch_id},
            )
            .mappings()
            .one_or_none()
        )
    if branch is None:
        raise HTTPException(404, "Branch not found")
    place_id = request.place_id or branch["google_place_id"]
    resolved_place = None

    try:
        if not place_id:
            resolved_place = await run_in_threadpool(
                search_google_maps_place,
                branch["brand_name"],
                branch["city"],
                settings.serpapi_api_key,
                language=request.language,
            )
            place_id = resolved_place["place_id"]
        place_info, rows = await run_in_threadpool(
            fetch_google_maps_reviews,
            place_id,
            settings.serpapi_api_key,
            max_pages=request.max_pages,
            language=request.language,
        )
    except GoogleMapsProviderError as exc:
        raise HTTPException(502, str(exc)) from exc
    try:
        with get_engine().begin() as connection:
            _save_google_place_id(connection, branch_id, place_id)
            result = import_rows(connection, rows, branch_id, "google_maps", {})
    except ImportFileError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {
        "branch_id": branch_id,
        "place_id": place_id,
        "place_name": (
            (place_info.get("title") or (resolved_place or {}).get("title") or "").strip() or None
        ),
        "place_address": (resolved_place or {}).get("address"),
        "place_resolution": "searched" if resolved_place else "saved_or_explicit",
        "provider_reviews": len(rows),
        **result,
    }


def _sentiment_rows(
    *,
    branch_id: int | None = None,
    review_id: int | None = None,
    analyzer: str | None = None,
    model: str | None = None,
    version: str | None = None,
    aspect: str | None = None,
    polarity: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict]:
    with get_engine().connect() as connection:
        if (
            branch_id is not None
            and not connection.execute(
                text("SELECT 1 FROM branches WHERE id = :id"), {"id": branch_id}
            ).scalar_one_or_none()
        ):
            raise HTTPException(404, "Branch not found")
        page_clause = "" if limit is None else "LIMIT :limit OFFSET :offset"
        params = {
            "branch_id": branch_id,
            "review_id": review_id,
            "analyzer": analyzer,
            "model": model,
            "version": version,
            "aspect": aspect,
            "polarity": polarity,
            "start_date": start_date,
            "end_date": end_date,
            "limit": limit,
            "offset": offset,
        }
        rows = connection.execute(
            text(
                "WITH selected AS ("
                " SELECT r.id AS review_id, r.branch_id, s.kind AS source, r.rating, "
                " r.text, r.created_at AS review_created_at, a.id AS analysis_id, "
                " a.analyzer, a.model, a.version, a.overall_sentiment, a.dialect, "
                " a.is_sarcastic, a.summary_ar, a.aspects_supported, a.created_at AS analyzed_at "
                " FROM reviews r JOIN sources s ON s.id = r.source_id "
                " JOIN LATERAL (SELECT ra.* FROM review_analysis ra "
                "   WHERE ra.review_id = r.id "
                "     AND (CAST(:analyzer AS text) IS NULL OR ra.analyzer = :analyzer) "
                "     AND (CAST(:model AS text) IS NULL OR ra.model = :model) "
                "     AND (CAST(:version AS text) IS NULL OR ra.version = :version) "
                "   ORDER BY ra.created_at DESC, ra.id DESC LIMIT 1) a ON true "
                " WHERE (CAST(:branch_id AS bigint) IS NULL OR r.branch_id = :branch_id) "
                "   AND (CAST(:review_id AS bigint) IS NULL OR r.id = :review_id) "
                "   AND (CAST(:start_date AS date) IS NULL "
                "     OR r.created_at >= CAST(:start_date AS date)) "
                "   AND (CAST(:end_date AS date) IS NULL "
                "     OR r.created_at < CAST(:end_date AS date) + INTERVAL '1 day') "
                "   AND ((CAST(:aspect AS text) IS NULL AND CAST(:polarity AS text) IS NULL) "
                "     OR EXISTS (SELECT 1 FROM review_aspects af WHERE af.analysis_id = a.id "
                "       AND (CAST(:aspect AS text) IS NULL OR af.aspect = :aspect) "
                "       AND (CAST(:polarity AS text) IS NULL OR af.polarity = :polarity))) "
                " ORDER BY r.created_at DESC, r.id DESC "
                f" {page_clause}"
                ") "
                "SELECT selected.*, aspect.aspect, aspect.polarity, aspect.intensity, "
                " aspect.evidence_span "
                "FROM selected LEFT JOIN review_aspects aspect "
                " ON aspect.analysis_id = selected.analysis_id "
                " AND (:aspect IS NULL OR aspect.aspect = :aspect) "
                " AND (:polarity IS NULL OR aspect.polarity = :polarity) "
                "ORDER BY selected.review_created_at DESC, selected.review_id DESC, aspect.aspect"
            ),
            params,
        ).mappings()

        reviews: dict[int, dict] = {}
        for row in rows:
            review = reviews.get(row["review_id"])
            if review is None:
                review = {
                    "review_id": row["review_id"],
                    "branch_id": row["branch_id"],
                    "source": row["source"],
                    "rating": row["rating"],
                    "text": row["text"],
                    "review_created_at": row["review_created_at"],
                    "analysis": {
                        "analysis_id": row["analysis_id"],
                        "analyzer": row["analyzer"],
                        "model": row["model"],
                        "version": row["version"],
                        "analyzed_at": row["analyzed_at"],
                        "overall_sentiment": row["overall_sentiment"],
                        "dialect": row["dialect"],
                        "is_sarcastic": row["is_sarcastic"],
                        "summary_ar": row["summary_ar"],
                        "aspects_supported": row["aspects_supported"],
                        "aspects": [],
                    },
                }
                reviews[row["review_id"]] = review
            if row["aspect"] is not None:
                review["analysis"]["aspects"].append(
                    {
                        "aspect": row["aspect"],
                        "polarity": row["polarity"],
                        "intensity": row["intensity"],
                        "evidence_span": row["evidence_span"],
                    }
                )
        return list(reviews.values())


@app.get("/branches/{branch_id}/sentiment")
def get_branch_sentiment(
    branch_id: int,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    analyzer: str | None = None,
    model: str | None = None,
    version: str | None = None,
    aspect: str | None = None,
    polarity: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict:
    if start_date is not None and end_date is not None and end_date < start_date:
        raise HTTPException(422, "end_date must be on or after start_date")
    reviews = _sentiment_rows(
        branch_id=branch_id,
        analyzer=analyzer,
        model=model,
        version=version,
        aspect=aspect,
        polarity=polarity,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        offset=offset,
    )
    return {"branch_id": branch_id, "limit": limit, "offset": offset, "items": reviews}


@app.get("/reviews/{review_id}/sentiment")
def get_review_sentiment(
    review_id: int,
    analyzer: str | None = None,
    model: str | None = None,
    version: str | None = None,
) -> dict:
    review = _sentiment_rows(review_id=review_id, analyzer=analyzer, model=model, version=version)
    if not review:
        raise HTTPException(404, "Review or sentiment analysis not found")
    return review[0]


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
