"""Explicit, nonsecret configuration and deliberately narrow credential selection."""

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from azure.identity import AzureCliCredential, ManagedIdentityCredential
from dotenv import load_dotenv


class ConfigurationError(ValueError):
    """Missing or invalid server configuration."""


def load_environment() -> None:
    """Never search for .env, including in the original repository."""
    filename = os.environ.get("ENV_FILE")
    if filename:
        path = Path(filename).resolve()
        if not path.is_file():
            raise ConfigurationError("Explicit ENV_FILE does not exist")
        load_dotenv(dotenv_path=path, override=False)


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigurationError(f"Missing {name}")
    return value


def is_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value.lower()
    except ValueError:
        return False


def required_uuid(name: str) -> str:
    value = required(name)
    if not is_uuid(value):
        raise ConfigurationError(f"{name} must be a UUID")
    return value.lower()


def hosted() -> bool:
    value = os.environ.get("AZURE_HOSTED", "false").strip().lower()
    if value not in {"true", "false"}:
        raise ConfigurationError("AZURE_HOSTED must be true or false")
    return value == "true"


def create_credential():
    """No chained, environment, client-secret, or key credential is used."""
    tenant = required_uuid("AZURE_TENANT_ID")
    if hosted():
        client_id = os.environ.get("AZURE_CLIENT_ID", "").strip()
        if client_id and not is_uuid(client_id):
            raise ConfigurationError("AZURE_CLIENT_ID must be a UUID")
        return ManagedIdentityCredential(client_id=client_id or None)
    return AzureCliCredential(tenant_id=tenant)


@dataclass(frozen=True)
class Settings:
    tenant_id: str
    client_id: str
    cognitive_endpoint: str
    ocr_deployment: str
    model_deployment: str

    @property
    def issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"

    @property
    def audiences(self) -> tuple[str, str]:
        # v2 normally uses the GUID; legacy resource configuration can use api://GUID.
        return self.client_id, f"api://{self.client_id}"


def get_settings() -> Settings:
    load_environment()
    tenant = required_uuid("AZURE_TENANT_ID")
    client = required_uuid("API_ENTRA_CLIENT_ID")
    endpoint = required("MISTRAL_DOCUMENT_AI_ENDPOINT").rstrip("/")
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError as exc:
        raise ConfigurationError("Invalid MISTRAL_DOCUMENT_AI_ENDPOINT origin") from exc
    if (
        url.scheme != "https"
        or not url.hostname
        or not url.hostname.endswith((".cognitiveservices.azure.com", ".services.ai.azure.com"))
        or url.username
        or url.password
        or port not in (None, 443)
        or url.path
        or url.query
        or url.fragment
    ):
        raise ConfigurationError("MISTRAL_DOCUMENT_AI_ENDPOINT must be an Azure account HTTPS base URL")
    hosted()  # Reject typos rather than selecting a different credential mode.
    return Settings(
        tenant, client, endpoint,
        required("MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME"),
        required("MODEL_DEPLOYMENT_NAME"),
    )
