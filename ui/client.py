"""Bearer-only API client shared by the Streamlit tabs and offline tests."""

import os
from urllib.parse import urlsplit

import httpx

from api.config import ConfigurationError, create_credential, load_environment, required_uuid

DEFAULT_API_URL = "http://localhost:8000"
MIME_TYPES = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}


def get_api_url() -> str:
    load_environment()
    value = os.environ.get("API_URL", DEFAULT_API_URL).rstrip("/")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ConfigurationError("Invalid API_URL origin") from exc
    if (
        not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
        or parsed.path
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
    with create_credential() as credential:
        token = credential.get_token(f"api://{client_id}/.default")
    if not token.token:
        raise ConfigurationError("Azure identity returned no API token")
    return {"Authorization": f"Bearer {token.token}"}


def request(path: str, *, files=None, data=None, json=None) -> dict:
    # Neither the token nor the destination is accepted from browser input.
    with httpx.Client(timeout=300.0, follow_redirects=False, trust_env=False) as client:
        response = client.post(
            get_api_url() + path, headers=auth_headers(), files=files, data=data, json=json,
        )
    if not response.is_success:
        return {"success": False, "data": None, "error": f"API request failed (HTTP {response.status_code})"}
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


def process_claim(uploaded_files: list) -> dict:
    return request(
        "/process-claim/multi-upload",
        files=[("files", file_part(file)) for file in uploaded_files],
    )


def extract(uploaded_files: list, schema: str) -> dict:
    return request(
        "/extract", files=[("files", file_part(file)) for file in uploaded_files],
        data={"schema": schema},
    )


def native_extract(uploaded_file, schema: str) -> dict:
    return request(
        "/ocr_json", files={"file": file_part(uploaded_file)}, data={"schema": schema},
    )
