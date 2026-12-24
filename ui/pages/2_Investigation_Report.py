import os

import httpx
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.title("Investigation report")

with st.form("load_investigation"):
    investigation_id = st.number_input(
        "Investigation ID",
        min_value=1,
        value=int(st.session_state.get("investigation_id", 1)),
        step=1,
    )
    load_report = st.form_submit_button("Load report")

if load_report:
    st.session_state["investigation_id"] = int(investigation_id)

if "investigation_id" not in st.session_state:
    st.info("Select an alert from the dashboard or enter an investigation ID.")
    st.stop()

try:
    with st.spinner("Loading report..."):
        response = httpx.get(
            f"{API_URL}/investigations/{st.session_state['investigation_id']}", timeout=20
        )
        response.raise_for_status()
        investigation = response.json()
except httpx.HTTPStatusError as exc:
    if exc.response.status_code == 404:
        st.error("Investigation not found.")
    else:
        st.error(f"Could not load investigation: {exc}")
except httpx.HTTPError as exc:
    st.error(f"Could not load investigation: {exc}")
else:
    st.caption(f"Investigation {investigation['investigation_id']} · {investigation['status']}")
    st.markdown(investigation["report_md"])
    st.download_button(
        "Download report",
        data=investigation["report_md"],
        file_name=f"investigation-{investigation['investigation_id']}.md",
        mime="text/markdown",
    )
    with st.expander("Investigation steps"):
        if investigation["step_trace"]:
            st.json(investigation["step_trace"])
        else:
            st.info("No steps recorded.")
