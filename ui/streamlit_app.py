import os
from datetime import date, timedelta
from pathlib import Path

import httpx
import plotly.graph_objects as go
import streamlit as st

from ui.dashboard_helpers import build_branch_overview_rows

API_URL = os.getenv("API_URL", "http://localhost:8000")
ASPECTS = ["taste", "price", "delivery", "cleanliness", "service", "waiting_time"]
CHART_COLORS = {"rating": "#11766F", "negative": "#CC5C4E"}


def style_trend_figure(figure, color: str, y_title: str, y_range: list[int]) -> None:
    figure.update_layout(
        template="plotly_white",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": "Arial, sans-serif", "color": "#243431", "size": 13},
        height=340,
        margin={"l": 16, "r": 16, "t": 20, "b": 12},
        hovermode="x unified",
        showlegend=False,
        hoverlabel={"bgcolor": "#FFFFFF", "bordercolor": color, "font": {"color": "#243431"}},
        xaxis={
            "title": "Week",
            "showgrid": False,
            "zeroline": False,
            "tickformat": "%b %d",
        },
        yaxis={
            "title": y_title,
            "range": y_range,
            "gridcolor": "#DCE6E2",
            "zeroline": False,
        },
    )


st.set_page_config(page_title="Sada", layout="wide")
dashboard_page = st.Page(lambda: None, title="Sada dashboard", default=True)
operations_page = st.Page("pages/1_Review_Operations.py", title="Review Operations")
report_page = st.Page("pages/2_Investigation_Report.py", title="Investigation report")
selected_page = st.navigation([dashboard_page, operations_page, report_page])
selected_page.run()
if selected_page.url_path != dashboard_page.url_path:
    st.stop()

header_logo, header_title = st.columns([1, 4])
header_logo.image(
    str(Path(__file__).resolve().parents[1] / "assets" / "logos" / "sada-logo-sources.png"),
    width=180,
)
header_title.title("Branches")
header_title.caption("Weekly ratings, customer topics, and active alerts")

today = date.today()
with st.sidebar:
    st.subheader("Filters")
    date_range = st.date_input(
        "Review week range",
        value=(today - timedelta(days=83), today),
        max_value=today,
    )

if not isinstance(date_range, tuple) or len(date_range) != 2:
    st.info("Choose both a start and end date to view branch performance.")
    st.stop()

start_date, end_date = date_range
if end_date < start_date:
    st.error("End date must be on or after start date.")
    st.stop()

try:
    brands_response = httpx.get(f"{API_URL}/brands", timeout=20)
    brands_response.raise_for_status()
    response = httpx.get(
        f"{API_URL}/dashboard/branches",
        params={"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        timeout=20,
    )
    response.raise_for_status()
    dashboard = response.json()
except httpx.HTTPError as exc:
    st.error(f"Dashboard data is unavailable: {exc}")
    st.stop()

brands = sorted((brand["name"] for brand in brands_response.json()["items"]), key=str.casefold)
if not brands:
    st.info("No brands are available yet. Add a business from Review Operations.")
    st.stop()

with st.sidebar:
    selected_brand = st.selectbox("Brand", brands, key="brand_filter")
branches = [branch for branch in dashboard["items"] if branch["brand"] == selected_brand]
if not branches:
    st.info("No branches are available for this brand. Add one from Review Operations.")
    st.stop()

rating_values = [item["latest_rating"] for item in branches if item["latest_rating"] is not None]
active_alerts = sum(item["active_alert_count"] for item in branches)
average_latest_rating = sum(rating_values) / len(rating_values) if rating_values else None
summary_columns = st.columns(3)
summary_columns[0].metric("Branches", len(branches))
summary_columns[1].metric(
    "Mean latest branch rating",
    f"{average_latest_rating:.2f} / 5" if average_latest_rating is not None else "No data",
)
summary_columns[2].metric("Active alerts", active_alerts)

st.subheader("Branch overview")
st.dataframe(
    build_branch_overview_rows(branches),
    hide_index=True,
    width="stretch",
    column_config={
        "Latest rating": st.column_config.NumberColumn(format="%.2f / 5"),
        "Rated reviews": st.column_config.NumberColumn(format="%d"),
        "Active alerts": st.column_config.NumberColumn(format="%d"),
    },
)

st.subheader("Branch detail")
selected = st.selectbox(
    "Branch detail",
    branches,
    format_func=lambda item: f"{item['brand']} · {item['branch']} ({item['city']})",
    key="branch_detail",
)
detail_columns = st.columns(3)
detail_columns[0].metric(
    "Latest rating",
    f"{selected['latest_rating']:.2f} / 5" if selected["latest_rating"] is not None else "No data",
)
detail_columns[1].metric("Rated reviews", selected["rating_volume"])
detail_columns[2].metric("Active alerts", selected["active_alert_count"])

try:
    rating_response = httpx.get(
        f"{API_URL}/branches/{selected['branch_id']}/metrics",
        params={
            "metric": "avg_rating",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "limit": 100,
        },
        timeout=15,
    )
    rating_response.raise_for_status()
    aspect = st.selectbox("Aspect", ASPECTS)
    aspect_response = httpx.get(
        f"{API_URL}/branches/{selected['branch_id']}/metrics",
        params={
            "metric": "negative_ratio",
            "aspect": aspect,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "limit": 100,
        },
        timeout=15,
    )
    aspect_response.raise_for_status()
    alerts_response = httpx.get(
        f"{API_URL}/branches/{selected['branch_id']}/alerts?limit=100",
        timeout=15,
    )
    alerts_response.raise_for_status()
except httpx.HTTPError as exc:
    st.error(f"Could not load branch details: {exc}")
else:
    rating_points = rating_response.json()["items"]
    aspect_points = aspect_response.json()["items"]
    rating_tab, aspect_tab, alert_tab = st.tabs(["Rating trend", "Aspect complaints", "Alerts"])
    with rating_tab:
        observed = [point for point in rating_points if point["value"] is not None]
        if observed:
            figure = go.Figure(
                go.Scatter(
                    x=[point["period_start"] for point in rating_points],
                    y=[point["value"] for point in rating_points],
                    customdata=[point["volume"] for point in rating_points],
                    mode="lines+markers",
                    name="Average rating",
                    line={"color": CHART_COLORS["rating"], "width": 3},
                    marker={
                        "size": 8,
                        "color": CHART_COLORS["rating"],
                        "line": {"color": "#FFFFFF", "width": 2},
                    },
                    fill="tozeroy",
                    fillcolor="rgba(17, 118, 111, 0.12)",
                    connectgaps=False,
                    hovertemplate=(
                        "Week %{x}<br>Rating %{y:.2f}<br>Rated reviews %{customdata}<extra></extra>"
                    ),
                )
            )
            style_trend_figure(figure, CHART_COLORS["rating"], "Stars", [1, 5])
            st.plotly_chart(figure, width="stretch")
        else:
            st.info("No rating metrics exist for this branch and date range.")
    with aspect_tab:
        observed = [point for point in aspect_points if point["value"] is not None]
        if observed:
            figure = go.Figure(
                go.Scatter(
                    x=[point["period_start"] for point in aspect_points],
                    y=[point["value"] for point in aspect_points],
                    customdata=[point["volume"] for point in aspect_points],
                    mode="lines+markers",
                    name="Negative share",
                    line={"color": CHART_COLORS["negative"], "width": 3},
                    marker={
                        "size": 8,
                        "color": CHART_COLORS["negative"],
                        "line": {"color": "#FFFFFF", "width": 2},
                    },
                    fill="tozeroy",
                    fillcolor="rgba(204, 92, 78, 0.12)",
                    connectgaps=False,
                    hovertemplate=(
                        "Week %{x}<br>Negative share %{y:.1%}<br>Mentions "
                        "%{customdata}<extra></extra>"
                    ),
                )
            )
            style_trend_figure(figure, CHART_COLORS["negative"], "Negative share", [0, 1])
            st.plotly_chart(figure, width="stretch")
        else:
            st.info(f"No {aspect} metrics exist for this branch and date range.")
    with alert_tab:
        first_week = start_date - timedelta(days=start_date.weekday())
        last_week = end_date - timedelta(days=end_date.weekday())
        alerts = [
            item
            for item in alerts_response.json()["items"]
            if item["qualification_state"] == "active"
            and item["status"] in {"open", "investigating"}
            and first_week <= date.fromisoformat(item["period_start"][:10]) <= last_week
        ]
        if alerts:
            st.dataframe(
                [
                    {
                        "Week": item["period_start"],
                        "Current rating": item["current_value"],
                        "Baseline": item["baseline_value"],
                        "Z-score": item["z_score"],
                        "Status": item["status"],
                        "Qualification": item["qualification_state"],
                    }
                    for item in alerts
                ],
                hide_index=True,
                width="stretch",
            )
            alert = st.selectbox(
                "Alert",
                alerts,
                format_func=lambda item: (
                    f"{item['period_start'][:10]} · {item['current_value']:.2f} / 5"
                ),
                key="selected_alert",
            )
            open_column, refresh_column = st.columns(2)
            open_clicked = open_column.button("Open investigation", key="investigate_alert")
            refresh_clicked = refresh_column.button(
                "Regenerate investigation", key="refresh_investigation"
            )
            st.caption(
                "Regeneration may send evidence to the configured LLM provider and incur charges."
            )
            if open_clicked or refresh_clicked:
                try:
                    with st.spinner("Running investigation..."):
                        investigation_response = httpx.post(
                            f"{API_URL}/investigations",
                            json={
                                "branch_id": selected["branch_id"],
                                "anomaly_id": alert["id"],
                                "refresh": refresh_clicked,
                            },
                            timeout=120,
                        )
                        investigation_response.raise_for_status()
                    st.session_state["investigation_id"] = investigation_response.json()[
                        "investigation_id"
                    ]
                    st.switch_page(report_page)
                except httpx.HTTPError as exc:
                    st.error(f"Could not open investigation: {exc}")
        else:
            st.info("No active rating-drop alerts for this branch.")
