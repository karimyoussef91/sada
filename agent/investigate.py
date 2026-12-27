import json
from datetime import date, timedelta
from typing import TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy import text

from agent.llm import create_investigation_llm
from agent.schemas import (
    AspectMetricEvidence,
    BranchComparisonEvidence,
    ChangePointEvidence,
    CompetitorBranchEvidence,
    CriticDecision,
    InvestigationEvidence,
    InvestigationHypothesis,
    InvestigationReport,
    InvestigationRequest,
    KeywordSearchEvidence,
    ReviewQuoteEvidence,
    SourceComparisonEvidence,
    StepTrace,
)
from agent.tools import (
    compare_branches,
    compare_competitor_branches,
    detect_change_point,
    get_aspect_negative_changes,
    get_branch_trend,
    keyword_search_reviews,
    search_reviews,
    source_split,
)
from core.settings import settings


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
    step_trace: list[dict]
    regather_attempts: int
    llm_response: dict | None


def _add_step_trace(state: InvestigationState, step: str, result: dict) -> InvestigationState:
    trace = list(state.get("step_trace") or [])
    max_steps = max(1, settings.investigation_max_steps)
    trace.append(StepTrace(step=step[:80], result=result).model_dump(mode="json"))
    return {**state, "step_trace": trace[-max_steps:]}


def _scope(state: InvestigationState) -> InvestigationState:
    period_end = state["period_end"]
    period_start = state["period_start"]
    scoped = {
        **state,
        "period_start": period_start,
        "period_end": period_end,
        "aspect": state.get("aspect") or "delivery",
        "regather_attempts": 0,
        "llm_response": None,
    }
    return _add_step_trace(
        scoped,
        "scope",
        {"period_start": period_start, "period_end": period_end, "aspect": scoped["aspect"]},
    )


def _quantify(connection, state: InvestigationState) -> InvestigationState:
    current_period_start = state["period_start"] - timedelta(days=state["period_start"].weekday())
    current_period_end = state["period_end"] + timedelta(days=6 - state["period_end"].weekday())
    period_weeks = ((current_period_end - current_period_start).days + 1) // 7
    before_period_end = current_period_start - timedelta(days=1)
    before_period_start = current_period_start - timedelta(weeks=period_weeks)
    aspect = state.get("aspect") or "delivery"
    before_trend = get_branch_trend(
        connection,
        state["branch_id"],
        "negative_ratio",
        before_period_start,
        before_period_end,
        aspect,
    )
    recent_trend = get_branch_trend(
        connection,
        state["branch_id"],
        "negative_ratio",
        current_period_start,
        current_period_end,
        aspect,
    )

    def weighted_metric(trend: dict) -> dict:
        volume = sum(point["volume"] for point in trend["points"])
        weighted_value = sum(point["value"] * point["volume"] for point in trend["points"])
        return {"value": weighted_value / volume if volume else 0.0, "volume": volume}

    quantified = {
        **state,
        "metric_input": {
            "before": weighted_metric(before_trend),
            "recent": weighted_metric(recent_trend),
            "before_period_start": before_period_start,
            "before_period_end": before_period_end,
            "current_period_start": current_period_start,
            "current_period_end": current_period_end,
        },
    }
    return _add_step_trace(
        quantified,
        "quantify",
        {
            "before_volume": weighted_metric(before_trend)["volume"],
            "current_volume": weighted_metric(recent_trend)["volume"],
        },
    )


def _gather(connection, state: InvestigationState) -> InvestigationState:
    aspect = state["aspect"] or "delivery"
    metric_input = state["metric_input"]
    raw_quotes = search_reviews(
        connection,
        state["branch_id"],
        aspect,
        metric_input["current_period_start"],
        metric_input["current_period_end"],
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

    recent = metric_input["recent"]
    before = metric_input["before"]
    recent_share = recent["value"]
    recent_total = recent["volume"]
    before_share = before["value"]
    before_total = before["volume"]

    metrics = []
    if before_total and recent_total:
        metrics.append(
            AspectMetricEvidence(
                evidence_id=(
                    f"metric:{aspect}:{metric_input['current_period_start'].isoformat()}:"
                    f"{metric_input['current_period_end'].isoformat()}"
                ),
                aspect=aspect,
                before_period_start=metric_input["before_period_start"],
                before_period_end=metric_input["before_period_end"],
                current_period_start=metric_input["current_period_start"],
                current_period_end=metric_input["current_period_end"],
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

    aspect_changes = get_aspect_negative_changes(
        connection,
        state["branch_id"],
        metric_input["before_period_start"],
        metric_input["before_period_end"],
        metric_input["current_period_start"],
        metric_input["current_period_end"],
    )
    for change in aspect_changes:
        evidence_id = (
            f"metric:{change['aspect']}:{metric_input['current_period_start'].isoformat()}:"
            f"{metric_input['current_period_end'].isoformat()}"
        )
        if any(item.evidence_id == evidence_id for item in metrics):
            continue
        if change["before_value"] is None or change["current_value"] is None:
            continue
        metrics.append(
            AspectMetricEvidence(
                evidence_id=evidence_id,
                aspect=change["aspect"],
                before_period_start=metric_input["before_period_start"],
                before_period_end=metric_input["before_period_end"],
                current_period_start=metric_input["current_period_start"],
                current_period_end=metric_input["current_period_end"],
                before_negative_ratio=change["before_value"],
                current_negative_ratio=change["current_value"],
                delta=change["delta"],
                before_volume=change["before_volume"],
                current_volume=change["current_volume"],
            )
        )

    for change in sorted(aspect_changes, key=lambda item: item["delta"], reverse=True)[:3]:
        if change["aspect"] == aspect:
            continue
        for quote in search_reviews(
            connection,
            state["branch_id"],
            change["aspect"],
            metric_input["current_period_start"],
            metric_input["current_period_end"],
            2,
        )["evidence"]:
            evidence_id = f"review:{quote['review_id']}:{change['aspect']}"
            if any(item.evidence_id == evidence_id for item in review_quotes):
                continue
            review_quotes.append(
                ReviewQuoteEvidence(
                    evidence_id=evidence_id,
                    review_id=quote["review_id"],
                    source=quote["source"],
                    created_at=quote["created_at"],
                    aspect=change["aspect"],
                    polarity=quote["polarity"],
                    quote=quote["quote"],
                )
            )

    change_point_results = detect_change_point(
        connection,
        state["branch_id"],
        "negative_ratio",
        aspect,
        metric_input["before_period_start"],
        metric_input["current_period_end"],
    )
    change_points = [
        ChangePointEvidence(
            evidence_id=item["evidence_id"],
            metric="negative_ratio",
            aspect=aspect,
            period_start=item["period_start"],
            before_value=item["before_value"],
            after_value=item["after_value"],
            change_magnitude=item["change_magnitude"],
        )
        for item in change_point_results["change_points"][:3]
    ]

    competitor_results = compare_competitor_branches(
        connection,
        state["branch_id"],
        state["period_start"],
        state["period_end"],
    )
    competitor_branches = [
        CompetitorBranchEvidence(**item) for item in competitor_results["branches"]
    ]

    evidence = InvestigationEvidence(
        aspect_metrics=metrics,
        review_quotes=review_quotes,
        source_comparisons=source_comparisons,
        branch_comparisons=branch_comparisons,
        change_points=change_points,
        competitor_branches=competitor_branches,
    )

    hypotheses = _generate_ranked_hypotheses(evidence)
    gathered = {
        **state,
        "evidence": evidence.model_dump(mode="json"),
        "hypotheses": [hypothesis.model_dump(mode="json") for hypothesis in hypotheses],
    }
    return _add_step_trace(
        gathered,
        "gather",
        {
            "metrics": len(metrics),
            "quotes": len(review_quotes),
            "competitors": len(competitor_branches),
            "hypotheses": len(hypotheses),
        },
    )


def _generate_ranked_hypotheses(evidence: InvestigationEvidence) -> list[InvestigationHypothesis]:
    candidates = []
    review_ids_by_aspect: dict[str, list[str]] = {}
    for quote in evidence.review_quotes:
        review_ids_by_aspect.setdefault(quote.aspect, []).append(quote.evidence_id)

    for metric in evidence.aspect_metrics:
        if metric.delta < 0.05:
            continue
        citations = [metric.evidence_id, *review_ids_by_aspect.get(metric.aspect, [])]
        if metric.delta >= 0.15 and metric.current_volume >= 20:
            confidence = "high"
        elif metric.delta >= 0.08 or metric.current_volume >= 10:
            confidence = "medium"
        else:
            confidence = "low"
        candidates.append(
            InvestigationHypothesis(
                hypothesis_id=f"increased-negative-{metric.aspect}",
                aspect=metric.aspect,
                statement=(
                    f"The share of negative {metric.aspect} mentions increased from "
                    f"{metric.before_negative_ratio:.1%} to {metric.current_negative_ratio:.1%} "
                    "across the complete-week comparison windows."
                ),
                evidence_ids=citations,
                confidence=confidence,
            )
        )
    delta_by_aspect = {metric.aspect: metric.delta for metric in evidence.aspect_metrics}
    candidates.sort(
        key=lambda item: (item.confidence == "high", delta_by_aspect.get(item.aspect, 0)),
        reverse=True,
    )
    return candidates[:3]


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
    critic_state = {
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
    return _add_step_trace(
        critic_state,
        "critic",
        {"supported": supported, "evidence_ids": evidence_ids},
    )


def _reason(state: InvestigationState, reasoner=None) -> InvestigationState:
    evidence = InvestigationEvidence.model_validate(state.get("evidence") or {})
    llm = reasoner or create_investigation_llm()
    try:
        response = llm.reason(
            evidence,
            {
                "branch_id": state["branch_id"],
                "period_start": state["period_start"],
                "period_end": state["period_end"],
            },
            state.get("aspect") or "delivery",
            settings.investigation_timeout_seconds,
            settings.investigation_max_tokens,
        )
    except Exception:
        response = None
    if response is not None:
        hypotheses = [item.model_dump(mode="json") for item in response.hypotheses[:3]]
        response_state = {
            **state,
            "hypotheses": hypotheses or state.get("hypotheses") or [],
            "llm_response": response.model_dump(mode="json"),
        }
    else:
        response_state = {**state, "llm_response": None}
    return _add_step_trace(
        response_state,
        "reason",
        {
            "llm_used": response is not None,
            "hypotheses": len(response_state.get("hypotheses") or []),
        },
    )


def _regather(connection, state: InvestigationState) -> InvestigationState:
    attempts = int(state.get("regather_attempts") or 0)
    max_attempts = max(0, settings.investigation_max_regathers)
    if attempts >= max_attempts:
        return _add_step_trace(
            state, "regather", {"attempt": attempts, "added": 0, "bounded": True}
        )

    aspect = state.get("aspect") or "delivery"
    keywords = {
        "delivery": ["توصيل", "تأخر", "سائق", "الدليفري"],
        "taste": ["طعم", "نكهة", "طازج"],
        "price": ["السعر", "غالي", "سعر"],
        "cleanliness": ["نظيف", "وسخ", "نظافة"],
        "service": ["خدمة", "موظف", "عامل"],
        "waiting_time": ["انتظار", "تأخر", "الدقيقة"],
    }.get(aspect, [aspect])
    metric_input = state["metric_input"]
    raw = keyword_search_reviews(
        connection,
        state["branch_id"],
        keywords,
        metric_input["current_period_start"],
        metric_input["current_period_end"],
        5,
    )

    evidence = InvestigationEvidence.model_validate(state.get("evidence") or {})
    keyword_items = list(evidence.keyword_search)
    existing_review_ids = {item.review_id for item in evidence.review_quotes}
    quote_items = list(evidence.review_quotes)
    for item in raw["evidence"]:
        keyword_item = KeywordSearchEvidence(**item)
        if any(existing.evidence_id == keyword_item.evidence_id for existing in keyword_items):
            continue
        keyword_items.append(keyword_item)
        if item["review_id"] not in existing_review_ids:
            quote_items.append(
                ReviewQuoteEvidence(
                    evidence_id=f"review:{item['review_id']}:{aspect}",
                    review_id=item["review_id"],
                    source=item["source"],
                    created_at=item["created_at"],
                    aspect=aspect,
                    polarity="negative",
                    quote=item["quote"],
                )
            )
            existing_review_ids.add(item["review_id"])

    evidence_data = evidence.model_dump(mode="json")
    evidence_data["keyword_search"] = [item.model_dump(mode="json") for item in keyword_items]
    evidence_data["review_quotes"] = [item.model_dump(mode="json") for item in quote_items]
    evidence = InvestigationEvidence.model_validate(evidence_data)
    hypotheses = _generate_ranked_hypotheses(evidence)
    next_state = {
        **state,
        "evidence": evidence.model_dump(mode="json"),
        "hypotheses": [item.model_dump(mode="json") for item in hypotheses],
        "regather_attempts": attempts + 1,
    }
    return _add_step_trace(
        next_state,
        "regather",
        {"attempt": attempts + 1, "added": len(raw["evidence"]), "bounded": False},
    )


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
                f"- {metric.aspect}: {metric.before_period_start} to {metric.before_period_end} "
                f"({metric.before_negative_ratio:.1%}, {metric.before_volume} mentions) → "
                f"{metric.current_period_start} to {metric.current_period_end} "
                f"({metric.current_negative_ratio:.1%}, {metric.current_volume} mentions; "
                f"الدليل: {metric.evidence_id})"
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
    llm_response = state.get("llm_response")
    if supported:
        if llm_response and llm_response.get("summary_ar"):
            summary_ar = llm_response["summary_ar"]
        else:
            summary_ar = (
                "تشير البيانات إلى ارتفاع الشكاوى السلبية عن الجانب المحدد، مع اقتباسات مؤيدة."
            )
        recommendation = (
            llm_response.get("recommendation_ar")
            if llm_response and llm_response.get("recommendation_ar")
            else f"راجع أداء العملية المرتبطة بموضوع {aspect} وتحقق من السبب التشغيلي."
        )
        follow_up = (
            llm_response.get("follow_up_kpi")
            if llm_response and llm_response.get("follow_up_kpi")
            else f"نسبة الشكاوى السلبية عن {aspect} أسبوعياً"
        )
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
    recommended = {
        **state,
        "report": report.model_dump(mode="json"),
        "report_md": _render_report(report),
    }
    return _add_step_trace(
        recommended,
        "recommend",
        {
            "status": report.status,
            "hypotheses": len(report.hypotheses),
            "regathers": state.get("regather_attempts", 0),
        },
    )


def build_investigation_graph(connection, reasoner=None):
    graph = StateGraph(InvestigationState)
    graph.add_node("scope", _scope)
    graph.add_node("quantify", lambda state: _quantify(connection, state))
    graph.add_node("gather", lambda state: _gather(connection, state))
    graph.add_node("reason", lambda state: _reason(state, reasoner))
    graph.add_node("critic", _critic)
    graph.add_node("regather", lambda state: _regather(connection, state))
    graph.add_node("recommend", _recommend)

    def after_critic(state: InvestigationState) -> str:
        critic = CriticDecision.model_validate(state["critic"])
        attempts = int(state.get("regather_attempts") or 0)
        if not critic.supported and attempts < settings.investigation_max_regathers:
            return "regather"
        return "recommend"

    graph.set_entry_point("scope")
    graph.add_edge("scope", "quantify")
    graph.add_edge("quantify", "gather")
    graph.add_edge("gather", "reason")
    graph.add_edge("reason", "critic")
    graph.add_conditional_edges("critic", after_critic)
    graph.add_edge("regather", "critic")
    graph.add_edge("recommend", END)
    return graph.compile()


def run_investigation(
    connection,
    branch_id: int,
    period_start: date,
    period_end: date,
    aspect: str | None = None,
    anomaly_id: int | None = None,
    reasoner=None,
    *,
    refresh: bool = False,
) -> dict:
    request = InvestigationRequest(
        branch_id=branch_id,
        period_start=period_start,
        period_end=period_end,
        aspect=aspect,
        anomaly_id=anomaly_id,
    )
    if request.anomaly_id is not None:
        anomaly_branch = connection.execute(
            text("SELECT branch_id FROM anomalies WHERE id = :id FOR UPDATE"),
            {"id": request.anomaly_id},
        ).scalar_one_or_none()
        if anomaly_branch is None or anomaly_branch != request.branch_id:
            raise ValueError("Anomaly does not belong to the requested branch")
        existing = (
            connection.execute(
                text(
                    "SELECT id, report_md, steps_json FROM investigations "
                    "WHERE anomaly_id = :anomaly_id ORDER BY id DESC LIMIT 1"
                ),
                {"anomaly_id": request.anomaly_id},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None and not refresh:
            return {
                "investigation_id": existing["id"],
                "report_md": existing["report_md"],
                "state": existing["steps_json"] or {},
                "duplicate": True,
            }
    app = build_investigation_graph(connection, reasoner)
    state = app.invoke(request.model_dump())

    if request.anomaly_id is not None:
        connection.execute(
            text(
                "UPDATE anomalies SET status = 'investigating' "
                "WHERE id = :anomaly_id AND branch_id = :branch_id"
            ),
            {"anomaly_id": request.anomaly_id, "branch_id": request.branch_id},
        )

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
