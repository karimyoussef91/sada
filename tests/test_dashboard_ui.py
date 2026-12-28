from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import httpx
from streamlit.testing.v1 import AppTest

from ui.dashboard_helpers import build_branch_overview_rows


def test_branch_overview_formats_top_topics_and_alert_counts():
    rows = build_branch_overview_rows(
        [
            {
                "brand": "Sada Foods",
                "branch": "Downtown",
                "city": "Cairo",
                "latest_rating": 3.8,
                "rating_volume": 42,
                "top_negative_aspects": [
                    {"aspect": "delivery", "negative_ratio": 0.375, "volume": 16},
                    {"aspect": "taste", "negative_ratio": 0.2, "volume": 10},
                ],
                "active_alert_count": 1,
            }
        ]
    )
    assert rows == [
        {
            "Branch": "Sada Foods · Downtown (Cairo)",
            "Latest rating": 3.8,
            "Rated reviews": 42,
            "Top negative aspects": "delivery (38%), taste (20%)",
            "Active alerts": 1,
        }
    ]


def test_branch_overview_keeps_missing_values_distinct():
    rows = build_branch_overview_rows([{"brand": "Sada Foods", "branch": "New", "city": "Riyadh"}])
    assert rows[0]["Latest rating"] is None
    assert rows[0]["Rated reviews"] == 0
    assert rows[0]["Top negative aspects"] == "No aspect data"
    assert rows[0]["Active alerts"] == 0


def test_dashboard_filters_branches_by_selected_brand():
    branches = [
        {
            "brand": brand,
            "branch": name,
            "city": "Cairo",
            "branch_id": branch_id,
            "latest_rating": 4.0,
            "rating_volume": 3,
            "top_negative_aspects": [],
            "active_alert_count": 0,
        }
        for brand, name, branch_id in (("Alpha", "One", 1), ("Beta", "Two", 2))
    ]

    class Response:
        def __init__(self, items):
            self.items = items

        def raise_for_status(self):
            pass

        def json(self):
            return {"items": self.items}

    def fake_get(url, **kwargs):
        if url.endswith("/dashboard/branches"):
            return Response(branches)
        if url.endswith("/brands"):
            return Response([{"name": "Alpha"}, {"name": "Beta"}, {"name": "Empty"}])
        return Response([])

    with patch("httpx.get", side_effect=fake_get):
        app = AppTest.from_file("../ui/streamlit_app.py").run()
        assert not app.exception
        assert app.selectbox(key="brand_filter").value == "Alpha"
        assert any("Alpha · One (Cairo)" in item.value for item in app.markdown)
        assert not any("Beta · Two (Cairo)" in item.value for item in app.markdown)
        app.selectbox(key="brand_filter").select("Beta").run()
        assert not app.exception
        assert any("Beta · Two (Cairo)" in item.value for item in app.markdown)
        assert not any("Alpha · One (Cairo)" in item.value for item in app.markdown)
        assert app.selectbox(key="branch_detail").value["branch_id"] == 2
        app.selectbox(key="brand_filter").select("Empty").run()
        assert not app.exception
        assert any("No branches" in item.value for item in app.info)


def test_dashboard_opens_investigation_for_selected_alert():
    week_start = datetime.now(UTC).date()
    week_start -= timedelta(days=week_start.weekday())
    branch = {
        "brand": "Alpha",
        "branch": "One",
        "city": "Cairo",
        "branch_id": 1,
        "latest_rating": 3.5,
        "rating_volume": 10,
        "top_negative_aspects": [],
        "active_alert_count": 1,
    }
    alert = {
        "id": 7,
        "period_start": f"{week_start.isoformat()}T00:00:00Z",
        "current_value": 3.5,
        "baseline_value": 4.5,
        "z_score": -3.0,
        "status": "open",
        "qualification_state": "active",
    }

    class Response:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    def fake_get(url, **kwargs):
        if url.endswith("/brands"):
            return Response({"items": [{"name": "Alpha"}]})
        if url.endswith("/dashboard/branches"):
            return Response({"items": [branch]})
        if "/alerts" in url:
            return Response({"items": [alert]})
        return Response({"items": []})

    with (
        patch("httpx.get", side_effect=fake_get),
        patch("httpx.post", return_value=Response({"investigation_id": 31})) as post,
        patch("streamlit.switch_page") as switch_page,
    ):
        app = AppTest.from_file("../ui/streamlit_app.py").run()
        assert not app.exception
        app.button(key="investigate_alert").click().run()
        assert not app.exception
        post.assert_called_once()
        assert post.call_args.kwargs["json"] == {
            "branch_id": 1,
            "anomaly_id": 7,
            "refresh": False,
        }
        assert app.session_state["investigation_id"] == 31
        switch_page.assert_called_once()


def test_dashboard_regenerates_selected_alert_investigation():
    week_start = datetime.now(UTC).date()
    week_start -= timedelta(days=week_start.weekday())
    branch = {
        "brand": "Alpha",
        "branch": "One",
        "city": "Cairo",
        "branch_id": 1,
        "latest_rating": 3.5,
        "rating_volume": 10,
        "top_negative_aspects": [],
        "active_alert_count": 1,
    }
    alert = {
        "id": 7,
        "period_start": f"{week_start.isoformat()}T00:00:00Z",
        "current_value": 3.5,
        "baseline_value": 4.5,
        "z_score": -3.0,
        "status": "open",
        "qualification_state": "active",
    }

    class Response:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    def fake_get(url, **kwargs):
        if url.endswith("/brands"):
            return Response({"items": [{"name": "Alpha"}]})
        if url.endswith("/dashboard/branches"):
            return Response({"items": [branch]})
        if "/alerts" in url:
            return Response({"items": [alert]})
        return Response({"items": []})

    with (
        patch("httpx.get", side_effect=fake_get),
        patch("httpx.post", return_value=Response({"investigation_id": 32})) as post,
        patch("streamlit.switch_page") as switch_page,
    ):
        app = AppTest.from_file("../ui/streamlit_app.py").run()
        assert not app.exception
        app.button(key="refresh_investigation").click().run()
        assert not app.exception
        post.assert_called_once()
        assert post.call_args.kwargs["json"] == {
            "branch_id": 1,
            "anomaly_id": 7,
            "refresh": True,
        }
        assert app.session_state["investigation_id"] == 32
        switch_page.assert_called_once()


def test_investigation_report_page_displays_persisted_report():
    response = httpx.Response(
        200,
        json={
            "investigation_id": 31,
            "status": "completed",
            "report_md": "## نتيجة التحقيق\n\nلا توجد أدلة كافية.",
            "step_trace": [{"step": "critic", "result": {"supported": False}}],
        },
        request=httpx.Request("GET", "http://localhost/investigations/31"),
    )
    with patch("httpx.get", return_value=response):
        app = AppTest.from_file("../ui/pages/2_Investigation_Report.py")
        app.session_state["investigation_id"] = 31
        app.run()
    assert not app.exception
    assert any("لا توجد أدلة كافية" in item.value for item in app.markdown)
    assert app.download_button


def test_investigation_report_page_handles_missing_report():
    response = httpx.Response(
        404,
        request=httpx.Request("GET", "http://localhost/investigations/31"),
    )
    with patch("httpx.get", return_value=response):
        app = AppTest.from_file("../ui/pages/2_Investigation_Report.py")
        app.session_state["investigation_id"] = 31
        app.run()
    assert not app.exception
    assert any("Investigation not found" in item.value for item in app.error)
