import base64
from types import SimpleNamespace

import httpx
import pytest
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


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.delenv("ENV_FILE", raising=False)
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
        {"client_id": IDENTITY} if hosted else {"tenant_id": TENANT},
        f"api://{CLIENT}/.default",
    ]


def test_ui_no_key_fallback(configured, monkeypatch):
    monkeypatch.delenv("API_ENTRA_CLIENT_ID")
    with pytest.raises(config.ConfigurationError, match="API_ENTRA_CLIENT_ID"):
        client.auth_headers()


def test_ui_all_payload_flows_and_no_redirects(configured, monkeypatch):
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
    assert client.process_claim([upload])["success"]
    assert client.extract([upload], '{"type":"object","properties":{}}')["success"]
    assert client.native_extract(upload, '{"type":"object","properties":{}}')["success"]
    assert client.request("/tools/ocr", json={
        "document_base64": base64.b64encode(upload.getvalue()).decode(), "filename": upload.name,
    })["success"]
    assert [request.url.path for request in requests] == [
        "/process-claim/multi-upload", "/extract", "/ocr_json", "/tools/ocr",
    ]


def test_ui_does_not_expose_upstream_error_body(configured, monkeypatch):
    monkeypatch.setattr(client, "auth_headers", lambda: {"Authorization": "Bearer synthetic-ui-token"})
    real_client = httpx.Client
    monkeypatch.setattr(client.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(500, text="PRIVATE")),
        **kwargs,
    ))
    result = client.request("/tools/ocr", json={})
    assert result["success"] is False and "PRIVATE" not in result["error"]


@pytest.mark.parametrize("value", [
    "http://external.invalid", "https://user:password@api.example.test",
    "https://api.example.test/path", "https://api.example.test:invalid",
])
def test_ui_does_not_send_tokens_to_unsafe_origins(configured, monkeypatch, value):
    monkeypatch.setenv("API_URL", value)
    with pytest.raises(config.ConfigurationError):
        client.get_api_url()


def test_streamlit_tabs_and_server_identity_disclaimer(configured):
    app = AppTest.from_file("ui/app.py").run(timeout=20)
    assert not app.exception
    assert [tab.label for tab in app.tabs] == [
        "Claims Processing", "Document Extraction", "Structured OCR", "OCR Text",
    ]
    assert "NOT per-browser user authentication" in app.warning[0].value
    assert "SERVER identity" in app.warning[0].value
    assert len(app.selectbox) == 2
