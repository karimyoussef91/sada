from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from agent.schemas import (
    AspectMetricEvidence,
    CriticDecision,
    InvestigationEvidence,
    InvestigationHypothesis,
    InvestigationReport,
    InvestigationRequest,
    ReviewQuoteEvidence,
)


def evidence_bundle():
    return InvestigationEvidence(
        aspect_metrics=[
            AspectMetricEvidence(
                evidence_id="metric:delivery:2026-10",
                aspect="delivery",
                before_period_start=date(2026, 9, 1),
                before_period_end=date(2026, 9, 30),
                current_period_start=date(2026, 10, 1),
                current_period_end=date(2026, 10, 31),
                before_negative_ratio=0.1,
                current_negative_ratio=0.4,
                delta=0.3,
                before_volume=20,
                current_volume=25,
            )
        ],
        review_quotes=[
            ReviewQuoteEvidence(
                evidence_id="review:42:delivery",
                review_id=42,
                source="google_maps",
                created_at=datetime(2026, 10, 15, tzinfo=UTC),
                aspect="delivery",
                polarity="negative",
                quote="التوصيل تأخر",
            )
        ],
    )


def test_investigation_request_rejects_reversed_period():
    with pytest.raises(ValidationError, match="period_end"):
        InvestigationRequest(
            branch_id=1,
            period_start=date(2026, 10, 2),
            period_end=date(2026, 10, 1),
        )


def test_report_requires_valid_evidence_references():
    with pytest.raises(ValidationError, match="only supplied evidence IDs"):
        InvestigationReport(
            status="supported",
            branch_id=1,
            period_start=date(2026, 10, 1),
            period_end=date(2026, 10, 31),
            summary_ar="تراجعت الخدمة.",
            evidence=evidence_bundle(),
            hypotheses=[
                InvestigationHypothesis(
                    hypothesis_id="h1",
                    aspect="delivery",
                    statement="ازدادت الشكاوى من التأخير.",
                    evidence_ids=["unknown-evidence"],
                )
            ],
            critic=CriticDecision(
                supported=True,
                reason="يوجد تغير ومرجع مؤيد.",
                evidence_ids=["review:42:delivery"],
            ),
            recommendation_ar="راجع عملية التوصيل.",
            follow_up_kpi="نسبة شكاوى التوصيل أسبوعياً",
        )


def test_supported_report_serializes_structured_citations():
    report = InvestigationReport(
        status="supported",
        branch_id=1,
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
        summary_ar="ازدادت شكاوى التوصيل.",
        evidence=evidence_bundle(),
        hypotheses=[
            InvestigationHypothesis(
                hypothesis_id="h1",
                aspect="delivery",
                statement="ازدادت الشكاوى السلبية عن التوصيل.",
                evidence_ids=["metric:delivery:2026-10", "review:42:delivery"],
            )
        ],
        critic=CriticDecision(
            supported=True,
            reason="التغير الكمي والاقتباس متوافقان.",
            evidence_ids=["metric:delivery:2026-10", "review:42:delivery"],
        ),
        recommendation_ar="راجع أداء التوصيل.",
        follow_up_kpi="نسبة الشكاوى السلبية عن التوصيل",
    )
    serialized = report.model_dump(mode="json")
    assert serialized["status"] == "supported"
    assert serialized["hypotheses"][0]["evidence_ids"] == [
        "metric:delivery:2026-10",
        "review:42:delivery",
    ]


def test_insufficient_evidence_report_must_not_include_hypotheses():
    with pytest.raises(ValidationError, match="cannot claim supported hypotheses"):
        InvestigationReport(
            status="insufficient_evidence",
            branch_id=1,
            period_start=date(2026, 10, 1),
            period_end=date(2026, 10, 31),
            summary_ar="لا توجد أدلة كافية.",
            evidence=evidence_bundle(),
            hypotheses=[
                InvestigationHypothesis(
                    hypothesis_id="h1",
                    aspect="delivery",
                    statement="سبب مؤكد.",
                    evidence_ids=["review:42:delivery"],
                )
            ],
            critic=CriticDecision(supported=False, reason="الأدلة غير كافية."),
        )
