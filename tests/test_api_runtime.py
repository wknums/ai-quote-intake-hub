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

from api import auth, main, observability, services, validation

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
    "/tools/classify", "/tools/quote",
]


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def runtime(monkeypatch, signing_key):
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.delenv("API_ENTRA_TENANT_ID", raising=False)
    for name, value in {
        "AZURE_TENANT_ID": TENANT, "API_ENTRA_CLIENT_ID": CLIENT,
        "MISTRAL_DOCUMENT_AI_ENDPOINT": "https://unit-test.cognitiveservices.azure.com",
        "MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME": "ocr-deployment",
        "MODEL_DEPLOYMENT_NAME": "json-deployment", "AZURE_HOSTED": "false",
        "AZURE_AI_PROJECT_NAME": "test-project",
        "AZURE_AI_PROJECT_ENDPOINT": "https://unit-test.services.ai.azure.com/api/projects/test-project",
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


def model_response(text, confidence=0.9):
    return {"status": "completed", "output": [
        {"type": "reasoning"},
        {"type": "message", "content": [{
            "type": "output_text",
            "text": json.dumps({"data": json.loads(text), "confidence": confidence}),
        }]},
    ]}


CLASSIFICATION = {
    "category": "QUOTE_REQUEST", "confidence": 0.9, "has_schedule": True,
    "line_of_business": "motor", "summary": "Synthetic quote request", "reason": "Synthetic schedule",
}


@pytest.mark.parametrize("payload", [
    {}, {"email_text": ""}, {"email_text": "   "}, {"email_text": 42},
    {"email_text": "x" * 65537}, {"email_text": "synthetic", "model": "unapproved"},
    {"email_text": "synthetic", "endpoint": "https://example.invalid"},
])
def test_classification_rejects_invalid_input_without_inference(runtime, signing_key, monkeypatch, payload):
    async def unexpected(*_args):
        pytest.fail("Invalid input must not invoke a model")
    monkeypatch.setattr(services, "_post", unexpected)
    result = runtime.post("/tools/classify", json=payload, headers=headers(signing_key))
    assert result.status_code == 422
    assert result.json()["success"] is False


@pytest.mark.parametrize("response", [
    model_response(json.dumps({**CLASSIFICATION, "confidence": 1.1})),
    model_response(json.dumps({**CLASSIFICATION, "category": "UNEXPECTED"})),
    model_response('{"category":"OTHER"}'),
    {"status": "incomplete", "output": []},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal"}]}]},
])
def test_classification_invalid_model_output_fails(runtime, signing_key, monkeypatch, response):
    async def post(_path, _payload):
        return response
    monkeypatch.setattr(services, "_post", post)
    result = runtime.post("/tools/classify", json={"email_text": "synthetic"}, headers=headers(signing_key))
    assert result.status_code == 502 and result.json()["data"] is None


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
        return {"document_annotation": '{"data":{"value":"synthetic"},"confidence":0.9}'}
    monkeypatch.setattr(services, "_ocr", annotation)
    response = runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key, changes))
    assert response.status_code == 200
    assert response.json() == {
        "success": True, "data": {"value": "synthetic"}, "error": None,
        "confidence": {"score": 0.9, "source": "model_self_reported", "calibrated": False},
        "ocr_confidence": None,
        "formatted_data": '{\n  "value": "synthetic"\n}',
    }


def test_separate_api_tenant_accepts_only_its_issuer(runtime, signing_key, monkeypatch):
    api_tenant = "55555555-5555-4555-8555-555555555555"
    monkeypatch.setenv("API_ENTRA_TENANT_ID", api_tenant)
    async def annotation(*_args):
        return {"document_annotation": '{"data":{"value":"synthetic"},"confidence":0.9}'}
    monkeypatch.setattr(services, "_ocr", annotation)
    assert runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key)).status_code == 401
    delegated = {
        "iss": f"https://login.microsoftonline.com/{api_tenant}/v2.0", "tid": api_tenant,
        "scp": "access_as_user", "idtyp": "user",
    }
    assert runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key, delegated)).status_code == 200
    assert runtime.post("/tools/ocr_json", json=body(), headers=headers(
        signing_key, delegated | {"roles": []},
    )).status_code == 403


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
        return {"document_annotation": {"data": {"value": "synthetic"}, "confidence": 0.9}}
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
    assert response.json() == schema_file.json()
    assert response.json() == {key: value for key, value in wrapped.json().items() if key != "formatted_data"}
    assert wrapped.json()["formatted_data"] == '{\n  "value": "synthetic"\n}'
    assert calls[0] == calls[1] == calls[2]
    assert calls[0][0] == "/providers/mistral/azure/ocr"
    assert calls[0][1]["model"] == "ocr-deployment"
    assert calls[0][1]["document_annotation_format"]["json_schema"]["schema"]["properties"]["data"] == SCHEMA


@pytest.mark.parametrize("accept", ["application/json", "text/plain"])
def test_power_platform_parser_accepts_current_api_success_envelopes(runtime, signing_key, monkeypatch, accept):
    from jsonschema import Draft7Validator

    blueprint = json.loads((Path(__file__).resolve().parents[1] / "power-platform/blueprints/http-actions.json").read_bytes())
    validator = Draft7Validator(blueprint["success_response_schema"])
    async def post(path, _payload):
        if path == "/openai/v1/responses":
            return model_response(json.dumps(CLASSIFICATION | {"line_of_business": None}))
        return {
            "document_annotation": {"data": {"value": None, "items": [None, "synthetic"]}, "confidence": 0.9},
            "pages": [{"markdown": "synthetic"}],
        }
    monkeypatch.setattr(services, "_post", post)
    nullable_schema = {
        "type": "object", "properties": {
            "value": {"type": ["string", "null"]},
            "items": {"type": "array", "items": {"type": ["string", "null"]}},
        }, "required": ["value", "items"], "additionalProperties": False,
    }
    request_headers = headers(signing_key) | {"Accept": accept}
    for path, payload in (("/tools/classify", {"email_text": "synthetic"}), ("/tools/ocr_json", body(nullable_schema))):
        response = runtime.post(path, json=payload, headers=request_headers)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith(accept)
        validator.validate(response.json())
        if path == "/tools/ocr_json":
            assert response.json()["formatted_data"].startswith("{\n  ")
            assert json.loads(response.json()["formatted_data"]) == response.json()["data"]
        assert response.json()["error"] is None
        assert response.json()["confidence"] == {"score": 0.9, "source": "model_self_reported", "calibrated": False}
        if path == "/tools/classify":
            assert response.json()["data"]["line_of_business"] is None
            assert response.json()["ocr_confidence"] is None
        else:
            assert response.json()["data"] == {"value": None, "items": [None, "synthetic"]}
            assert response.json()["ocr_confidence"]["minimum_score"] is None
    valid = response.json()
    assert not validator.is_valid(valid | {"success": False})
    assert not validator.is_valid(valid | {"confidence": {"score": 1.1, "source": "model_self_reported", "calibrated": False}})
    assert not validator.is_valid(valid | {"data": None})
    text = runtime.post("/tools/ocr", json={"document_base64": ENCODED, "filename": "document.pdf"}, headers=request_headers)
    assert text.status_code == 200
    assert text.headers["content-type"].startswith(accept)
    Draft7Validator(blueprint["ocr_text"]["response_schema"]).validate(text.json())
    Draft7Validator(blueprint["success_response_schema"]["properties"]["ocr_confidence"]).validate(text.json()["confidence"])
    assert text.json()["text"] == "synthetic"
    assert text.json()["confidence"]["minimum_score"] is None


@pytest.mark.parametrize("accept", ["application/json", "text/plain"])
def test_mock_quote_api_is_deterministic_strict_and_preserves_transport(runtime, signing_key, accept):
    from jsonschema import Draft7Validator

    payload = {
        "quote_reference": "QI-SYNTHETIC",
        "insured_name": 'Synthetic <script>alert("x")</script> Fleet',
        "requested_inception_date": "2027-01-01",
        "currency": "ZAR",
        "items": [
            {"item_number": 1, "description": "Synthetic Van", "make_model": "Van", "year": 2024,
             "registration_or_identifier": "TEST-001", "vin_or_serial": "TESTVIN", "sum_insured": 100000},
            {"item_number": 2, "description": "Second Van", "sum_insured": 50000},
        ],
    }
    blueprint = json.loads((Path(__file__).resolve().parents[1] / "power-platform/blueprints/http-actions.json").read_bytes())
    Draft7Validator(blueprint["quote"]["request_schema"]).validate(payload)
    response = runtime.post("/tools/quote", json=payload,
                            headers=headers(signing_key) | {"Accept": accept})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(accept)
    result = response.json()
    Draft7Validator(blueprint["quote"]["success_response_schema"]).validate(result)
    assert result["data"]["engine"] == "mock"
    assert result["data"]["item_count"] == 2
    assert result["data"]["total_sum_insured"] == 150000
    assert result["data"]["indicative_premium"] == 5250
    assert "<script>" not in result["data"]["draft_response"]
    assert "&lt;script&gt;" in result["data"]["draft_response"]
    assert "TEST-001" in result["data"]["draft_response"]
    for invalid in (
        payload | {"currency": "USD"},
        payload | {"requested_inception_date": "not-a-date"},
        payload | {"items": []},
        payload | {"items": [payload["items"][0] | {"sum_insured": 0}]},
        payload | {"rate_percent": 0},
    ):
        rejected = runtime.post("/tools/quote", json=invalid, headers=headers(signing_key))
        assert rejected.status_code == 422
        assert rejected.json()["success"] is False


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


def test_model_confidence_is_separate_from_schema_and_ocr_confidence(runtime, signing_key, monkeypatch):
    async def post(path, payload):
        if path.endswith("/ocr"):
            assert payload["confidence_scores_granularity"] == "page"
            return {"pages": [{
                "markdown": "synthetic",
                "confidence_scores": {"average_page_confidence_score": 0.8, "minimum_page_confidence_score": 0.2},
            }]}
        return model_response('{"value":"synthetic"}', 0.73)

    monkeypatch.setattr(services, "_post", post)
    response = runtime.post("/extract", files={"files": ("synthetic.pdf", PDF, "application/pdf")},
                            data={"schema": json.dumps(SCHEMA)}, headers=headers(signing_key))
    assert response.status_code == 200
    result = response.json()
    assert result["data"] == {"value": "synthetic"}
    assert result["confidence"] == {"score": 0.73, "source": "model_self_reported", "calibrated": False}
    assert result["ocr_confidence"]["score"] == 0.8
    assert result["ocr_confidence"]["minimum_score"] == 0.2
    assert result["ocr_confidence"]["source"] == "ocr_provider"


@pytest.mark.parametrize("fields", [
    {}, {"confidence": -0.01}, {"confidence": 1.01}, {"confidence": True},
    {"confidence": "0.9"}, {"confidence": None}, {"confidence": float("nan")},
])
def test_invalid_model_confidence_is_not_accepted(runtime, signing_key, monkeypatch, fields):
    async def post(path, _payload):
        if path.endswith("/ocr"):
            return {"pages": [{"markdown": "synthetic"}]}
        response = model_response('{"value":"synthetic"}')
        response["output"][-1]["content"][0]["text"] = json.dumps({"data": {"value": "synthetic"}} | fields)
        return response

    monkeypatch.setattr(services, "_post", post)
    response = runtime.post("/extract", files={"files": ("synthetic.pdf", PDF, "application/pdf")},
                            data={"schema": json.dumps(SCHEMA)}, headers=headers(signing_key))
    assert response.status_code == 502 and response.json()["data"] is None


def test_ocr_confidence_is_page_weighted_across_documents(runtime, signing_key, monkeypatch):
    calls = 0

    async def post(path, _payload):
        nonlocal calls
        if not path.endswith("/ocr"):
            return model_response('{"value":"synthetic"}', 0.72)
        calls += 1
        scores = [0.6, 0.8] if calls == 1 else [1.0]
        return {"pages": [{"markdown": "synthetic", "confidence_scores": {
            "average_page_confidence_score": score, "minimum_page_confidence_score": 0.2,
        }} for score in scores]}

    monkeypatch.setattr(services, "_post", post)
    response = runtime.post("/extract", files=[
        ("files", ("first.pdf", PDF, "application/pdf")),
        ("files", ("second.pdf", PDF, "application/pdf")),
    ], data={"schema": json.dumps(SCHEMA)}, headers=headers(signing_key))
    assert response.status_code == 200
    confidence = response.json()["ocr_confidence"]
    assert confidence["score"] == 0.8
    assert confidence["page_count"] == confidence["scored_page_count"] == 3


@pytest.mark.parametrize("reported", [True, False])
def test_raw_ocr_confidence_is_reported_or_explicitly_unavailable(runtime, signing_key, monkeypatch, reported):
    async def post(*_args):
        page = {"markdown": "synthetic"}
        if reported:
            page["confidence_scores"] = {
                "average_page_confidence_score": 0.0, "minimum_page_confidence_score": 0.0,
            }
        return {"pages": [page]}

    monkeypatch.setattr(services, "_post", post)
    response = runtime.post("/tools/ocr", json={"document_base64": ENCODED, "filename": "synthetic.pdf"},
                            headers=headers(signing_key))
    assert response.status_code == 200
    confidence = response.json()["confidence"]
    assert confidence["score"] == (0.0 if reported else None)
    assert confidence["scored_page_count"] == (1 if reported else 0)
    assert confidence["source"] == "ocr_provider" and confidence["calibrated"] is False


def test_partial_ocr_confidence_does_not_invent_an_overall_score(runtime, signing_key, monkeypatch):
    async def post(*_args):
        return {"pages": [
            {"markdown": "first", "confidence_scores": {
                "average_page_confidence_score": 0.9, "minimum_page_confidence_score": 0.5,
            }},
            {"markdown": "second"},
        ]}

    monkeypatch.setattr(services, "_post", post)
    response = runtime.post("/tools/ocr", json={"document_base64": ENCODED, "filename": "synthetic.pdf"},
                            headers=headers(signing_key))
    confidence = response.json()["confidence"]
    assert confidence["score"] is None
    assert confidence["page_count"] == 2 and confidence["scored_page_count"] == 1


@pytest.mark.parametrize("output", [None, {}, [], {"value": 123}, {"value": "x", "extra": "not allowed"}])
def test_final_ocr_output_is_validated(runtime, signing_key, monkeypatch, output):
    async def post(*_args):
        return {"document_annotation": {"data": output, "confidence": 0.9}}
    monkeypatch.setattr(services, "_post", post)
    response = runtime.post("/tools/ocr_json", json=body(), headers=headers(signing_key))
    assert response.status_code == 502
    assert response.json()["success"] is False


def test_all_workflow_routes_and_ocr(runtime, signing_key, monkeypatch):
    calls = []
    async def extraction(documents, schema):
        calls.append((documents, schema))
        return services.ExtractionResult({"synthetic": True}, 0.9)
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
        return model_response('{"value":"synthetic"}')
    monkeypatch.setattr(services, "_post", structured)
    assert asyncio.run(services.extract_documents([(PDF, ".pdf")], SCHEMA)).data == {"value": "synthetic"}


@pytest.mark.parametrize("kind", ["status", "timeout", "connection", "json"])
def test_upstream_errors_are_sanitized_non_success(runtime, signing_key, monkeypatch, caplog, kind):
    class Credential:
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def get_token(self, scope):
            assert scope in (services.AI_SCOPE, services.PROJECT_SCOPE)
            return SimpleNamespace(token="synthetic-downstream-token")
    monkeypatch.setattr(services, "create_credential", Credential)
    def handler(request):
        assert request.headers["Authorization"] == "Bearer synthetic-downstream-token"
        assert "api-key" not in request.headers
        if request.method == "GET":
            return httpx.Response(200, json={"name": "ocr-deployment", "type": "ModelDeployment"})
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
            return {"document_annotation": {"data": {}, "confidence": 0.9},
                    "pages": [{"markdown": "synthetic input text"}]}
        return model_response("{}")
    monkeypatch.setattr(services, "_post", empty_result)
    optional_schema = {"type": "object", "properties": {"value": {"type": ["string", "null"]}}}
    native = runtime.post("/tools/ocr_json", json=body(schema=optional_schema), headers=headers(signing_key))
    extracted = runtime.post(
        "/extract", files=[("files", ("synthetic.pdf", PDF, "application/pdf"))],
        data={"schema": json.dumps(optional_schema)}, headers=headers(signing_key),
    )
    assert native.status_code == extracted.status_code == 502
    assert native.json()["success"] is extracted.json()["success"] is False


@pytest.mark.parametrize("classify", [False, True])
def test_project_registry_governs_ocr_and_project_responses(runtime, signing_key, monkeypatch, classify):
    scopes, requests = [], []

    class Credential:
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def get_token(self, scope):
            scopes.append(scope)
            return SimpleNamespace(token="project-token" if scope == services.PROJECT_SCOPE else "ocr-token")

    monkeypatch.setattr(services, "create_credential", Credential)

    def handler(request):
        requests.append(request)
        if request.method == "GET":
            assert request.url.host == "unit-test.services.ai.azure.com"
            assert request.url.params["api-version"] == "v1"
            assert request.headers["Authorization"] == "Bearer project-token"
            return httpx.Response(200, json={"name": request.url.path.rsplit("/", 1)[-1], "type": "ModelDeployment"})
        if request.url.path.endswith("/ocr"):
            assert request.url.host == "unit-test.cognitiveservices.azure.com"
            assert request.headers["Authorization"] == "Bearer ocr-token"
            return httpx.Response(200, json={"pages": [{"markdown": "synthetic"}]})
        assert request.url.path == "/api/projects/test-project/openai/v1/responses"
        assert request.headers["Authorization"] == "Bearer project-token"
        payload = json.loads(request.content)
        assert payload["model"] == "json-deployment" and payload["store"] is False
        if any(message.get("type") != "message" for message in payload["input"]):
            return httpx.Response(400, json={"error": {"message": "Input message type is required"}})
        assert payload["text"]["format"]["type"] == "json_object"
        if classify:
            assert json.loads(payload["input"][1]["content"])["email"] == "synthetic email"
            return httpx.Response(200, json=model_response(json.dumps(CLASSIFICATION)))
        extraction_input = json.loads(payload["input"][1]["content"])
        assert extraction_input["schema"] == SCHEMA
        assert extraction_input["documents"] == ["--- Document 1 ---\nsynthetic"]
        return httpx.Response(200, json=model_response('{"value":"synthetic"}'))

    real_client = httpx.AsyncClient
    monkeypatch.setattr(services.httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    if classify:
        result = runtime.post("/tools/classify", headers=headers(signing_key), json={"email_text": "synthetic email"})
        assert result.status_code == 200 and result.json() == {
            "success": True, "data": CLASSIFICATION, "error": None,
            "confidence": {"score": 0.9, "source": "model_self_reported", "calibrated": False},
            "ocr_confidence": None,
        }
        assert [request.method for request in requests] == ["GET", "POST"]
        assert scopes == [services.PROJECT_SCOPE]
        return
    result = runtime.post("/extract", headers=headers(signing_key),
                          files={"files": ("synthetic.pdf", PDF, "application/pdf")},
                          data={"schema": json.dumps(SCHEMA)})
    assert result.status_code == 200 and result.json()["data"] == {"value": "synthetic"}
    assert [request.method for request in requests] == ["GET", "POST", "GET", "POST"]
    assert scopes == [services.PROJECT_SCOPE, services.AI_SCOPE, services.PROJECT_SCOPE]


@pytest.mark.parametrize("membership", [
    {"name": "different", "type": "ModelDeployment"},
    {"name": "ocr-deployment", "type": "ExternalDeployment"},
    {"name": "ocr-deployment", "type": "ModelDeployment", "connectionName": "external-account"},
    None,
])
@pytest.mark.parametrize("classify", [False, True])
def test_invalid_project_membership_never_sends_document(runtime, signing_key, monkeypatch, membership, classify):
    from unittest.mock import MagicMock

    if classify and isinstance(membership, dict) and membership.get("name") == "ocr-deployment":
        membership = {**membership, "name": "json-deployment"}
    credential = MagicMock()
    credential.__enter__.return_value = credential
    credential.get_token.return_value = SimpleNamespace(token="synthetic")
    monkeypatch.setattr(services, "create_credential", lambda: credential)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=membership)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(services.httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    result = runtime.post(
        "/tools/classify" if classify else "/tools/ocr_json", headers=headers(signing_key),
        json={"email_text": "synthetic email"} if classify else body(),
    )
    assert result.status_code == 502
    assert len(requests) == 1 and requests[0].method == "GET"
    assert requests[0].content == b""


@pytest.mark.parametrize("response", [
    {"status": "incomplete", "output": []},
    {"status": "completed", "output": [None]},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal"}]}]},
])
def test_incomplete_or_refused_project_responses_fail(runtime, monkeypatch, response):
    async def post(path, _payload):
        return {"pages": [{"markdown": "synthetic"}]} if path.endswith("/ocr") else response
    monkeypatch.setattr(services, "_post", post)
    with pytest.raises(services.UpstreamError, match="Model output"):
        asyncio.run(services.extract_documents([(PDF, ".pdf")], SCHEMA))


def test_request_telemetry_excludes_documents_headers_and_queries(runtime, signing_key, monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(observability, "tracer", provider.get_tracer("test"))
    try:
        result = runtime.post("/tools/ocr_json?private=PRIVATE_QUERY",
                              headers={**headers(signing_key), "X-Private": "PRIVATE_HEADER"},
                              json={"document_base64": "PRIVATE_DOCUMENT", "filename": "private.pdf", "schema": SCHEMA})
        assert result.status_code == 400
        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].attributes["http.route"] == "/tools/ocr_json"
        assert spans[0].attributes["http.response.status_code"] == 400
        assert "PRIVATE" not in str(spans[0].attributes) + str(spans[0].events)
    finally:
        provider.shutdown()


def test_hosted_telemetry_requires_routing_and_uses_identity(monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.setenv("AZURE_HOSTED", "true")
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)

    async def start():
        async with observability.lifespan(None):
            pass

    from api.config import ConfigurationError
    with pytest.raises(ConfigurationError, match="APPLICATIONINSIGHTS_CONNECTION_STRING"):
        asyncio.run(start())
    monkeypatch.setenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "synthetic-routing-identifier")
    credential = MagicMock()
    credential.__enter__.return_value = credential
    monkeypatch.setattr(observability, "create_credential", lambda: credential)
    configure = MagicMock()
    monkeypatch.setattr(observability, "configure_azure_monitor", configure)
    asyncio.run(start())
    options = configure.call_args.kwargs
    assert options["credential"] is credential
    assert options["disable_offline_storage"] is True
    assert options["enable_live_metrics"] is False
    assert all(not option["enabled"] for option in options["instrumentation_options"].values())
