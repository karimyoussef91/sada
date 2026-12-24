from unittest.mock import patch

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
