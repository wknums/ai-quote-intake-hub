"""Bearer-only API client shared by the Streamlit tabs and offline tests."""

import os
from urllib.parse import urlsplit

import httpx

from api.config import ConfigurationError, create_credential, load_environment, required_uuid

DEFAULT_API_URL = "http://localhost:8000"
MIME_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}
AUTHORIZATION_GUIDANCE = {
    "QuoteIntake.Invoke app role required": (
        "Ask an Entra administrator to assign your signed-in user QuoteIntake.Invoke "
        "on the API enterprise application, then refresh Azure CLI sign-in."
    ),
    "Delegated access_as_user scope required": (
        "Check the API's delegated access_as_user scope and Azure CLI preauthorization/consent, "
        "then refresh Azure CLI sign-in."
    ),
    "App-only token identity required": (
        "Local Azure CLI users must obtain a delegated access_as_user token. "
        "Check the API scope and Azure CLI preauthorization/consent, then refresh sign-in."
    ),
}
INFERENCE_GUIDANCE = {
    "AI service rejected the request": (
        "Check the hosted API's managed identity, Foundry project/model permissions and model endpoint. "
        "Inspect Application Insights dependency failures; a healthy /health response does not verify inference."
    ),
    "AI service is unavailable": (
        "Check connectivity from the hosted API to Foundry and inspect Application Insights dependency failures."
    ),
    "AI service returned an invalid response": (
        "Inspect the hosted API's Foundry dependency diagnostics and model response contract."
    ),
    "Model must be a deployment of the project's parent Foundry account": (
        "Verify both model deployments belong to the configured Foundry account and are visible in its project."
    ),
    "Model output or confidence did not conform to the response contract": (
        "The model returned invalid extraction JSON or missing/invalid confidence. "
        "Retry with a clear document and review the configured model's response format."
    ),
    "OCR annotation or confidence did not conform to the response contract": (
        "The OCR model returned invalid structured data or confidence; review its annotation schema."
    ),
    "OCR confidence scores were invalid": (
        "The OCR provider returned invalid confidence metadata; the response was not accepted."
    ),
}


def get_api_url() -> str:
    load_environment()
    return validate_api_url(os.environ.get("API_URL", DEFAULT_API_URL))


def validate_api_url(value: str) -> str:
    value = value.strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ConfigurationError("Invalid API_URL origin") from exc
    if (
        not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
        or parsed.path
        or "\\" in value or any(char.isspace() for char in value)
        or port == 0
        or (parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        ))
    ):
        raise ConfigurationError("API_URL must be an HTTPS origin (HTTP allowed only on loopback)")
    return value


def auth_headers() -> dict[str, str]:
    load_environment()
    client_id = required_uuid("API_ENTRA_CLIENT_ID")
    with create_credential(for_api=True) as credential:
        token = credential.get_token(f"api://{client_id}/.default")
    if not token.token:
        raise ConfigurationError("Azure identity returned no API token")
    return {"Authorization": f"Bearer {token.token}"}


def check_health(*, api_url: str | None = None) -> dict:
    url = get_api_url() if api_url is None else validate_api_url(api_url)
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False, trust_env=False) as client:
            response = client.get(url + "/health")
    except httpx.TimeoutException:
        return {"success": False, "data": None, "error": "API health check timed out. The API may be starting or unavailable."}
    except httpx.RequestError:
        return {"success": False, "data": None, "error": "API health connection failed. Check the URL, network and TLS configuration."}
    if response.status_code != 200:
        return {"success": False, "data": None, "error": f"API health check failed (HTTP {response.status_code})"}
    try:
        payload = response.json()
    except ValueError:
        return {"success": False, "data": None, "error": "API health returned a non-JSON response"}
    if not isinstance(payload, dict) or payload.get("status") != "healthy":
        return {"success": False, "data": None, "error": "API health response did not report status: healthy"}
    return {"success": True, "data": {"status": "healthy"}, "error": None}


def request(path: str, *, api_url: str | None = None, files=None, data=None, json=None) -> dict:
    # Validate the configured destination before obtaining a bearer token.
    url = get_api_url() if api_url is None else validate_api_url(api_url)
    with httpx.Client(timeout=300.0, follow_redirects=False, trust_env=False) as client:
        response = client.post(
            url + path, headers=auth_headers(), files=files, data=data, json=json,
        )
    if not response.is_success:
        error = f"API request failed (HTTP {response.status_code})"
        if response.status_code in {403, 502}:
            try:
                payload = response.json()
            except ValueError:
                payload = None
            reason = payload.get("error") if isinstance(payload, dict) else None
            guidance = AUTHORIZATION_GUIDANCE if response.status_code == 403 else INFERENCE_GUIDANCE
            if isinstance(reason, str) and reason in guidance:
                error += f": {reason}. {guidance[reason]}"
        return {"success": False, "data": None, "error": error}
    try:
        payload = response.json()
    except ValueError:
        return {"success": False, "data": None, "error": "API returned a non-JSON response"}
    if not isinstance(payload, dict):
        return {"success": False, "data": None, "error": "API returned an invalid response"}
    return payload


def file_part(uploaded_file):
    ext = uploaded_file.name.rsplit(".", 1)[-1].lower()
    return uploaded_file.name, uploaded_file.getvalue(), MIME_TYPES.get(ext, "application/octet-stream")


def process_claim(uploaded_files: list, *, api_url: str | None = None) -> dict:
    return request(
        "/process-claim/multi-upload", api_url=api_url,
        files=[("files", file_part(file)) for file in uploaded_files],
    )


def extract(uploaded_files: list, schema: str, *, api_url: str | None = None) -> dict:
    return request(
        "/extract", api_url=api_url, files=[("files", file_part(file)) for file in uploaded_files],
        data={"schema": schema},
    )


def native_extract(uploaded_file, schema: str, *, api_url: str | None = None) -> dict:
    return request(
        "/ocr_json", api_url=api_url, files={"file": file_part(uploaded_file)}, data={"schema": schema},
    )
