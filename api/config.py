"""Explicit, nonsecret configuration and deliberately narrow credential selection."""

import os
import re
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


def api_tenant_id() -> str:
    if os.environ.get("API_ENTRA_TENANT_ID", "").strip():
        return required_uuid("API_ENTRA_TENANT_ID")
    return required_uuid("AZURE_TENANT_ID")


def create_credential(*, for_api: bool = False):
    """No chained, environment, client-secret, or key credential is used."""
    tenant = required_uuid("AZURE_TENANT_ID")
    token_tenant = api_tenant_id() if for_api else tenant
    if hosted():
        if token_tenant != tenant:
            raise ConfigurationError("A hosting-tenant managed identity cannot call an API in another token tenant")
        client_id = os.environ.get("AZURE_CLIENT_ID", "").strip()
        if client_id and not is_uuid(client_id):
            raise ConfigurationError("AZURE_CLIENT_ID must be a UUID")
        return ManagedIdentityCredential(client_id=client_id or None)
    return AzureCliCredential(tenant_id=token_tenant, process_timeout=60)


@dataclass(frozen=True)
class Settings:
    tenant_id: str
    client_id: str
    cognitive_endpoint: str
    ocr_deployment: str
    model_deployment: str
    project_name: str
    project_endpoint: str

    @property
    def issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"

    @property
    def audiences(self) -> tuple[str, str]:
        # v2 normally uses the GUID; legacy resource configuration can use api://GUID.
        return self.client_id, f"api://{self.client_id}"


def validate_account_endpoint(endpoint: str) -> None:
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


def validate_project_endpoint(endpoint: str, account_endpoint: str, project_name: str) -> None:
    validate_account_endpoint(account_endpoint)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{1,63}", project_name):
        raise ConfigurationError("AZURE_AI_PROJECT_NAME must be a valid 2..64 character project name")
    try:
        url = urlsplit(endpoint)
        port = url.port
    except ValueError as exc:
        raise ConfigurationError("Invalid AZURE_AI_PROJECT_ENDPOINT") from exc
    account_host = urlsplit(account_endpoint).hostname
    if (
        url.scheme != "https"
        or not url.hostname
        or not url.hostname.endswith(".services.ai.azure.com")
        or url.hostname.removesuffix(".services.ai.azure.com")
        != (account_host or "").split(".")[0]
        or url.username
        or url.password
        or port not in (None, 443)
        or url.path.casefold() != f"/api/projects/{project_name}".casefold()
        or url.query
        or url.fragment
    ):
        raise ConfigurationError(
            "AZURE_AI_PROJECT_ENDPOINT must identify the chosen project in the same Foundry account"
        )


def get_settings() -> Settings:
    load_environment()
    required_uuid("AZURE_TENANT_ID")
    tenant = api_tenant_id()
    client = required_uuid("API_ENTRA_CLIENT_ID")
    endpoint = required("MISTRAL_DOCUMENT_AI_ENDPOINT").rstrip("/")
    project_name = required("AZURE_AI_PROJECT_NAME")
    project_endpoint = required("AZURE_AI_PROJECT_ENDPOINT").rstrip("/")
    validate_project_endpoint(project_endpoint, endpoint, project_name)
    hosted()  # Reject typos rather than selecting a different credential mode.
    return Settings(
        tenant, client, endpoint,
        required("MISTRAL_DOCUMENT_AI_DEPLOYMENT_NAME"),
        required("MODEL_DEPLOYMENT_NAME"),
        project_name, project_endpoint,
    )
