import os

import httpx
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.set_page_config(page_title="Sada", layout="wide")
st.title("Sada: Arabic review analyzer")

try:
    health = httpx.get(f"{API_URL}/health", timeout=3).json()
    st.success(f"API status: {health['status']}")
    st.json(health)
except Exception as exc:
    st.error(f"API not reachable at {API_URL}: {exc}")
