import json
import os

import httpx
import streamlit as st

from ui.import_helpers import (
    collect_google_maps_reviews,
    create_branch,
    create_brand,
    get_branches,
    get_brands,
    upload_review_file,
)

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.set_page_config(page_title="Sada", layout="wide")
st.title("Sada: Arabic review analyzer")

try:
    health = httpx.get(f"{API_URL}/health", timeout=3).json()
    st.success(f"API status: {health['status']}")
except Exception as exc:
    st.error(f"API not reachable at {API_URL}: {exc}")

st.header("Businesses and branches")
try:
    brands = get_brands(API_URL)
except httpx.HTTPError as exc:
    brands = []
    st.error(f"Could not load businesses: {exc}")

with st.expander("Create a business or branch"):
    with st.form("create-brand"):
        brand_name = st.text_input("Business name")
        is_competitor = st.checkbox("Competitor")
        create_brand_submitted = st.form_submit_button("Create business")

    if create_brand_submitted:
        if not brand_name.strip():
            st.warning("Enter a business name.")
        else:
            try:
                create_brand(API_URL, name=brand_name.strip(), is_competitor=is_competitor)
            except httpx.HTTPStatusError as exc:
                detail = exc.response.json().get("detail", "Could not create business")
                st.error(str(detail))
            except httpx.HTTPError as exc:
                st.error(f"Could not reach the API: {exc}")
            else:
                st.success("Business created")
                st.rerun()

    if brands:
        with st.form("create-branch"):
            brand = st.selectbox(
                "Business",
                brands,
                format_func=lambda item: item["name"],
            )
            branch_name = st.text_input("Branch name")
            branch_city = st.text_input("City")
            create_branch_submitted = st.form_submit_button("Create branch")

        if create_branch_submitted:
            if not branch_name.strip() or not branch_city.strip():
                st.warning("Enter a branch name and city.")
            else:
                try:
                    create_branch(
                        API_URL,
                        brand_id=brand["id"],
                        name=branch_name.strip(),
                        city=branch_city.strip(),
                    )
                except httpx.HTTPStatusError as exc:
                    detail = exc.response.json().get("detail", "Could not create branch")
                    st.error(str(detail))
                except httpx.HTTPError as exc:
                    st.error(f"Could not reach the API: {exc}")
                else:
                    st.success("Branch created")
                    st.rerun()
    else:
        st.info("Create a business before adding a branch.")

st.header("Google Maps reviews")
try:
    branches = get_branches(API_URL)
except httpx.HTTPError as exc:
    branches = []
    st.error(f"Could not load branches: {exc}")

if not branches:
    st.info("Create a branch before collecting reviews.")
else:
    with st.form("google-maps-collection"):
        branch = st.selectbox(
            "Sada branch",
            branches,
            format_func=lambda item: f"{item['brand']} · {item['name']} ({item['city']})",
        )
        place_id = st.text_input("Google Place ID")
        max_pages = st.slider(
            "Review pages",
            min_value=1,
            max_value=5,
            value=1,
            help="Each page can return up to 60 reviews. Each page uses a provider request.",
        )
        collect_submitted = st.form_submit_button("Collect Google Maps reviews")

    if collect_submitted:
        if not place_id.strip():
            st.warning("Enter a Google Place ID.")
        else:
            try:
                result = collect_google_maps_reviews(
                    API_URL,
                    branch_id=branch["id"],
                    place_id=place_id.strip(),
                    max_pages=max_pages,
                )
            except httpx.HTTPStatusError as exc:
                detail = exc.response.json().get("detail", "Collection failed")
                st.error(str(detail))
            except httpx.HTTPError as exc:
                st.error(f"Could not reach the API: {exc}")
            else:
                st.success("Google Maps collection completed")
                st.json(result)

st.header("Import reviews")
with st.form("review-import"):
    uploaded_file = st.file_uploader("CSV or Excel file", type=["csv", "xlsx"])
    branch_id = st.number_input("Branch ID", min_value=1, step=1)
    source = st.text_input("Source", value="csv")
    sheet = st.text_input("Excel sheet (optional)", value="")
    default_mapping = {
        "text": "review",
        "created_at": "date",
        "rating": "rating",
        "external_id": "external_id",
    }
    mapping_text = st.text_area(
        "Column mapping JSON",
        value=json.dumps(default_mapping, ensure_ascii=False),
        help="Maps Sada fields to columns in the uploaded file.",
    )
    submitted = st.form_submit_button("Import reviews")

if submitted:
    if uploaded_file is None:
        st.warning("Choose a CSV or XLSX file first.")
    elif branch_id < 1:
        st.error("Branch ID must be at least 1.")
    else:
        try:
            column_mapping = json.loads(mapping_text or "{}")
            if not isinstance(column_mapping, dict):
                raise ValueError("Column mapping must be a JSON object")
            result = upload_review_file(
                API_URL,
                filename=uploaded_file.name,
                content=uploaded_file.getvalue(),
                branch_id=int(branch_id),
                source=source.strip(),
                column_mapping=column_mapping,
                sheet=sheet.strip() or None,
            )
        except (json.JSONDecodeError, ValueError) as exc:
            st.error(f"Invalid column mapping: {exc}")
        except httpx.HTTPStatusError as exc:
            detail = exc.response.json().get("detail", "Import failed")
            st.error(str(detail))
        except httpx.HTTPError as exc:
            st.error(f"Could not reach the API: {exc}")
        else:
            st.success("Review import completed")
            st.json(result)
