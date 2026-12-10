"""Run from root: python -m streamlit run ui/app.py --server.address localhost."""

import base64
import json
from pathlib import Path

import httpx
import streamlit as st
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import CredentialUnavailableError

from api.config import ConfigurationError, hosted, load_environment
from ui import client

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"


def schema_input(key: str) -> str:
    choices = sorted(path.name for path in SCHEMAS.glob("*.json"))
    selected = st.selectbox("Neutral schema", choices, key=f"{key}-schema-choice")
    uploaded = st.file_uploader("Or upload a JSON Schema", type=["json"], key=f"{key}-schema-file")
    initial = (SCHEMAS / selected).read_text(encoding="utf-8")
    if uploaded is not None:
        if uploaded.size > 65536:
            st.error("Schema must not exceed 65536 bytes.")
            st.stop()
        try:
            initial = uploaded.getvalue().decode("utf-8")
        except UnicodeDecodeError:
            st.error("Schema must be UTF-8.")
            st.stop()
    return st.text_area("Target JSON Schema (Draft 7)", value=initial, height=260, key=f"{key}-{selected}")


def show_result(result: dict, key: str):
    if result.get("success") is False or result.get("status") == "error":
        st.error(result.get("error", "Processing failed"))
        return
    if "text" in result:
        st.text_area("OCR text", result["text"], height=350, key=f"{key}-text")
    data = result.get("data", result)
    st.json(data, expanded=True)
    st.download_button(
        "Download JSON", json.dumps(data, indent=2), file_name="extraction.json",
        mime="application/json", key=f"{key}-download",
    )


def main():
    st.set_page_config(page_title="Quote Intake Tester", layout="wide")
    st.title("Quote Intake Tester")
    load_environment()
    mode = "managed identity" if hosted() else "Azure CLI identity from az login --tenant <tenant-id>"
    st.warning(
        f"Development tester — calls use the signed-in Streamlit SERVER identity ({mode}). "
        "This is NOT per-browser user authentication. Anyone with access to this UI can use that identity. "
        "Keep local-only by default; do not expose it publicly without an independently secured access layer."
    )
    st.caption(f"API: {client.get_api_url()} • Bearer tokens only • Transient processing, no application document archive.")
    claims, extraction, native, ocr = st.tabs(
        ["Claims Processing", "Document Extraction", "Structured OCR", "OCR Text"]
    )
    with claims:
        files = st.file_uploader("Claim documents (max 20, 50 MiB each)", ["pdf", "jpg", "jpeg", "png"], True, key="claims-files")
        if st.button("Process claims", disabled=not files):
            st.session_state["claims-result"] = client.process_claim(files)
        if "claims-result" in st.session_state:
            show_result(st.session_state["claims-result"], "claims")
    with extraction:
        files = st.file_uploader("Documents", ["pdf", "jpg", "jpeg", "png"], True, key="extract-files")
        schema = schema_input("extract")
        if st.button("Extract with schema", disabled=not files):
            st.session_state["extract-result"] = client.extract(files, schema)
        if "extract-result" in st.session_state:
            show_result(st.session_state["extract-result"], "extract")
    with native:
        file = st.file_uploader("One document", ["pdf", "jpg", "jpeg", "png"], key="native-file")
        schema = schema_input("native")
        if st.button("Run structured OCR", disabled=file is None):
            st.session_state["native-result"] = client.native_extract(file, schema)
        if "native-result" in st.session_state:
            show_result(st.session_state["native-result"], "native")
    with ocr:
        file = st.file_uploader("One document for text", ["pdf", "jpg", "jpeg", "png"], key="ocr-file")
        if st.button("Run OCR", disabled=file is None):
            st.session_state["ocr-result"] = client.request("/tools/ocr", json={
                "document_base64": base64.b64encode(file.getvalue()).decode("ascii"),
                "filename": file.name,
            })
        if "ocr-result" in st.session_state:
            show_result(st.session_state["ocr-result"], "ocr")


if __name__ == "__main__":
    try:
        main()
    except (ConfigurationError, ClientAuthenticationError, CredentialUnavailableError):
        st.error("Identity/configuration unavailable. Check nonsecret configuration, tenant-specific az login and app-role/scope assignment.")
    except httpx.RequestError:
        st.error("API connection failed. Check that the configured API is running.")
