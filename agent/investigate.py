import json
from datetime import date, timedelta
from typing import TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy import text

from agent.schemas import (
    AspectMetricEvidence,
    BranchComparisonEvidence,
    CriticDecision,
    InvestigationEvidence,
    InvestigationHypothesis,
    InvestigationReport,
    InvestigationRequest,
    ReviewQuoteEvidence,
    SourceComparisonEvidence,
)
from agent.tools import aspect_breakdown, compare_branches, search_reviews, source_split


class InvestigationState(TypedDict, total=False):
    branch_id: int
    period_start: date
    period_end: date
    aspect: str | None
    metric_input: dict
    evidence: dict
    hypotheses: list[dict]
    critic: dict
    report: dict
    report_md: str


def _scope(state: InvestigationState) -> InvestigationState:
    period_end = state["period_end"]
    period_start = state["period_start"]
    return {
        **state,
        "period_start": period_start,
        "period_end": period_end,
        "aspect": state.get("aspect") or "delivery",
    }


def _quantify(connection, state: InvestigationState) -> InvestigationState:
    period_days = (state["period_end"] - state["period_start"]).days + 1
    before_period_start = state["period_start"] - timedelta(days=period_days)
    before_period_end = state["period_start"] - timedelta(days=1)
    breakdown = aspect_breakdown(
        connection,
        state["branch_id"],
        before_period_start,
        before_period_end,
    )
    recent = aspect_breakdown(
        connection, state["branch_id"], state["period_start"], state["period_end"]
    )
    return {
        **state,
        "metric_input": {
            "before": breakdown,
            "recent": recent,
            "before_period_start": before_period_start,
            "before_period_end": before_period_end,
        },
    }


def _gather(connection, state: InvestigationState) -> InvestigationState:
    aspect = state["aspect"] or "delivery"
    raw_quotes = search_reviews(
        connection,
        state["branch_id"],
        aspect,
        state["period_start"],
        state["period_end"],
        5,
    )
    raw_sources = source_split(
        connection,
        state["branch_id"],
        state["period_start"],
        state["period_end"],
    )
    raw_branches = compare_branches(
        connection,
        state["branch_id"],
        state["period_start"],
        state["period_end"],
    )

    metric_input = state["metric_input"]
    recent = metric_input["recent"].get(aspect, {})
    before = metric_input["before"].get(aspect, {})
    recent_negative = recent.get("negative", 0)
    recent_total = sum(recent.values())
    before_negative = before.get("negative", 0)
    before_total = sum(before.values())
    recent_share = recent_negative / recent_total if recent_total else 0.0
    before_share = before_negative / before_total if before_total else 0.0

    metrics = []
    if before_total or recent_total:
        metrics.append(
            AspectMetricEvidence(
                evidence_id=(
                    f"metric:{aspect}:{state['period_start'].isoformat()}:{state['period_end'].isoformat()}"
                ),
                aspect=aspect,
                before_period_start=metric_input["before_period_start"],
                before_period_end=metric_input["before_period_end"],
                current_period_start=state["period_start"],
                current_period_end=state["period_end"],
                before_negative_ratio=before_share,
                current_negative_ratio=recent_share,
                delta=recent_share - before_share,
                before_volume=before_total,
                current_volume=recent_total,
            )
        )

    review_quotes = [
        ReviewQuoteEvidence(
            evidence_id=f"review:{quote['review_id']}:{aspect}",
            review_id=quote["review_id"],
            source=quote["source"],
            created_at=quote["created_at"],
            aspect=quote["aspect"],
            polarity=quote["polarity"],
            quote=quote["quote"],
        )
        for quote in raw_quotes["evidence"]
    ]
    source_comparisons = [
        SourceComparisonEvidence(
            evidence_id=f"source:{item['source']}:{state['period_start'].isoformat()}",
            source=item["source"],
            average_rating=item["avg_rating"],
            volume=item["volume"],
        )
        for item in raw_sources["sources"]
    ]
    branch_comparisons = [
        BranchComparisonEvidence(
            evidence_id=f"branch:{item['id']}:{state['period_start'].isoformat()}",
            branch_id=item["id"],
            branch_name=item["name"],
            average_rating=item["avg_rating"],
            volume=item["volume"],
        )
        for item in raw_branches["branches"]
    ]
    evidence = InvestigationEvidence(
        aspect_metrics=metrics,
        review_quotes=review_quotes,
        source_comparisons=source_comparisons,
        branch_comparisons=branch_comparisons,
    )

    delta = recent_share - before_share
    hypotheses = []
    if metrics and review_quotes and delta >= 0.05:
        hypotheses.append(
            InvestigationHypothesis(
                hypothesis_id=f"increased-negative-{aspect}",
                aspect=aspect,
                statement=(
                    f"The share of negative {aspect} mentions increased from "
                    f"{before_share:.1%} to {recent_share:.1%} in the selected period."
                ),
                evidence_ids=[
                    metrics[0].evidence_id,
                    *(quote.evidence_id for quote in review_quotes),
                ],
                confidence="low",
            )
        )

    return {
        **state,
        "evidence": evidence.model_dump(mode="json"),
        "hypotheses": [hypothesis.model_dump(mode="json") for hypothesis in hypotheses],
    }


def _critic(state: InvestigationState) -> InvestigationState:
    hypotheses = state.get("hypotheses") or []
    evidence = InvestigationEvidence.model_validate(state.get("evidence") or {})
    metrics_by_id = {item.evidence_id: item for item in evidence.aspect_metrics}
    quotes_by_id = {item.evidence_id: item for item in evidence.review_quotes}
    supported_hypothesis = None
    for hypothesis in hypotheses:
        cited_metrics = [
            metrics_by_id[item]
            for item in hypothesis.get("evidence_ids", [])
            if item in metrics_by_id
        ]
        cited_quotes = [
            quotes_by_id[item]
            for item in hypothesis.get("evidence_ids", [])
            if item in quotes_by_id
        ]
        if cited_quotes and any(metric.delta >= 0.05 for metric in cited_metrics):
            supported_hypothesis = hypothesis
            break
    supported = supported_hypothesis is not None
    evidence_ids = supported_hypothesis["evidence_ids"] if supported else []
    return {
        **state,
        "critic": CriticDecision(
            supported=supported,
            reason=(
                "A measured increase in negative aspect mentions is linked "
                "to exact review evidence."
                if supported
                else "Insufficient evidence: no meaningful increase with matching review evidence."
            ),
            evidence_ids=evidence_ids,
        ).model_dump(mode="json"),
    }


def _render_report(report: InvestigationReport) -> str:
    lines = ["## نتيجة التحقيق", "", report.summary_ar, ""]
    if report.hypotheses:
        lines.extend(["### الفرضيات المدعومة", ""])
        for hypothesis in report.hypotheses:
            refs = ", ".join(hypothesis.evidence_ids)
            lines.append(f"- {hypothesis.statement} (الأدلة: {refs})")
        lines.append("")
    if report.evidence.aspect_metrics:
        lines.extend(["### المؤشرات", ""])
        for metric in report.evidence.aspect_metrics:
            lines.append(
                f"- {metric.aspect}: {metric.before_negative_ratio:.1%} → "
                f"{metric.current_negative_ratio:.1%} (الدليل: {metric.evidence_id})"
            )
        lines.append("")
    if report.evidence.review_quotes:
        lines.extend(["### اقتباسات داعمة", ""])
        for quote in report.evidence.review_quotes[:3]:
            lines.append(
                f'- "{quote.quote}" ({quote.source}, {quote.created_at.date()}, '
                f"review {quote.review_id}; {quote.evidence_id})"
            )
        lines.append("")
    if report.recommendation_ar:
        lines.extend(
            [
                "### الإجراء المقترح",
                "",
                report.recommendation_ar,
                "",
                f"**مؤشر المتابعة:** {report.follow_up_kpi}",
            ]
        )
    return "\n".join(lines)


def _recommend(state: InvestigationState) -> InvestigationState:
    critic = CriticDecision.model_validate(state["critic"])
    evidence = InvestigationEvidence.model_validate(state["evidence"])
    hypotheses = [InvestigationHypothesis.model_validate(item) for item in state["hypotheses"]]
    supported = critic.supported
    aspect = state.get("aspect") or "delivery"
    if supported:
        summary_ar = "تشير البيانات إلى ارتفاع الشكاوى السلبية عن الجانب المحدد، مع اقتباسات مؤيدة."
        recommendation = f"راجع أداء العملية المرتبطة بموضوع {aspect} وتحقق من السبب التشغيلي."
        follow_up = f"نسبة الشكاوى السلبية عن {aspect} أسبوعياً"
    else:
        summary_ar = "لا توجد أدلة كافية لإسناد سبب محدد. لا تستنتج سبباً دون بيانات إضافية."
        recommendation = None
        follow_up = None

    report = InvestigationReport(
        status="supported" if supported else "insufficient_evidence",
        branch_id=state["branch_id"],
        period_start=state["period_start"],
        period_end=state["period_end"],
        summary_ar=summary_ar,
        evidence=evidence,
        hypotheses=hypotheses,
        critic=critic,
        recommendation_ar=recommendation,
        follow_up_kpi=follow_up,
    )
    return {
        **state,
        "report": report.model_dump(mode="json"),
        "report_md": _render_report(report),
    }


def build_investigation_graph(connection):
    graph = StateGraph(InvestigationState)
    graph.add_node("scope", _scope)
    graph.add_node("quantify", lambda state: _quantify(connection, state))
    graph.add_node("gather", lambda state: _gather(connection, state))
    graph.add_node("critic", _critic)
    graph.add_node("recommend", _recommend)

    graph.set_entry_point("scope")
    graph.add_edge("scope", "quantify")
    graph.add_edge("quantify", "gather")
    graph.add_edge("gather", "critic")
    graph.add_edge("critic", "recommend")
    graph.add_edge("recommend", END)
    return graph.compile()


def run_investigation(
    connection,
    branch_id: int,
    period_start: date,
    period_end: date,
    aspect: str | None = None,
    anomaly_id: int | None = None,
) -> dict:
    request = InvestigationRequest(
        branch_id=branch_id,
        period_start=period_start,
        period_end=period_end,
        aspect=aspect,
        anomaly_id=anomaly_id,
    )
    app = build_investigation_graph(connection)
    state = app.invoke(request.model_dump())

    payload = json.dumps(state, ensure_ascii=False, default=str)
    row = (
        connection.execute(
            text(
                "INSERT INTO investigations (branch_id, anomaly_id, query, steps_json, report_md) "
                "VALUES (:branch_id, :anomaly_id, :query, CAST(:steps_json AS jsonb), :report_md) "
                "RETURNING id"
            ),
            {
                "branch_id": request.branch_id,
                "anomaly_id": request.anomaly_id,
                "query": (
                    f"Investigation for branch {request.branch_id} "
                    f"from {request.period_start} to {request.period_end}"
                ),
                "steps_json": payload,
                "report_md": state["report_md"],
            },
        )
        .mappings()
        .one()
    )
    return {**state, "investigation_id": row["id"]}
