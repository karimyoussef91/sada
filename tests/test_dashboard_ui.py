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
