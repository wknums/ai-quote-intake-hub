import base64
import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import httpx
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.app_test import TMP_DIR

from api import config
from ui import client

TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"
IDENTITY = "33333333-3333-4333-8333-333333333333"


@pytest.fixture(scope="module", autouse=True)
def cleanup_streamlit_test_directory():
    yield
    TMP_DIR.cleanup()


@pytest.fixture(autouse=True)
def pdf_component(monkeypatch):
    # AppTest does not host v2 components; the real viewer is checked in Playwright.
    monkeypatch.setattr(st, "pdf", Mock())


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.delenv("API_ENTRA_TENANT_ID", raising=False)
    monkeypatch.setenv("AZURE_TENANT_ID", TENANT)
    monkeypatch.setenv("API_ENTRA_CLIENT_ID", CLIENT)
    monkeypatch.setenv("API_URL", "https://api.example.test/")
    monkeypatch.setenv("AZURE_HOSTED", "false")
    # Stale secrets must not enable an alternative authentication path.
    monkeypatch.setenv("TOOLS_API_KEY", "synthetic-forbidden-key")
    monkeypatch.setenv("API_ENTRA_CLIENT_SECRET", "synthetic-forbidden-secret")


@pytest.mark.parametrize("hosted", [False, True])
def test_ui_uses_only_selected_identity_and_bearer_token(configured, monkeypatch, hosted):
    calls = []
    class Credential:
        def __init__(self, **kwargs):
            calls.append(kwargs)
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def get_token(self, scope):
            calls.append(scope)
            return SimpleNamespace(token="synthetic-ui-token")
    monkeypatch.setattr(config, "AzureCliCredential", Credential)
    monkeypatch.setattr(config, "ManagedIdentityCredential", Credential)
    monkeypatch.setenv("AZURE_HOSTED", str(hosted).lower())
    if hosted:
        monkeypatch.setenv("AZURE_CLIENT_ID", IDENTITY)
    assert client.auth_headers() == {"Authorization": "Bearer synthetic-ui-token"}
    assert calls == [
        {"client_id": IDENTITY} if hosted else {"tenant_id": TENANT, "process_timeout": 60},
        f"api://{CLIENT}/.default",
    ]


def test_ui_no_key_fallback(configured, monkeypatch):
    monkeypatch.delenv("API_ENTRA_CLIENT_ID")
    with pytest.raises(config.ConfigurationError, match="API_ENTRA_CLIENT_ID"):
        client.auth_headers()


def test_local_ui_requests_api_token_from_d365_tenant(configured, monkeypatch):
    api_tenant = "44444444-4444-4444-8444-444444444444"
    monkeypatch.setenv("API_ENTRA_TENANT_ID", api_tenant)
    credential = MagicMock()
    credential.return_value.__enter__.return_value.get_token.return_value.token = "synthetic-ui-token"
    monkeypatch.setattr(config, "AzureCliCredential", credential)
    assert client.auth_headers() == {"Authorization": "Bearer synthetic-ui-token"}
    credential.assert_called_once_with(tenant_id=api_tenant, process_timeout=60)


@pytest.mark.parametrize("api_url", [None, "https://runtime.example.test/"])
def test_ui_all_payload_flows_and_no_redirects(configured, monkeypatch, api_url):
    requests = []
    monkeypatch.setattr(client, "auth_headers", lambda: {"Authorization": "Bearer synthetic-ui-token"})
    def handler(request):
        requests.append(request)
        assert request.headers["Authorization"] == "Bearer synthetic-ui-token"
        assert "x-api-key" not in request.headers and "api-key" not in request.headers
        return httpx.Response(200, json={"success": True, "data": {"synthetic": True}, "error": None})
    real_client = httpx.Client
    def http_client(**kwargs):
        assert kwargs["follow_redirects"] is False
        assert kwargs["trust_env"] is False
        return real_client(transport=httpx.MockTransport(handler), **kwargs)
    monkeypatch.setattr(client.httpx, "Client", http_client)
    upload = SimpleNamespace(name="synthetic.pdf", getvalue=lambda: b"%PDF-1.7\nsynthetic")
    options = {"api_url": api_url} if api_url is not None else {}
    assert client.process_claim([upload], **options)["success"]
    assert client.extract([upload], '{"type":"object","properties":{}}', **options)["success"]
    assert client.native_extract(upload, '{"type":"object","properties":{}}', **options)["success"]
    assert client.request("/tools/ocr", json={
        "document_base64": base64.b64encode(upload.getvalue()).decode(), "filename": upload.name,
    }, **options)["success"]
    assert [request.url.path for request in requests] == [
        "/process-claim/multi-upload", "/extract", "/ocr_json", "/tools/ocr",
    ]
    assert {request.url.host for request in requests} == {
        "runtime.example.test" if api_url else "api.example.test",
    }


@pytest.mark.parametrize("status", [403, 502, 500])
def test_ui_does_not_expose_upstream_error_body(configured, monkeypatch, status):
    monkeypatch.setattr(client, "auth_headers", lambda: {"Authorization": "Bearer synthetic-ui-token"})
    real_client = httpx.Client
    monkeypatch.setattr(client.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(status, text="PRIVATE")),
        **kwargs,
    ))
    result = client.request("/tools/ocr", json={})
    assert result["success"] is False and "PRIVATE" not in result["error"]


@pytest.mark.parametrize(("reason", "guidance"), [
    ("QuoteIntake.Invoke app role required", "enterprise application"),
    ("Delegated access_as_user scope required", "preauthorization"),
    ("App-only token identity required", "delegated access_as_user"),
])
def test_ui_explains_only_known_authorization_failures(configured, monkeypatch, reason, guidance):
    monkeypatch.setattr(client, "auth_headers", lambda: {"Authorization": "Bearer synthetic-ui-token"})
    real_client = httpx.Client
    monkeypatch.setattr(client.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(403, json={
            "success": False, "data": "PRIVATE", "error": reason, "details": "PRIVATE",
        })), **kwargs,
    ))
    result = client.request("/process-claim/multi-upload")
    assert result["success"] is False and result["data"] is None
    assert "HTTP 403" in result["error"]
    assert reason in result["error"] and guidance in result["error"]
    assert "PRIVATE" not in result["error"]


@pytest.mark.parametrize("payload", [
    {"error": "PRIVATE"}, {"error": {"PRIVATE": True}}, ["PRIVATE"],
])
def test_ui_unknown_forbidden_responses_remain_redacted(configured, monkeypatch, payload):
    monkeypatch.setattr(client, "auth_headers", lambda: {"Authorization": "Bearer synthetic-ui-token"})
    real_client = httpx.Client
    monkeypatch.setattr(client.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(403, json=payload)), **kwargs,
    ))
    result = client.request("/process-claim/multi-upload")
    assert result == {"success": False, "data": None, "error": "API request failed (HTTP 403)"}


def test_ui_explains_known_inference_failure_without_exposing_details(configured, monkeypatch):
    monkeypatch.setattr(client, "auth_headers", lambda: {"Authorization": "Bearer synthetic-ui-token"})
    real_client = httpx.Client
    monkeypatch.setattr(client.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(502, json={
            "error": "AI service rejected the request", "details": "PRIVATE",
        })), **kwargs,
    ))
    result = client.request("/tools/ocr", json={})
    assert "AI service rejected the request" in result["error"]
    assert "managed identity" in result["error"]
    assert "PRIVATE" not in result["error"]


@pytest.mark.parametrize(("status", "payload", "healthy"), [
    (200, {"status": "healthy", "service": "Quote Intake API", "private": "PRIVATE"}, True),
    (200, {"status": "degraded", "private": "PRIVATE"}, False),
    (200, ["PRIVATE"], False),
    (503, {"error": "PRIVATE"}, False),
    (302, {"error": "PRIVATE"}, False),
])
def test_health_checks_active_origin_anonymously_and_requires_healthy_json(
    configured, monkeypatch, status, payload, healthy,
):
    headers = Mock(side_effect=AssertionError("Health must not acquire a token"))
    monkeypatch.setattr(client, "auth_headers", headers)
    calls = []

    def handler(request):
        calls.append(request)
        assert str(request.url) == "https://runtime.example.test/health"
        assert "Authorization" not in request.headers
        return httpx.Response(status, json=payload, headers={"Location": "https://other.invalid"})

    real_client = httpx.Client

    def http_client(**kwargs):
        assert kwargs["timeout"] == 15.0
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(client.httpx, "Client", http_client)
    result = client.check_health(api_url="https://runtime.example.test/")
    assert result["success"] is healthy
    assert result["data"] == ({"status": "healthy"} if healthy else None)
    assert "PRIVATE" not in str(result)
    assert len(calls) == 1
    headers.assert_not_called()


@pytest.mark.parametrize("failure", ["non-json", "timeout", "connection"])
def test_health_failures_are_explicit_and_redacted(configured, monkeypatch, failure):
    def handler(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("PRIVATE", request=request)
        if failure == "connection":
            raise httpx.ConnectError("PRIVATE", request=request)
        return httpx.Response(200, text="PRIVATE")

    real_client = httpx.Client
    monkeypatch.setattr(client.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    result = client.check_health()
    assert result["success"] is False and result["data"] is None
    assert result["error"] and "PRIVATE" not in result["error"]


def test_streamlit_health_uses_active_url_and_is_cleared_on_switch(configured, monkeypatch):
    health = Mock(return_value={"success": True, "data": {"status": "healthy"}, "error": None})
    monkeypatch.setattr(client, "check_health", health)
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    next(button for button in app.sidebar.button if button.label == "Check API health").click().run(timeout=20)
    health.assert_called_once_with(api_url="https://api.example.test")
    assert any("API health: healthy" in success.value for success in app.sidebar.success)
    assert any("not" in caption.value and "inference" in caption.value for caption in app.sidebar.caption)
    app.sidebar.text_input[0].set_value("https://runtime.example.test")
    app.sidebar.button[0].click().run(timeout=20)
    assert "api-health-result" not in app.session_state
    assert not any("API health: healthy" in success.value for success in app.sidebar.success)


def test_structured_ocr_uses_ocr_then_json_extraction(configured, monkeypatch):
    upload = SimpleNamespace(name="synthetic.pdf", getvalue=lambda: b"%PDF-1.7\nsynthetic")
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: (
        upload if kwargs.get("key") == "native-file" else None
    ))
    extract = Mock(return_value={"success": True, "data": {"value": "synthetic"}, "error": None})
    native = Mock(side_effect=AssertionError("Structured OCR must not use native annotation"))
    monkeypatch.setattr(client, "extract", extract)
    monkeypatch.setattr(client, "native_extract", native)
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    next(button for button in app.button if button.label == "Run structured OCR").click().run(timeout=20)
    assert not app.exception
    assert extract.call_args.args[0] == [upload]
    assert json.loads(extract.call_args.args[1])["type"] == "object"
    assert extract.call_args.kwargs["api_url"] == "https://api.example.test"
    native.assert_not_called()


@pytest.mark.parametrize("missing", ["API_ENTRA_CLIENT_ID", "AZURE_TENANT_ID"])
def test_streamlit_missing_identity_settings_explain_environment_selection(configured, monkeypatch, missing):
    upload = SimpleNamespace(name="synthetic.pdf", getvalue=lambda: b"%PDF-1.7\nsynthetic")
    monkeypatch.delenv(missing)
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: (
        upload if kwargs.get("key") == "ocr-file" else None
    ))
    credential = Mock(side_effect=AssertionError("Incomplete configuration must not acquire a token"))
    monkeypatch.setattr(config, "AzureCliCredential", credential)
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    next(button for button in app.button if button.label == "Run OCR").click().run(timeout=20)
    assert not app.exception
    assert any(f"Missing {missing}" in error.value and "ENV_FILE" in error.value for error in app.error)
    assert any("Changing API URL alone does not configure identity" in error.value for error in app.error)
    credential.assert_not_called()


@pytest.mark.parametrize(("upload_key", "button", "multiple"), [
    ("claims-files", "Process claims", True),
    ("extract-files", "Extract with schema", True),
    ("native-file", "Run structured OCR", False),
    ("ocr-file", "Run OCR", False),
])
def test_each_output_panel_shows_reported_confidence(configured, monkeypatch, upload_key, button, multiple):
    upload = SimpleNamespace(name="synthetic.pdf", getvalue=lambda: b"%PDF-1.7\nsynthetic")
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: (
        ([upload] if multiple else upload) if kwargs.get("key") == upload_key else None
    ))
    provider = {"score": 0.95, "source": "ocr_provider", "calibrated": False,
                "page_count": 1, "scored_page_count": 1}
    structured = {
        "success": True, "data": {"synthetic": True}, "error": None,
        "confidence": {"score": 0.82, "source": "model_self_reported", "calibrated": False},
        "ocr_confidence": provider,
    }
    ocr = {"status": "success", "text": "synthetic", "error": None, "confidence": provider}
    monkeypatch.setattr(client, "process_claim", Mock(return_value=structured))
    monkeypatch.setattr(client, "extract", Mock(return_value=structured))
    monkeypatch.setattr(client, "request", Mock(return_value=ocr))
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    next(item for item in app.button if item.label == button).click().run(timeout=20)
    assert not app.exception
    metrics = {item.label: item.value for item in app.metric}
    assert metrics["OCR recognition confidence"] == "95.0%"
    if upload_key != "ocr-file":
        assert metrics["AI extraction confidence"] == "82.0%"
    assert any("not calibrated" in item.value for item in app.caption)


@pytest.mark.parametrize(("confidence", "expected"), [
    ({"score": 0.0, "source": "model_self_reported", "calibrated": False}, "0.0%"),
    (None, "N/A"),
])
def test_output_confidence_preserves_zero_and_does_not_invent_scores(configured, monkeypatch, confidence, expected):
    upload = SimpleNamespace(name="synthetic.pdf", getvalue=lambda: b"%PDF-1.7\nsynthetic")
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: (
        [upload] if kwargs.get("key") == "claims-files" else None
    ))
    result = {"success": True, "data": {"overall_confidence": 1.0}, "error": None}
    if confidence is not None:
        result["confidence"] = confidence
    monkeypatch.setattr(client, "process_claim", Mock(return_value=result))
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    next(item for item in app.button if item.label == "Process claims").click().run(timeout=20)
    assert next(item.value for item in app.metric if item.label == "AI extraction confidence") == expected


@pytest.mark.parametrize("confidence", [
    {"score": True, "source": "model_self_reported", "calibrated": False},
    {"score": 0.9, "source": {"PRIVATE": True}, "calibrated": False},
])
def test_invalid_confidence_metadata_is_visible_without_crashing(configured, monkeypatch, confidence):
    upload = SimpleNamespace(name="synthetic.pdf", getvalue=lambda: b"%PDF-1.7\nsynthetic")
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: (
        [upload] if kwargs.get("key") == "claims-files" else None
    ))
    monkeypatch.setattr(client, "process_claim", Mock(return_value={
        "success": True, "data": {"synthetic": True}, "error": None, "confidence": confidence,
    }))
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    next(item for item in app.button if item.label == "Process claims").click().run(timeout=20)
    assert not app.exception
    assert any("confidence" in item.value for item in app.error)
    assert not app.metric
    assert all("PRIVATE" not in item.value for item in app.error)


def test_multi_document_preview_uses_the_selected_file(configured, monkeypatch):
    files = [
        SimpleNamespace(name="first.pdf", getvalue=lambda: b"%PDF-1.7\nfirst"),
        SimpleNamespace(name="second.pdf", getvalue=lambda: b"%PDF-1.7\nsecond"),
    ]
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: (
        files if kwargs.get("key") == "claims-files" else None
    ))
    preview = Mock()
    monkeypatch.setattr(st, "pdf", preview)
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    assert not app.exception
    assert preview.call_args.args[0] == files[0].getvalue()
    next(box for box in app.selectbox if box.label == "Preview document").select(1).run(timeout=20)
    assert not app.exception
    assert preview.call_args.args[0] == files[1].getvalue()


def test_schema_upload_replaces_editor_preserves_edits_and_resets_on_removal(configured, monkeypatch):
    uploaded = {"file": None}
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: (
        uploaded["file"] if kwargs.get("key") == "extract-schema-file" else None
    ))
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    original = next(area.value for area in app.text_area if area.key.startswith("extract-"))
    schema = '{"type":"object","properties":{"policy_number":{"type":"string"}}}'
    uploaded["file"] = SimpleNamespace(size=len(schema), getvalue=lambda: schema.encode())
    app.run(timeout=20)
    area = next(area for area in app.text_area if area.key.startswith("extract-"))
    assert area.value == schema
    edited = '{"type":"object","properties":{"edited":{"type":"string"}}}'
    area.input(edited).run(timeout=20)
    app.run(timeout=20)
    assert next(area.value for area in app.text_area if area.key.startswith("extract-")) == edited
    uploaded["file"] = None
    app.run(timeout=20)
    assert next(area.value for area in app.text_area if area.key.startswith("extract-")) == original


@pytest.mark.parametrize("invalid", [b"\xff", b" " * 65537], ids=["invalid-utf8", "oversized"])
def test_schema_editor_recovers_after_rejected_upload(configured, monkeypatch, invalid):
    uploaded = {"file": None}
    monkeypatch.setattr(st, "file_uploader", lambda *args, **kwargs: (
        uploaded["file"] if kwargs.get("key") == "extract-schema-file" else
        [SimpleNamespace(name="synthetic.pdf", getvalue=lambda: b"%PDF-1.7\nsynthetic")]
        if kwargs.get("key") == "extract-files" else None
    ))
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    original = next(area.value for area in app.text_area if area.key.startswith("extract-"))
    native = next(area.value for area in app.text_area if area.key.startswith("native-"))
    assert not next(button for button in app.button if button.label == "Extract with schema").disabled
    uploaded["file"] = SimpleNamespace(size=len(invalid), getvalue=lambda: invalid)
    app.run(timeout=20)
    assert app.error
    assert next(button for button in app.button if button.label == "Extract with schema").disabled
    assert next(area.value for area in app.text_area if area.key.startswith("native-")) == native
    # The browser can restore a removed widget's empty value on its next rerun.
    app.session_state["extract-schema-text"] = ""
    uploaded["file"] = None
    app.run(timeout=20)
    assert not app.exception and not app.error
    assert next(area.value for area in app.text_area if area.key.startswith("extract-")) == original


@pytest.mark.parametrize("value", [
    "http://external.invalid", "https://user:password@api.example.test",
    "https://api.example.test/path", "https://api.example.test:invalid",
])
def test_ui_does_not_send_tokens_to_unsafe_origins(configured, monkeypatch, value):
    monkeypatch.setenv("API_URL", value)
    with pytest.raises(config.ConfigurationError):
        client.get_api_url()


@pytest.mark.parametrize("value", [
    "", "http://external.invalid", "https://user:password@api.example.test",
    "https://api.example.test/path", "https://api.example.test?token=synthetic",
    "https://api.example.test/#fragment", "https://api.example.test:invalid",
    "https://api.exam ple.test", "https://api.example.test\\other",
])
def test_ui_runtime_url_is_validated_before_getting_a_token(configured, monkeypatch, value):
    headers = Mock()
    monkeypatch.setattr(client, "auth_headers", headers)
    with pytest.raises(config.ConfigurationError):
        client.request("/tools/ocr", api_url=value, json={})
    headers.assert_not_called()


def test_streamlit_runtime_api_url_is_applied_to_requests_and_isolated(configured, monkeypatch):
    upload = SimpleNamespace(name="synthetic.pdf", getvalue=lambda: b"%PDF-1.7\nsynthetic")
    monkeypatch.setattr(st, "file_uploader", lambda label, *args, **kwargs: (
        upload if label == "One document for text" else None
    ))
    request = Mock(return_value={"text": "synthetic result"})
    monkeypatch.setattr(client, "request", request)
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    app.session_state["ocr-result"] = {"text": "old result"}
    app.session_state["structured-result"] = {"success": True, "data": {"old": True}, "error": None}
    app.sidebar.text_input[0].set_value("https://runtime.example.test/")
    app.sidebar.button[0].click().run(timeout=20)
    assert not app.exception
    assert app.session_state["api-url"] == "https://runtime.example.test"
    assert "ocr-result" not in app.session_state
    assert "structured-result" not in app.session_state
    assert any("API: https://runtime.example.test" in caption.value for caption in app.caption)
    next(button for button in app.button if button.label == "Run OCR").click().run(timeout=20)
    assert request.call_args.kwargs["api_url"] == "https://runtime.example.test"
    assert os.environ["API_URL"] == "https://api.example.test/"
    other_session = AppTest.from_file("ui/app.py").run(timeout=20)
    assert other_session.session_state["api-url"] == "https://api.example.test"


def test_streamlit_rejects_invalid_runtime_url_without_replacing_active_url(configured):
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    schemas = [area.value for area in app.text_area]
    app.sidebar.text_input[0].set_value("http://external.invalid")
    app.sidebar.button[0].click().run(timeout=20)
    assert not app.exception
    assert app.error and "HTTPS origin" in app.error[0].value
    assert app.session_state["api-url"] == "https://api.example.test"
    assert len(app.tabs) == 4
    assert [area.value for area in app.text_area] == schemas


def test_streamlit_can_fix_invalid_initial_api_url(configured, monkeypatch):
    monkeypatch.setenv("API_URL", "http://external.invalid")
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    assert app.error
    app.sidebar.text_input[0].set_value("http://localhost:8000/")
    app.sidebar.button[0].click().run(timeout=20)
    assert not app.exception and not app.error
    assert app.session_state["api-url"] == "http://localhost:8000"
    assert len(app.tabs) == 4


def test_streamlit_tabs_and_server_identity_disclaimer(configured):
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    assert not app.exception
    assert [tab.label for tab in app.tabs] == [
        "Claims Processing", "Document Extraction", "Structured OCR", "OCR Text",
    ]
    assert "NOT per-browser user authentication" in app.warning[0].value
    assert "SERVER identity" in app.warning[0].value
    assert len(app.selectbox) == 2
