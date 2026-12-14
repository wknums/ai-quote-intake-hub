"""Run from root: python -m streamlit run ui/app.py --server.address localhost."""

import base64
import hashlib
import json
import os
from pathlib import Path

import httpx
import streamlit as st
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import CredentialUnavailableError

from api.config import ConfigurationError, hosted, load_environment
from ui import client

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"


def schema_input(key: str) -> str | None:
    source_key, text_key = f"{key}-schema-source", f"{key}-schema-text"
    choices = sorted(path.name for path in SCHEMAS.glob("*.json"))
    selected = st.selectbox("Neutral schema", choices, key=f"{key}-schema-choice")
    uploaded = st.file_uploader("Or upload a JSON Schema", type=["json"], key=f"{key}-schema-file")
    initial = (SCHEMAS / selected).read_text(encoding="utf-8")
    if uploaded is not None:
        if uploaded.size > 65536:
            st.session_state.pop(source_key, None)
            st.error("Schema must not exceed 65536 bytes.")
            return None
        try:
            initial = uploaded.getvalue().decode("utf-8")
        except UnicodeDecodeError:
            st.session_state.pop(source_key, None)
            st.error("Schema must be UTF-8.")
            return None
    source = hashlib.sha256(initial.encode("utf-8")).hexdigest()
    if st.session_state.get(source_key) != source or text_key not in st.session_state:
        st.session_state[text_key] = initial
        st.session_state[source_key] = source
    return st.text_area("Target JSON Schema (Draft 7)", height=260, key=text_key)


def show_confidence(confidence: object, label: str):
    if confidence is None:
        st.metric(label, "N/A")
        st.caption("This API response did not report confidence; no score has been invented.")
        return
    if (
        not isinstance(confidence, dict)
        or not isinstance(confidence.get("source"), str)
        or confidence["source"] not in {"model_self_reported", "ocr_provider"}
        or confidence.get("calibrated") is not False
        or "score" not in confidence
    ):
        st.error("API returned invalid confidence metadata.")
        return
    score = confidence["score"]
    if score is None and confidence["source"] == "ocr_provider":
        st.metric(label, "N/A")
        st.caption("Confidence was not reported for all OCR pages; no overall score has been invented.")
        return
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
        st.error("API returned an invalid confidence score.")
        return
    st.metric(label, f"{score:.1%}")
    if confidence["source"] == "model_self_reported":
        st.caption("Model self-assessment: not calibrated and not a guarantee of extraction accuracy.")
    else:
        st.caption("OCR provider mean page confidence: not calibrated and not a semantic-extraction score.")


def show_result(result: dict, key: str):
    if result.get("success") is False or result.get("status") == "error":
        st.error(result.get("error", "Processing failed"))
        return
    if "text" in result:
        show_confidence(result.get("confidence"), "OCR recognition confidence")
    else:
        show_confidence(result.get("confidence"), "AI extraction confidence")
        if result.get("ocr_confidence") is not None:
            show_confidence(result["ocr_confidence"], "OCR recognition confidence")
    if "text" in result:
        st.text_area("OCR text", result["text"], height=350, key=f"{key}-text")
    data = result.get("data", result)
    st.json(data, expanded=True)
    st.download_button(
        "Download JSON", json.dumps(data, indent=2), file_name="extraction.json",
        mime="application/json", key=f"{key}-download",
    )


def show_document_preview(files: list, key: str):
    if not files:
        st.info("Upload a PDF, PNG or JPEG to preview.")
        return
    index = st.selectbox(
        "Preview document", range(len(files)), format_func=lambda value: files[value].name,
        key=f"{key}-preview-document",
    ) if len(files) > 1 else 0
    file = files[index]
    st.text(file.name)
    if file.name.rsplit(".", 1)[-1].lower() == "pdf":
        st.pdf(file.getvalue(), height=600, key=f"{key}-pdf-preview")
    else:
        st.image(file.getvalue(), use_container_width=True)


def show_panels(files: list, result: dict | None, key: str):
    document, output = st.columns(2, gap="large")
    with document:
        with st.container(height=650, border=True, key=f"{key}-input-panel"):
            st.subheader("Input document")
            show_document_preview(files, key)
    with output:
        with st.container(height=650, border=True, key=f"{key}-output-panel"):
            st.subheader("Output")
            if result is None:
                st.info("Run processing to see its output.")
            else:
                st.caption("Last completed request. Re-run after changing documents or schema.")
                show_result(result, key)


def configure_api_url() -> str:
    initial = os.environ.get("API_URL", client.DEFAULT_API_URL)
    with st.sidebar:
        st.header("API configuration")
        st.caption(
            "Use only an API you trust: requests send the server identity's bearer token and uploaded documents. "
            "Changing the URL does not change the configured tenant or API client ID."
        )
        with st.form("api-configuration"):
            candidate = st.text_input(
                "API URL", value=initial, key="api-url-input",
                help="HTTPS origin only; HTTP is allowed for localhost/loopback testing. No path, query or credentials.",
            )
            applied = st.form_submit_button("Apply API URL")
        try:
            api_url = client.validate_api_url(
                candidate if applied else st.session_state.get("api-url", initial)
            )
        except ConfigurationError as exc:
            if "api-url" not in st.session_state:
                st.error(str(exc))
                st.stop()
            st.error(f"{exc}. The last applied API URL remains active.")
            api_url = client.validate_api_url(st.session_state["api-url"])
            applied = False
        if applied and api_url != st.session_state.get("api-url"):
            for key in ("claims-result", "extract-result", "native-result", "structured-result", "ocr-result", "api-health-result"):
                st.session_state.pop(key, None)
            st.success("API URL updated for this browser session; previous results cleared.")
        st.session_state["api-url"] = api_url
        st.caption("Anonymous /health checks reachability, not API authorization or model inference.")
        if st.button("Check API health"):
            with st.spinner("Checking API health..."):
                st.session_state["api-health-result"] = client.check_health(api_url=api_url)
        if "api-health-result" in st.session_state:
            result = st.session_state["api-health-result"]
            if result["success"]:
                st.success("API health: healthy")
            else:
                st.error(result["error"])
    return api_url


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
    api_url = configure_api_url()
    st.caption(f"API: {api_url} • Bearer tokens only • Transient processing, no application document archive.")
    claims, extraction, native, ocr = st.tabs(
        ["Claims Processing", "Document Extraction", "Structured OCR", "OCR Text"]
    )
    with claims:
        files = st.file_uploader("Claim documents (max 20, 50 MiB each)", ["pdf", "jpg", "jpeg", "png"], True, key="claims-files")
        if st.button("Process claims", disabled=not files):
            st.session_state["claims-result"] = client.process_claim(files, api_url=api_url)
        show_panels(files or [], st.session_state.get("claims-result"), "claims")
    with extraction:
        files = st.file_uploader("Documents", ["pdf", "jpg", "jpeg", "png"], True, key="extract-files")
        schema = schema_input("extract")
        if st.button("Extract with schema", disabled=not files or schema is None) and schema is not None:
            st.session_state["extract-result"] = client.extract(files, schema, api_url=api_url)
        show_panels(files or [], st.session_state.get("extract-result") if schema is not None else None, "extract")
    with native:
        st.caption(
            "Two steps: extract OCR text, then send that text and your schema to the configured "
            "Foundry JSON extractor. This does not use single-call Mistral annotations."
        )
        file = st.file_uploader("One document", ["pdf", "jpg", "jpeg", "png"], key="native-file")
        schema = schema_input("native")
        if st.button("Run structured OCR", disabled=file is None or schema is None) and schema is not None:
            st.session_state["structured-result"] = client.extract([file], schema, api_url=api_url)
        show_panels(
            [file] if file is not None else [],
            st.session_state.get("structured-result") if schema is not None else None,
            "native",
        )
    with ocr:
        file = st.file_uploader("One document for text", ["pdf", "jpg", "jpeg", "png"], key="ocr-file")
        if st.button("Run OCR", disabled=file is None):
            st.session_state["ocr-result"] = client.request("/tools/ocr", api_url=api_url, json={
                "document_base64": base64.b64encode(file.getvalue()).decode("ascii"),
                "filename": file.name,
            })
        show_panels([file] if file is not None else [], st.session_state.get("ocr-result"), "ocr")


if __name__ == "__main__":
    try:
        main()
    except ConfigurationError as exc:
        st.error(
            f"Configuration unavailable: {exc}. Set ENV_FILE to your private .env_<environment> "
            "before starting Streamlit, or load its settings into the same terminal, then restart. "
            "Changing API URL alone does not configure identity."
        )
    except (ClientAuthenticationError, CredentialUnavailableError):
        st.error("Identity/configuration unavailable. Check nonsecret configuration, tenant-specific az login and app-role/scope assignment.")
    except httpx.RequestError:
        st.error("API connection failed. Check that the configured API is running.")
