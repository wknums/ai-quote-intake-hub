"""Offline contract/authentication tests; RSA keys and document bytes are synthetic."""

import asyncio
import base64
import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import auth, main, services, validation

TENANT = "11111111-1111-4111-8111-111111111111"
CLIENT = "22222222-2222-4222-8222-222222222222"
CALLER = "33333333-3333-4333-8333-333333333333"
OBJECT = "44444444-4444-4444-8444-444444444444"
PDF = b"%PDF-1.7\nsynthetic document"
ENCODED = base64.b64encode(PDF).decode("ascii")
SCHEMA = {
    "type": "object", "properties": {"value": {"type": "string"}},
    "required": ["value"], "additionalProperties": False,
}
BUSINESS_PATHS = [
    "/process-claim/upload", "/process-claim/base64", "/process-claim/multi-upload",
    "/base64", "/multi-upload", "/extract", "/ocr_json", "/tools/ocr_json", "/tools/ocr",
]


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def runtime(monkeypatch, signing_key):
    monkeypatch.delenv("ENV_FILE", raising=False)
    for name, value in {
        "AZURE_TENANT_ID": TENANT, "API_ENTRA_CLIENT_ID": CLIENT,
        "MISTRAL_DOCUMENT_AI_ENDPOINT": "https://unit-test.cognitiveservices.azure.com",
        "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME": "ocr-deployment",
        "MODEL_DEPLOYMENT_NAME": "json-deployment", "AZURE_HOSTED": "false",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(auth, "jwks_client", lambda _tenant: SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=signing_key.public_key())
    ))
    return TestClient(main.app)


def token(signing_key, changes=None, remove=()):
    now = int(time.time())
    claims = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "aud": CLIENT, "tid": TENANT, "ver": "2.0", "oid": OBJECT, "azp": CALLER,
        "exp": now + 600, "nbf": now - 60, "iat": now - 60,
        "roles": ["QuoteIntake.Invoke"], "idtyp": "app",
    }
    claims.update(changes or {})
    for field in remove:
        claims.pop(field, None)
    return jwt.encode(claims, signing_key, algorithm="RS256", headers={"kid": "offline-key"})


def headers(signing_key, changes=None, remove=()):
    return {"Authorization": f"Bearer {token(signing_key, changes, remove)}"}


def body(schema=SCHEMA, encoded=ENCODED, filename="document.pdf"):
    return {"document_base64": encoded, "filename": filename, "schema": schema}


@pytest.mark.parametrize("path", BUSINESS_PATHS)
def test_every_business_endpoint_requires_bearer_before_parsing(runtime, path):
    response = runtime.post(path, content=b"not json", headers={"x-api-key": "not-supported"})
    assert response.status_code == 401
    assert response.json()["success"] is False


def test_health_only_anonymous_and_docs_disabled(runtime, signing_key, monkeypatch):
    monkeypatch.delenv("AZURE_TENANT_ID")
    assert runtime.get("/health").status_code == 200
    assert runtime.get("/").status_code == 200
    assert runtime.post("/tools/ocr_json", json=body()).status_code == 503
    monkeypatch.setenv("AZURE_TENANT_ID", TENANT)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert runtime.get(path, headers=headers(signing_key)).status_code == 404


@pytest.mark.parametrize(("changes", "remove", "status"), [
    ({"aud": CALLER}, (), 401),
    ({"aud": [CLIENT, CALLER]}, (), 401),
    ({"aud": f"api://{CLIENT}/other"}, (), 401),
    ({"iss": "https://login.microsoftonline.com/common/v2.0"}, (), 401),
    ({"iss": f"https://sts.windows.net/{TENANT}/"}, (), 401),
    ({"tid": CALLER}, (), 401),
    ({"ver": "1.0"}, (), 401),
    ({"exp": 1}, (), 401),
    ({"nbf": int(time.time()) + 600}, (), 401),
    ({"nbf": []}, (), 401),
    ({"exp": None}, (), 401),
    ({"iat": {}}, (), 401),
    ({}, ("exp",), 401),
    ({}, ("nbf",), 401),
    ({}, ("tid",), 401),
    ({}, ("azp",), 401),
    ({"azp": "not-an-app-id"}, (), 401),
    ({"oid": "not-an-object-id"}, (), 401),
    ({"roles": []}, (), 403),
    ({"roles": "QuoteIntake.Invoke"}, (), 403),
    ({}, ("roles",), 403),
    ({"roles": ["Other.Role"]}, (), 403),
    ({"scp": "access_as_user"}, (), 403),  # App identity cannot claim delegation.
    ({"scp": "other", "idtyp": "user"}, (), 403),
    ({"scp": "", "idtyp": "user"}, (), 403),
    ({"scp": ["access_as_user"], "idtyp": "user"}, (), 403),
    ({"scp": "access_as_user", "roles": [], "idtyp": "user"}, (), 403),
    ({}, ("idtyp",), 403),
])
def test_auth_claim_rejections(runtime, signing_key, changes, remove, status):
    result = runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key, changes, remove))
    assert result.status_code == status


@pytest.mark.parametrize("changes", [
    {}, {"aud": f"api://{CLIENT}"},
    {"scp": "other access_as_user", "idtyp": "user"},
])
def test_valid_signed_app_and_delegated_tokens(runtime, signing_key, monkeypatch, changes):
    async def annotation(*_args):
        return {"document_annotation": '{"value":"synthetic"}'}
    monkeypatch.setattr(services, "_ocr", annotation)
    response = runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key, changes))
    assert response.status_code == 200
    assert response.json() == {"success": True, "data": {"value": "synthetic"}, "error": None}


def test_signature_and_algorithm_are_verified(runtime, signing_key):
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert runtime.post("/tools/ocr_json", json=body(), headers=headers(other_key)).status_code == 401
    hs = jwt.encode({"aud": CLIENT}, "synthetic-test-signing-material-32-bytes", algorithm="HS256", headers={"kid": "offline-key"})
    assert runtime.post("/tools/ocr_json", json=body(), headers={"Authorization": f"Bearer {hs}"}).status_code == 401
    assert runtime.post("/tools/ocr_json", json=body(), headers={"Authorization": "Bearer malformed"}).status_code == 401


def test_jwks_outage_is_not_an_auth_bypass(runtime, signing_key, monkeypatch):
    def offline(_token):
        raise jwt.PyJWKClientConnectionError("private endpoint diagnostic")
    monkeypatch.setattr(auth, "jwks_client", lambda _tenant: SimpleNamespace(get_signing_key_from_jwt=offline))
    result = runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key))
    assert result.status_code == 503
    assert "private endpoint" not in result.text


def test_native_multipart_and_json_adapters_are_equivalent(runtime, signing_key, monkeypatch):
    calls = []
    async def post(path, payload):
        calls.append((path, payload))
        return {"document_annotation": {"value": "synthetic"}}
    monkeypatch.setattr(services, "_post", post)
    response = runtime.post("/ocr_json", headers=headers(signing_key),
                            files={"file": ("document.pdf", PDF, "application/pdf")},
                            data={"schema": json.dumps(SCHEMA)})
    wrapped = runtime.post("/tools/ocr_json", headers=headers(signing_key), json=body())
    schema_file = runtime.post("/ocr_json", headers=headers(signing_key), files={
        "file": ("document.pdf", PDF, "application/pdf"),
        "schema_file": ("schema.json", json.dumps(SCHEMA), "application/json"),
    })
    assert response.status_code == wrapped.status_code == schema_file.status_code == 200
    assert response.json() == wrapped.json() == schema_file.json()
    assert calls[0] == calls[1] == calls[2]
    assert calls[0][0] == "/providers/mistral/azure/ocr"
    assert calls[0][1]["model"] == "ocr-deployment"


@pytest.mark.parametrize("schema", [
    "not json", "[]", {}, {"type": "object"},
    {"type": "object", "properties": {"a": {"type": "nonsense"}}},
    {"type": "object", "properties": {"a": {"$ref": "https://external.invalid/schema"}}},
    {"type": "object", "properties": {"a": {"$ref": "file:///private"}}},
    {"type": "object", "properties": {"a": {"$ref": "#/definitions/a"}}},
    {"type": "object", "properties": {}, "x-extraction-confidence": {"item_weight": -1}},
    {"type": "object", "properties": {}, "x-extraction-confidence": {"item_field_groups": ["invalid"]}},
    {"type": "object", "properties": {}, "$schema": "https://external.invalid/schema"},
])
def test_invalid_schemas_fail_before_upstream(runtime, signing_key, monkeypatch, schema):
    async def unexpected(*_args):
        pytest.fail("No network/model calls for invalid schemas")
    monkeypatch.setattr(services, "_post", unexpected)
    response = runtime.post("/tools/ocr_json", json=body(schema=schema), headers=headers(signing_key))
    assert response.status_code == 400


@pytest.mark.parametrize("encoded", ["%%%", ENCODED + "\n", "data:application/pdf;base64," + ENCODED, "!!!!", "Zg==="])
def test_strict_base64_rejected(runtime, signing_key, encoded):
    response = runtime.post("/tools/ocr_json", json=body(encoded=encoded), headers=headers(signing_key))
    assert response.status_code == 400


def test_size_type_and_schema_limits(runtime, signing_key, monkeypatch):
    monkeypatch.setattr(validation, "MAX_FILE_SIZE", len(PDF) - 1)
    assert runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key)).status_code == 413


@pytest.mark.parametrize(("encoded", "filename"), [
    (ENCODED, "document.txt"), (ENCODED, "../../document.pdf"), (ENCODED, "https://external/document.pdf"),
    (base64.b64encode(b"not a pdf").decode(), "document.pdf"),
])
def test_document_filename_and_signature_validation(runtime, signing_key, encoded, filename):
    assert runtime.post("/tools/ocr_json", json=body(encoded=encoded, filename=filename),
                        headers=headers(signing_key)).status_code == 400


def test_no_external_document_or_blob_urls(runtime, signing_key):
    for field in ("document_url", "file_id"):
        request = {"document_base64": ENCODED, "filename": "document.pdf", field: "https://external.invalid"}
        response = runtime.post("/tools/ocr", json=request, headers=headers(signing_key))
        assert response.status_code == 422
        assert "https://external.invalid" not in response.text
    assert runtime.post("/tools/upload_document", headers=headers(signing_key)).status_code == 404


def test_schema_size_depth_and_invalid_utf8():
    for raw in (b"\xff", json.dumps(SCHEMA) + " " * 65536):
        with pytest.raises(HTTPException) as error:
            validation.validate_schema(raw)
        assert error.value.status_code == 400
    nested = {"type": "string"}
    for _ in range(20):
        nested = {"type": "object", "properties": {"a": nested}}
    with pytest.raises(HTTPException, match="depth"):
        validation.validate_schema(json.dumps(nested))


def test_confidence_behavior_and_all_neutral_schemas():
    schemas = Path(__file__).resolve().parents[1] / "schemas"
    for path in schemas.glob("*.json"):
        validation.validate_schema(path.read_bytes())
    schema = validation.validate_schema((schemas / "motor-fleet-schedule.json").read_bytes())
    extraction = {field: None for field in schema["required"]}
    extraction.update({
        "document_type": "motor_fleet_schedule", "insured_name": "Synthetic insured",
        "total_sum_insured": 500000, "items": [{
            field: None for field in schema["properties"]["items"]["items"]["required"]
        }], "missing_or_unclear_fields": ["requested_inception_date", "confidence for each item"],
    })
    extraction["items"][0].update({
        "description": "Synthetic vehicle", "year": 2024,
        "registration_or_identifier": "synthetic-id", "sum_insured": 500000,
    })
    result = validation.finalize_extraction(extraction, schema)
    assert result["items"][0]["confidence"] == 1.0
    assert result["overall_confidence"] == 0.95
    assert result["missing_or_unclear_fields"] == ["requested_inception_date"]
    assert validation.finalize_extraction({"value": "x"}, SCHEMA) == {"value": "x"}


@pytest.mark.parametrize("output", [None, {}, [], {"value": 123}, {"value": "x", "extra": "not allowed"}])
def test_final_ocr_output_is_validated(runtime, signing_key, monkeypatch, output):
    async def post(*_args):
        return {"document_annotation": output}
    monkeypatch.setattr(services, "_post", post)
    response = runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key))
    assert response.status_code == 502
    assert response.json()["success"] is False


def test_all_workflow_routes_and_ocr(runtime, signing_key, monkeypatch):
    calls = []
    async def extraction(documents, schema):
        calls.append((documents, schema))
        return {"synthetic": True}
    async def text(*_args):
        return {"status": "success", "text": "synthetic", "character_count": 9, "pages_processed": 1}
    monkeypatch.setattr(services, "extract_documents", extraction)
    monkeypatch.setattr(services, "ocr_text", text)
    one_file = {"file": ("document.pdf", PDF, "application/pdf")}
    auth_header = headers(signing_key)
    assert runtime.post("/process-claim/upload", files=one_file, headers=auth_header).status_code == 200
    assert runtime.post("/process-claim/base64", json={"image_base64": ENCODED, "filename": "document.pdf"},
                        headers=auth_header).status_code == 200
    for path in ("/process-claim/multi-upload", "/extract"):
        response = runtime.post(path, files=[("files", ("document.pdf", PDF, "application/pdf"))],
                                data={"schema": json.dumps(SCHEMA)}, headers=auth_header)
        assert response.status_code == 200
    assert len(calls) == 4
    assert all(call[0] == [(PDF, ".pdf")] for call in calls)
    response = runtime.post("/tools/ocr", json={"document_base64": ENCODED, "filename": "document.pdf"},
                            headers=auth_header)
    assert response.json()["status"] == "success"
    too_many = [("files", ("document.pdf", PDF, "application/pdf"))] * 21
    assert runtime.post("/process-claim/multi-upload", files=too_many, headers=auth_header).status_code == 400


def test_upstream_bad_ocr_and_schema_structuring(runtime, monkeypatch):
    async def bad_post(*_args):
        return {"pages": []}
    monkeypatch.setattr(services, "_post", bad_post)
    with pytest.raises(services.UpstreamError, match="pages"):
        asyncio.run(services.ocr_text(PDF, ".pdf"))
    async def structured(path, _payload):
        if path.endswith("/ocr"):
            return {"pages": [{"markdown": "synthetic"}]}
        return {"choices": [{"message": {"content": '{"value":"synthetic"}'}}]}
    monkeypatch.setattr(services, "_post", structured)
    assert asyncio.run(services.extract_documents([(PDF, ".pdf")], SCHEMA)) == {"value": "synthetic"}


@pytest.mark.parametrize("kind", ["status", "timeout", "connection", "json"])
def test_upstream_errors_are_sanitized_non_success(runtime, signing_key, monkeypatch, caplog, kind):
    class Credential:
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def get_token(self, scope):
            assert scope == "https://cognitiveservices.azure.com/.default"
            return SimpleNamespace(token="synthetic-downstream-token")
    monkeypatch.setattr(services, "create_credential", Credential)
    def handler(request):
        assert request.headers["Authorization"] == "Bearer synthetic-downstream-token"
        assert "api-key" not in request.headers
        if kind == "timeout":
            raise httpx.ReadTimeout("PRIVATE", request=request)
        if kind == "connection":
            raise httpx.ConnectError("PRIVATE", request=request)
        if kind == "json":
            return httpx.Response(200, text="PRIVATE")
        return httpx.Response(429, text="PRIVATE")
    real_client = httpx.AsyncClient
    monkeypatch.setattr(services.httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    response = runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key))
    assert response.status_code == (504 if kind == "timeout" else 502)
    assert response.json()["success"] is False
    assert "PRIVATE" not in response.text + caplog.text
    assert ENCODED not in response.text + caplog.text


def test_content_length_bound_and_validation_errors_are_safe(runtime, signing_key):
    auth_header = headers(signing_key)
    response = runtime.post("/tools/ocr_json", content=b"{}",
                            headers={**auth_header, "Content-Length": str(1024 ** 3)})
    assert response.status_code == 413
    response = runtime.post("/tools/ocr_json", json={**body(), "private": "do-not-echo"}, headers=auth_header)
    assert response.status_code == 422 and "do-not-echo" not in response.text


def test_formats_are_checked():
    schema = {"type": "object", "properties": {"date": {"type": "string", "format": "date"}}}
    with pytest.raises(ValueError, match="conform"):
        validation.finalize_extraction({"date": "invalid"}, schema)


@pytest.mark.parametrize("filename", [
    "commercial_auto_policy_schema.json", "commercial_property_policy_schema.json",
    "comprehensive_auto_policy_schema.json", "high_value_vehicle_policy_schema.json",
    "liability_only_policy_schema.json", "motorcycle_policy_schema.json",
    "residential_property_policy_schema.json",
])
def test_optional_policy_schemas_cannot_report_successful_empty_extraction(filename):
    path = Path(__file__).resolve().parents[1] / "schemas" / filename
    schema = validation.validate_schema(path.read_bytes())
    with pytest.raises(ValueError, match="no evidenced data"):
        validation.finalize_extraction({}, schema)


@pytest.mark.parametrize("value", [
    {}, {"field": None}, {"field": " "}, {"field": []}, {"nested": {"field": None}},
    {"document_type": "policy", "confidence": 1, "overall_confidence": 1,
     "missing_or_unclear_fields": ["insured_name"], "items": [{"confidence": 1}]},
])
def test_diagnostics_and_scores_do_not_count_as_document_evidence(value):
    with pytest.raises(ValueError, match="no evidenced data"):
        validation.finalize_extraction(value, {"type": "object", "properties": {}})


@pytest.mark.parametrize("value", [0, False])
def test_zero_and_false_still_count_as_evidence(value):
    schema = {"type": "object", "properties": {"value": {"type": ["number", "boolean"]}}}
    assert validation.finalize_extraction({"value": value}, schema) == {"value": value}


def test_both_model_paths_reject_successful_empty_objects(runtime, signing_key, monkeypatch):
    async def empty_result(path, _payload):
        if path.endswith("/ocr"):
            return {"document_annotation": {}, "pages": [{"markdown": "synthetic input text"}]}
        return {"choices": [{"message": {"content": "{}"}}]}
    monkeypatch.setattr(services, "_post", empty_result)
    optional_schema = {"type": "object", "properties": {"value": {"type": ["string", "null"]}}}
    native = runtime.post("/tools/ocr_json", json=body(schema=optional_schema), headers=headers(signing_key))
    extracted = runtime.post(
        "/extract", files=[("files", ("synthetic.pdf", PDF, "application/pdf"))],
        data={"schema": json.dumps(optional_schema)}, headers=headers(signing_key),
    )
    assert native.status_code == extracted.status_code == 502
    assert native.json()["success"] is extracted.json()["success"] is False
