import json
from datetime import date, timedelta
from typing import TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy import text

from agent.tools import aspect_breakdown, compare_branches, search_reviews, source_split


class InvestigationState(TypedDict, total=False):
    branch_id: int
    period_start: date
    period_end: date
    aspect: str | None
    evidence: dict
    hypotheses: list[dict]
    critic: dict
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
    breakdown = aspect_breakdown(
        connection,
        state["branch_id"],
        state["period_start"] - timedelta(days=28),
        state["period_end"] - timedelta(days=28),
    )
    recent = aspect_breakdown(
        connection, state["branch_id"], state["period_start"], state["period_end"]
    )
    return {
        **state,
        "evidence": {"before": breakdown, "recent": recent, "sources": {}},
    }


def _gather(connection, state: InvestigationState) -> InvestigationState:
    aspect = state["aspect"] or "delivery"
    evidence = dict(state.get("evidence") or {})
    evidence["quotes"] = search_reviews(
        connection,
        state["branch_id"],
        aspect,
        state["period_start"],
        state["period_end"],
        5,
    )
    evidence["sources"] = source_split(
        connection,
        state["branch_id"],
        state["period_start"],
        state["period_end"],
    )
    evidence["branches"] = compare_branches(
        connection,
        state["branch_id"],
        state["period_start"],
        state["period_end"],
    )

    recent = evidence["recent"].get(aspect, {})
    before = evidence["before"].get(aspect, {})
    recent_negative = recent.get("negative", 0)
    recent_total = sum(recent.values())
    before_negative = before.get("negative", 0)
    before_total = sum(before.values())
    recent_share = recent_negative / recent_total if recent_total else 0.0
    before_share = before_negative / before_total if before_total else 0.0

    hypotheses = [
        {
            "aspect": aspect,
            "before_negative_share": round(before_share, 3),
            "recent_negative_share": round(recent_share, 3),
            "delta": round(recent_share - before_share, 3),
            "evidence_count": len(evidence["quotes"]["evidence"]),
        }
    ]
    return {**state, "evidence": evidence, "hypotheses": hypotheses}


def _critic(state: InvestigationState) -> InvestigationState:
    hypothesis = (state.get("hypotheses") or [{}])[0]
    evidence_count = hypothesis.get("evidence_count", 0)
    delta = hypothesis.get("delta", 0.0)
    supported = evidence_count > 0 and abs(delta) >= 0.05
    return {
        **state,
        "critic": {
            "supported": supported,
            "reason": "Evidence includes matching negative quotes and a measurable aspect change."
            if supported
            else "Insufficient evidence: no matching negative quotes or no meaningful aspect change.",
        },
    }


def _recommend(state: InvestigationState) -> InvestigationState:
    hypothesis = (state.get("hypotheses") or [{}])[0]
    critic = state.get("critic") or {}
    quotes = (state.get("evidence") or {}).get("quotes", {}).get("evidence", [])
    if not critic.get("supported"):
        report = (
            "## نتيجة التحقيق\n\n"
            "لا توجد أدلة كافية لإسناد سبب محدد للتراجع. لا يُنصح بافتراض سبب.\n"
            "\n**المؤشر المقترح:** زيادة بيانات العملاء وزيادة فترة المقارنة."
        )
    else:
        aspect = hypothesis["aspect"]
        quote_lines = "\n".join(
            f'- "{quote["text"]}" ({quote["source"]}, {quote["review_id"]})' for quote in quotes[:3]
        )
        report = (
            "## النتيجة الرئيسية\n\n"
            f"الجانب الأكثر تغيراً: {aspect}. ارتفع حصة الشكاوى السلبية من "
            f"{hypothesis['before_negative_share']:.1%} إلى {hypothesis['recent_negative_share']:.1%}.\n\n"
            "### الأدلة\n"
            f"{quote_lines or 'لا توجد اقتباسات مطابقة.'}\n\n"
            "### الإجراء المقترح\n"
            f"راجع عمليات الأداء المرتبط بموضوع {aspect}، وتتبع انحسار الشكاوى السلبية أسبوعياً."
        )
    return {**state, "report_md": report}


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
    app = build_investigation_graph(connection)
    state = app.invoke(
        {
            "branch_id": branch_id,
            "period_start": period_start,
            "period_end": period_end,
            "aspect": aspect,
        }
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
                "branch_id": branch_id,
                "anomaly_id": anomaly_id,
                "query": f"Investigation for branch {branch_id} from {period_start} to {period_end}",
                "steps_json": payload,
                "report_md": state["report_md"],
            },
        )
        .mappings()
        .one()
    )
    return {**state, "investigation_id": row["id"]}
