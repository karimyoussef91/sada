def build_branch_overview_rows(branches: list[dict]) -> list[dict]:
    rows = []
    for branch in branches:
        topics = ", ".join(
            f"{item['aspect']} ({item['negative_ratio']:.0%})"
            for item in branch.get("top_negative_aspects", [])
        )
        rows.append(
            {
                "Branch": f"{branch['brand']} · {branch['branch']} ({branch['city']})",
                "Latest rating": branch.get("latest_rating"),
                "Rated reviews": branch.get("rating_volume", 0),
                "Top negative aspects": topics or "No aspect data",
                "Active alerts": branch.get("active_alert_count", 0),
            }
        )
    return rows
